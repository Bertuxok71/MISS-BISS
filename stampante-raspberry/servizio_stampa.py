#!/usr/bin/env python3
"""
servizio_stampa.py — gira sul Raspberry e stampa i foglietti cucina.

Come funziona, in breve:
 1. Ascolta Firestore: ogni ordine con stampaCucina = "da_stampare" viene messo in coda.
 2. Lo "prenota" (stampaCucina = "in_stampa"), così nessun altro lo stampa.
 3. Disegna il foglietto, lo manda alla stampante, e SOLO DOPO lo segna "stampato".
 4. Se qualcosa va storto (stampante spenta, carta finita, niente rete) riprova
    da solo con pause crescenti. Gli ordini restano in Firestore: non si perdono.
 5. Un piccolo diario sul disco (journal) ricorda cosa è già uscito anche se
    il Raspberry si riavvia o cade la rete subito dopo la stampa: niente doppioni.
 6. Ogni 30 secondi scrive "sono vivo" in Firestore: l'app lo mostra nella
    schermata Stampa (verde = ok, rosso = fermo, arancione = problema stampante).
"""

import argparse
import configparser
import fcntl
import logging
import os
import queue
import signal
import socket
import sqlite3
import sys
import threading
import time

from foglietto import Stile, disegna_foglietto, fuso_orario, immagine_a_escpos, piatti_del_reparto
from trasporto import CartaFinita, ErroreInvio, StampanteNonRaggiungibile, crea_trasporto

VERSIONE = "1.0"
CAMPO = "stampaCucina"
DA_STAMPARE, IN_STAMPA, STAMPATO = "da_stampare", "in_stampa", "stampato"

log = logging.getLogger("stampa")


# ======================================================================
# DIARIO LOCALE (sopravvive a riavvii e cadute di rete)
# ======================================================================
class Diario:
    def __init__(self, percorso):
        self.db = sqlite3.connect(percorso, isolation_level=None, check_same_thread=False)
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("CREATE TABLE IF NOT EXISTS lavori (ordine TEXT PRIMARY KEY, stato TEXT NOT NULL, quando REAL NOT NULL)")
        self.lock = threading.Lock()

    def stato(self, ordine):
        with self.lock:
            r = self.db.execute("SELECT stato FROM lavori WHERE ordine=?", (ordine,)).fetchone()
        return r[0] if r else None

    def imposta(self, ordine, stato):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO lavori(ordine, stato, quando) VALUES (?,?,?)", (ordine, stato, time.time()))

    def elimina(self, ordine):
        with self.lock:
            self.db.execute("DELETE FROM lavori WHERE ordine=?", (ordine,))

    def con_stato(self, stato):
        with self.lock:
            return [r[0] for r in self.db.execute("SELECT ordine FROM lavori WHERE stato=?", (stato,))]

    def pulisci_vecchi(self, giorni=3):
        with self.lock:
            self.db.execute("DELETE FROM lavori WHERE quando < ?", (time.time() - giorni * 86400,))


# ======================================================================
# ACCESSO A FIRESTORE (l'unica parte che parla con Google)
# ======================================================================
class StoreFirestore:
    def __init__(self, percorso_chiave, id_stampante, id_dispositivo, coll_ordini="orders", coll_stampanti="printers"):
        import firebase_admin
        from firebase_admin import credentials, firestore
        from google.cloud.firestore_v1.base_query import FieldFilter
        self._fs = firestore
        self._ff = FieldFilter
        firebase_admin.initialize_app(credentials.Certificate(percorso_chiave))
        self.db = firestore.client()
        self.coll = coll_ordini
        self.id_stampante = id_stampante
        self.me = id_dispositivo
        self.project_id = self.db.project

    def _query(self, stato):
        return self.db.collection(self.coll).where(filter=self._ff(CAMPO, "==", stato))

    def ascolta(self, callback):
        """callback(id_ordine) per ogni ordine nuovo o modificato in stato da_stampare / in_stampa (nostro)."""
        def su_cambio(snapshot, changes, read_time):
            for c in changes:
                if c.type.name in ("ADDED", "MODIFIED"):
                    callback(c.document.id)
        self._listener = self._query(DA_STAMPARE).on_snapshot(su_cambio)

    def smetti_di_ascoltare(self):
        try:
            self._listener.unsubscribe()
        except Exception:
            pass

    def da_riprendere(self):
        """Id degli ordini da stampare + quelli già prenotati da noi (riavvio a metà lavoro)."""
        ids = [d.id for d in self._query(DA_STAMPARE).get(timeout=30)]
        for d in self._query(IN_STAMPA).get(timeout=30):
            if (d.to_dict() or {}).get("stampaClaimBy") == self.me:
                ids.append(d.id)
        return ids

    def prenota(self, ordine_id):
        """
        Restituisce (esito, dati):
          ("ok", dati)        prenotato (o già nostro): si può stampare
          ("saltato", None)   archiviato / già stampato / altro: non fare niente
        """
        fs = self._fs
        ref = self.db.collection(self.coll).document(ordine_id)

        @fs.transactional
        def _tx(tx):
            snap = ref.get(transaction=tx)
            if not snap.exists:
                return ("saltato", None)
            dati = snap.to_dict() or {}
            if dati.get("archived"):
                return ("saltato", None)
            stato = dati.get(CAMPO)
            if stato == DA_STAMPARE:
                tx.update(ref, {CAMPO: IN_STAMPA, "stampaClaimBy": self.me,
                                "stampaClaimAt": fs.SERVER_TIMESTAMP})
                return ("ok", dati)
            if stato == IN_STAMPA and dati.get("stampaClaimBy") == self.me:
                return ("ok", dati)
            return ("saltato", None)

        return _tx(self.db.transaction())

    def segna_stampato(self, ordine_id, nota=None):
        extra = {"stampatoAt": self._fs.SERVER_TIMESTAMP, "stampatoDa": "raspberry:" + self.id_stampante}
        if nota:
            extra["stampaNota"] = nota
        self.db.collection(self.coll).document(ordine_id).update({CAMPO: STAMPATO, **extra})

    def stato_attuale(self, ordine_id):
        """Controllo finale prima di stampare un tentativo ripetuto. Restituisce (stato, archiviato, claim_by)."""
        d = self.db.collection(self.coll).document(ordine_id).get(timeout=20)
        dati = (d.to_dict() or {}) if d.exists else {}
        return dati.get(CAMPO), bool(dati.get("archived")), dati.get("stampaClaimBy")

    def battito(self, stato, messaggio, in_coda):
        self.db.collection("printers").document(self.id_stampante).set({
            "lastSeen": self._fs.SERVER_TIMESTAMP,
            "state": stato,                # "ok" | "errore"
            "message": messaggio,
            "queue": in_coda,
            "host": socket.gethostname(),
            "version": VERSIONE,
        }, merge=True)


# ======================================================================
# SERVIZIO
# ======================================================================
PAUSE_RIPROVA = [5, 10, 20, 30, 60]


class Servizio:
    def __init__(self, store, diario, trasporto_factory, stile, fuso, reparto="cucina",
                 taglia=True, controlla_stato=True, copie=1, intervallo_battito=30, intervallo_controllo=90,
                 pause=None):
        self.store, self.diario = store, diario
        self.nuovo_trasporto = trasporto_factory
        self.stile, self.fuso, self.reparto = stile, fuso, reparto
        self.taglia, self.controlla_stato, self.copie = taglia, controlla_stato, max(1, copie)
        self.intervallo_battito, self.intervallo_controllo = intervallo_battito, intervallo_controllo
        self.pause = pause or PAUSE_RIPROVA

        self.coda = queue.Queue()
        self.in_coda = set()                 # ordini già in coda o in attesa di riprova
        self.riprove = {}                    # ordine -> (quando, tentativo)
        self.da_sincronizzare = {}           # ordine -> nota: stampati ma non ancora segnati su Firestore
        self.stato, self.messaggio = "ok", "In attesa di ordini"
        self.fermo = threading.Event()
        self.lock = threading.Lock()

    # ---------- ingresso ordini ----------
    def aggiungi(self, ordine_id):
        with self.lock:
            if ordine_id in self.in_coda:
                return
            self.in_coda.add(ordine_id)
        self.coda.put(ordine_id)

    def _imposta_stato(self, stato, messaggio):
        cambiato = (stato, messaggio) != (self.stato, self.messaggio)
        self.stato, self.messaggio = stato, messaggio
        if cambiato:
            self._battito()

    def _battito(self):
        try:
            self.store.battito(self.stato, self.messaggio, len(self.in_coda))
        except Exception as e:
            log.warning("battito non inviato: %s", e)

    # ---------- elaborazione di un ordine ----------
    def elabora(self, ordine_id):
        """
        Restituisce True se l'ordine è chiuso (non serve riprovare), False se va riprovato.
        """
        # Già stampato in passato ma Firestore non lo sa ancora: solo sincronizzare.
        if self.diario.stato(ordine_id) == "stampato_da_sincronizzare":
            return self._sincronizza(ordine_id)

        try:
            esito, dati = self.store.prenota(ordine_id)
        except Exception as e:
            log.warning("[%s] rete/Firestore non disponibile: %s", ordine_id[:6], e)
            self._imposta_stato("errore", "Nessun collegamento a Internet: gli ordini aspettano")
            return False
        if esito == "saltato":
            log.info("[%s] niente da fare (già stampato, archiviato o preso da altri)", ordine_id[:6])
            self.diario.elimina(ordine_id)
            return True

        piatti = piatti_del_reparto(dati, self.reparto)
        if not piatti:
            log.info("[%s] nessun piatto di %s: lo segno come stampato senza foglietto", ordine_id[:6], self.reparto)
            return self._chiudi_su_firestore(ordine_id, "nessun piatto da stampare")

        # Se in un tentativo precedente il lavoro era partito ma l'esito è incerto → possibile doppione.
        doppione = self.diario.stato(ordine_id) == "in_invio"

        # Prima di ogni riprova, controlla che nel frattempo nessuno l'abbia stampato a mano.
        if ordine_id in self.riprove or doppione:
            try:
                stato, archiviato, chi = self.store.stato_attuale(ordine_id)
            except Exception as e:
                log.warning("[%s] non riesco a verificare lo stato: %s", ordine_id[:6], e)
                self._imposta_stato("errore", "Nessun collegamento a Internet: gli ordini aspettano")
                return False
            if archiviato or stato != IN_STAMPA or chi != getattr(self.store, "me", chi):
                log.info("[%s] nel frattempo è stato stampato/archiviato altrove: salto", ordine_id[:6])
                self.diario.elimina(ordine_id)
                return True

        immagine = disegna_foglietto(dati, self.stile, self.fuso, self.reparto,
                                     possibile_doppione=doppione, id_breve=ordine_id[-4:].upper())
        byte = immagine_a_escpos(immagine, taglia=self.taglia)
        trasporto = self.nuovo_trasporto()
        try:
            trasporto.apri()
            try:
                if self.controlla_stato:
                    carta = trasporto.controlla_carta()
                    if carta == "finita":
                        raise CartaFinita("carta finita")
                    if carta == "coperchio":
                        raise CartaFinita("coperchio aperto")
                    if carta == "quasi_finita":
                        log.warning("carta quasi finita!")
                self.diario.imposta(ordine_id, "in_invio")
                for _ in range(self.copie):
                    trasporto.invia(byte)
            finally:
                trasporto.chiudi()
        except StampanteNonRaggiungibile as e:
            log.warning("[%s] stampante non raggiungibile: %s", ordine_id[:6], e)
            self._imposta_stato("errore", "Stampante non raggiungibile (spenta o fuori portata?)")
            return False
        except CartaFinita as e:
            log.warning("[%s] %s", ordine_id[:6], e)
            self._imposta_stato("errore", "Carta finita o coperchio aperto" if "carta" in str(e) else "Coperchio stampante aperto")
            return False
        except ErroreInvio as e:
            log.error("[%s] errore a metà invio (esito incerto): %s", ordine_id[:6], e)
            self._imposta_stato("errore", "Errore di stampa: controlla il foglietto")
            return False   # il diario resta "in_invio": la prossima volta avrà l'avviso doppione

        log.info("[%s] STAMPATO (%s)%s", ordine_id[:6], dati.get("tableLabel") or dati.get("table"),
                 " con avviso doppione" if doppione else "")
        self.diario.imposta(ordine_id, "stampato_da_sincronizzare")
        self._imposta_stato("ok", "Tutto regolare")
        return self._sincronizza(ordine_id)

    def _sincronizza(self, ordine_id):
        try:
            self.store.segna_stampato(ordine_id)
        except Exception as e:
            log.warning("[%s] stampato, ma non riesco a segnarlo su Firestore (riprovo senza ristampare): %s", ordine_id[:6], e)
            return False
        self.diario.elimina(ordine_id)
        return True

    def _chiudi_su_firestore(self, ordine_id, nota):
        try:
            self.store.segna_stampato(ordine_id, nota)
        except Exception as e:
            log.warning("[%s] non riesco a chiudere l'ordine: %s", ordine_id[:6], e)
            return False
        self.diario.elimina(ordine_id)
        return True

    # ---------- ciclo principale ----------
    def passo(self, timeout=1.0):
        """Un giro del ciclo: elabora un ordine in coda (se c'è) e fa i lavori periodici. Utile anche nei test."""
        ora = time.time()
        # riprove scadute
        for oid, (quando, _) in list(self.riprove.items()):
            if quando <= ora and oid not in self._in_coda_effettiva():
                self.coda.put(oid)
        try:
            oid = self.coda.get(timeout=timeout)
        except queue.Empty:
            return False
        chiuso = self.elabora(oid)
        if chiuso:
            self.riprove.pop(oid, None)
            with self.lock:
                self.in_coda.discard(oid)
            if not self.in_coda and self.stato == "ok":
                self._imposta_stato("ok", "In attesa di ordini")
        else:
            tentativo = self.riprove.get(oid, (0, 0))[1]
            pausa = self.pause[min(tentativo, len(self.pause) - 1)]
            self.riprove[oid] = (time.time() + pausa, tentativo + 1)
        return True

    def _in_coda_effettiva(self):
        return set(self.coda.queue)

    def controllo_periodico(self):
        """Rete di sicurezza: richiede a Firestore cosa è ancora da fare (copre eventuali eventi persi)."""
        try:
            for oid in self.store.da_riprendere():
                self.aggiungi(oid)
        except Exception as e:
            log.warning("controllo periodico non riuscito: %s", e)
        for oid in self.diario.con_stato("stampato_da_sincronizzare"):
            self.aggiungi(oid)
        self.diario.pulisci_vecchi()

    def avvia(self):
        self.controllo_periodico()           # recupero all'avvio
        self.store.ascolta(self.aggiungi)
        self._battito()
        ultimo_battito = ultimo_controllo = time.time()
        log.info("Servizio avviato. In attesa di ordini...")
        while not self.fermo.is_set():
            self.passo(timeout=1.0)
            ora = time.time()
            if ora - ultimo_battito >= self.intervallo_battito:
                self._battito()
                ultimo_battito = ora
            if ora - ultimo_controllo >= self.intervallo_controllo:
                self.controllo_periodico()
                ultimo_controllo = ora
        self.store.smetti_di_ascoltare()


# ======================================================================
# AVVIO
# ======================================================================
def leggi_config(percorso):
    cfg = configparser.ConfigParser()
    cfg.BOOLEAN_STATES = {**cfg.BOOLEAN_STATES, "si": True, "sì": True}
    if not cfg.read(percorso, encoding="utf-8"):
        sys.exit(f"File di configurazione non trovato: {percorso}")
    return cfg


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.ini"))
    args = ap.parse_args()
    cfg = leggi_config(args.config)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%d/%m %H:%M:%S")

    cartella_dati = cfg.get("generale", "cartella_dati", fallback="dati")
    os.makedirs(cartella_dati, exist_ok=True)

    # Una sola copia del programma alla volta
    blocco = open(os.path.join(cartella_dati, "servizio.lock"), "w")
    try:
        fcntl.flock(blocco, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        sys.exit("Il servizio di stampa è già in esecuzione.")

    st = cfg["stampante"]
    id_stampante = st.get("id", "cucina")
    store = StoreFirestore(
        cfg.get("firebase", "chiave"), id_stampante,
        id_dispositivo=f"raspberry:{id_stampante}",
        coll_ordini=cfg.get("firebase", "collezione_ordini", fallback="orders"))
    log.info("Collegato al progetto Firebase: %s", store.project_id)

    servizio = Servizio(
        store, Diario(os.path.join(cartella_dati, "diario.sqlite")),
        trasporto_factory=lambda: crea_trasporto(st),
        stile=Stile(st.getint("larghezza_punti", fallback=576), st.get("font", None)),
        fuso=fuso_orario(cfg.get("generale", "fuso_orario", fallback="Europe/Rome")),
        reparto=st.get("reparto", "cucina"),
        taglia=st.getboolean("taglierina", fallback=True),
        controlla_stato=st.getboolean("controlla_stato", fallback=True),
        copie=st.getint("copie", fallback=1))

    def ferma(*_):
        log.info("Arresto richiesto...")
        servizio.fermo.set()
    signal.signal(signal.SIGTERM, ferma)
    signal.signal(signal.SIGINT, ferma)
    servizio.avvia()


if __name__ == "__main__":
    main()
