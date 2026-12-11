#!/usr/bin/env python3
"""
crea_ordine_prova.py — scrive UN ordine di prova nel database, per verificare
tutto il giro: database -> Raspberry -> stampante.

ATTENZIONE: l'ordine compare anche nelle schermate Cucina dell'app, come
"PROVA STAMPA". Usalo sul progetto di PROVA; poi cancellalo dall'archivio
(oppure usa Impostazioni -> azzera ordini attivi).
"""
import argparse, configparser, os, sys

import firebase_admin
from firebase_admin import credentials, firestore

ap = argparse.ArgumentParser()
ap.add_argument("--config", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.ini"))
a = ap.parse_args()
cfg = configparser.ConfigParser()
cfg.BOOLEAN_STATES = {**cfg.BOOLEAN_STATES, "si": True, "sì": True}
if not cfg.read(a.config, encoding="utf-8"):
    sys.exit(f"Config non trovato: {a.config}")

firebase_admin.initialize_app(credentials.Certificate(cfg.get("firebase", "chiave")))
db = firestore.client()
print(f"Sto per scrivere un ordine di prova nel progetto Firebase: {db.project}")
if input("Confermi? (s/n) ").strip().lower() != "s":
    sys.exit("Annullato.")

ref = db.collection("orders").add({
    "table": "prova", "tableLabel": "Sala 1 · Tavolo 99 (PROVA STAMPA)",
    "createdAt": firestore.SERVER_TIMESTAMP, "archived": False,
    "statusCucina": "nuovo", "stampaCucina": "da_stampare",
    "items": [
        {"name": "Margherita", "qty": 2, "reparto": "cucina", "price": 6.5, "lineTotal": 13,
         "removed": ["Mozzarella"], "added": [], "varianti": [], "note": "prova"},
        {"name": "Birra", "qty": 1, "reparto": "bar", "price": 3, "lineTotal": 3},
    ],
})
print("Ordine creato. Il foglietto dovrebbe uscire entro pochi secondi.")
