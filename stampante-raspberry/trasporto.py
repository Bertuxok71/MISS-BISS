"""
trasporto.py — come i byte arrivano alla stampante.

Tre modi, scelti nel file config.ini:
  usb        scrive su /dev/usb/lp0 (cavo USB)
  bluetooth  collegamento Bluetooth classico (RFCOMM) con l'indirizzo della stampante
  rete       stampante con presa di rete (porta 9100)

Regola importante: apri() fallisce con StampanteNonRaggiungibile PRIMA che sia
partito qualsiasi byte → in quel caso sappiamo con certezza che il foglietto NON
è uscito e si può riprovare senza rischio di doppioni.
Se invece invia() fallisce a metà, non possiamo sapere cosa è uscito:
è ErroreInvio e il servizio stamperà un eventuale nuovo foglietto con l'avviso
"POSSIBILE DOPPIONE".
"""

import os
import socket
import time


class StampanteNonRaggiungibile(Exception):
    """Stampante spenta, fuori portata, cavo scollegato... Nessun byte inviato."""


class CartaFinita(Exception):
    """La stampante dice di non avere carta (o ha il coperchio aperto). Nessun byte inviato."""


class ErroreInvio(Exception):
    """Errore durante l'invio: l'esito è incerto."""


# Risposta standard ESC/POS a DLE EOT n: bit 0=0, bit 1=1, bit 4=1, bit 7=0
def _risposta_valida(b):
    return (b & 0x93) == 0x12


def _interpreta_stato_carta(b):
    """b = risposta a DLE EOT 4 (sensore carta). Restituisce 'ok', 'quasi_finita' o 'finita'."""
    if b & 0x60:
        return "finita"
    if b & 0x0C:
        return "quasi_finita"
    return "ok"


class _Base:
    def __init__(self, ritardo_blocchi=0.0, attesa_dopo_invio=1.0, dimensione_blocco=2048):
        self.ritardo_blocchi = ritardo_blocchi
        self.attesa_dopo_invio = attesa_dopo_invio
        self.dimensione_blocco = dimensione_blocco

    def apri(self):
        raise NotImplementedError

    def chiudi(self):
        pass

    def controlla_carta(self):
        """'ok' | 'quasi_finita' | 'finita' | 'coperchio' | None (la stampante non risponde: non lo sappiamo)."""
        return None

    def _scrivi(self, dati):
        raise NotImplementedError

    def invia(self, dati):
        try:
            for i in range(0, len(dati), self.dimensione_blocco):
                self._scrivi(dati[i:i + self.dimensione_blocco])
                if self.ritardo_blocchi:
                    time.sleep(self.ritardo_blocchi)
            time.sleep(self.attesa_dopo_invio)
        except StampanteNonRaggiungibile:
            raise
        except OSError as e:
            raise ErroreInvio(f"errore durante l'invio: {e}") from e

    def __enter__(self):
        self.apri()
        return self

    def __exit__(self, *a):
        self.chiudi()


class TrasportoFile(_Base):
    """Cavo USB (/dev/usb/lp0). Funziona anche con un file normale (per le prove)."""

    def __init__(self, percorso, **kw):
        super().__init__(**kw)
        self.percorso = percorso
        self._fd = None

    def apri(self):
        try:
            self._fd = os.open(self.percorso, os.O_WRONLY | os.O_APPEND | os.O_CREAT
                               if not self.percorso.startswith("/dev/") else os.O_WRONLY)
        except PermissionError as e:
            raise StampanteNonRaggiungibile(
                f"permesso negato su {self.percorso} (l'utente deve far parte del gruppo 'lp')") from e
        except OSError as e:
            raise StampanteNonRaggiungibile(f"{self.percorso} non disponibile: {e.strerror or e}") from e

    def _scrivi(self, dati):
        while dati:
            n = os.write(self._fd, dati)
            dati = dati[n:]

    def chiudi(self):
        if self._fd is not None:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None


class _TrasportoSocket(_Base):
    def __init__(self, timeout_connessione=10, **kw):
        super().__init__(**kw)
        self.timeout_connessione = timeout_connessione
        self._s = None

    def _crea_socket(self):
        raise NotImplementedError

    def _connetti(self, s):
        raise NotImplementedError

    def _descrizione(self):
        return "stampante"

    def apri(self):
        try:
            s = self._crea_socket()
        except OSError as e:
            raise StampanteNonRaggiungibile(f"{self._descrizione()}: collegamento non disponibile su questo computer: {e.strerror or e}") from e
        s.settimeout(self.timeout_connessione)
        try:
            self._connetti(s)
        except OSError as e:
            try:
                s.close()
            except OSError:
                pass
            raise StampanteNonRaggiungibile(f"{self._descrizione()} non raggiungibile: {e.strerror or e}") from e
        self._s = s

    def _scrivi(self, dati):
        self._s.settimeout(15)
        self._s.sendall(dati)

    def _chiedi(self, comando):
        """Invia un comando di stato e legge 1 byte. None se non risponde o risposta non valida."""
        try:
            self._s.settimeout(1.0)
            self._s.sendall(comando)
            b = self._s.recv(1)
            if b and _risposta_valida(b[0]):
                return b[0]
        except (OSError, socket.timeout):
            pass
        return None

    def controlla_carta(self):
        r = self._chiedi(b"\x10\x04\x02")           # DLE EOT 2: cause di offline
        if r is not None and (r & 0x04):
            return "coperchio"
        r = self._chiedi(b"\x10\x04\x04")           # DLE EOT 4: sensore carta
        return None if r is None else _interpreta_stato_carta(r)

    def chiudi(self):
        if self._s is not None:
            try:
                self._s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                self._s.close()
            except OSError:
                pass
            self._s = None


class TrasportoBluetooth(_TrasportoSocket):
    def __init__(self, mac, canale=1, **kw):
        super().__init__(**kw)
        self.mac = mac
        self.canale = int(canale)

    def _crea_socket(self):
        if not hasattr(socket, "AF_BLUETOOTH"):
            raise StampanteNonRaggiungibile("questo Python non supporta il Bluetooth (AF_BLUETOOTH mancante)")
        return socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)

    def _connetti(self, s):
        s.connect((self.mac, self.canale))

    def _descrizione(self):
        return f"stampante Bluetooth {self.mac}"


class TrasportoRete(_TrasportoSocket):
    def __init__(self, indirizzo, porta=9100, **kw):
        super().__init__(**kw)
        self.indirizzo = indirizzo
        self.porta = int(porta)

    def _crea_socket(self):
        return socket.socket(socket.AF_INET, socket.SOCK_STREAM)

    def _connetti(self, s):
        s.connect((self.indirizzo, self.porta))

    def _descrizione(self):
        return f"stampante di rete {self.indirizzo}:{self.porta}"


def crea_trasporto(cfg):
    """cfg = sezione [stampante] del config.ini."""
    comuni = dict(
        ritardo_blocchi=cfg.getfloat("ritardo_tra_blocchi", fallback=0.0),
        attesa_dopo_invio=cfg.getfloat("attesa_dopo_invio", fallback=1.0),
    )
    modo = cfg.get("trasporto", "usb").strip().lower()
    if modo == "usb":
        return TrasportoFile(cfg.get("usb_dispositivo", "/dev/usb/lp0"), **comuni)
    if modo == "file":   # solo per le prove
        return TrasportoFile(cfg.get("file_prova", "uscita_prova.bin"), **comuni)
    if modo == "bluetooth":
        return TrasportoBluetooth(cfg.get("bluetooth_mac"), cfg.getint("bluetooth_canale", fallback=1), **comuni)
    if modo == "rete":
        return TrasportoRete(cfg.get("rete_ip"), cfg.getint("rete_porta", fallback=9100), **comuni)
    raise ValueError(f"trasporto sconosciuto: {modo!r} (usa usb, bluetooth o rete)")
