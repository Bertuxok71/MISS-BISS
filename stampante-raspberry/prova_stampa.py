#!/usr/bin/env python3
"""
prova_stampa.py — prova la stampante SENZA toccare il database.

  python prova_stampa.py                  stampa un foglietto di prova sulla stampante del config.ini
  python prova_stampa.py --png prova.png  salva l'anteprima come immagine (utile anche sul Mac)
  python prova_stampa.py --config altro.ini
"""
import argparse, configparser, os, sys
from datetime import datetime, timezone

from foglietto import Stile, disegna_foglietto, fuso_orario, immagine_a_escpos
from trasporto import crea_trasporto

ESEMPIO = {
    "tableLabel": "Sala 1 · Tavolo 7",
    "createdAt": datetime.now(timezone.utc),
    "items": [
        {"name": "Margherita", "qty": 2, "reparto": "cucina", "removed": ["Mozzarella"],
         "varianti": [{"name": "Impasto doppio (doppia pasta)"}], "note": "una ben cotta"},
        {"name": "Capricciosa", "qty": 1, "reparto": "cucina", "removed": ["Carciofi"],
         "added": [{"name": "Ingrediente aggiuntivo (piccolo)"}]},
        {"name": "Birra", "qty": 1, "reparto": "bar"},
    ],
}

ap = argparse.ArgumentParser()
ap.add_argument("--config", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.ini"))
ap.add_argument("--png")
a = ap.parse_args()

cfg = configparser.ConfigParser()
cfg.BOOLEAN_STATES = {**cfg.BOOLEAN_STATES, "si": True, "sì": True}
if not cfg.read(a.config, encoding="utf-8"):
    sys.exit(f"Config non trovato: {a.config}")
st = cfg["stampante"]
img = disegna_foglietto(ESEMPIO, Stile(st.getint("larghezza_punti", fallback=576), st.get("font", None)),
                        fuso_orario(cfg.get("generale", "fuso_orario", fallback="Europe/Rome")), id_breve="PROVA")
if a.png:
    img.convert("L").save(a.png)
    print("Anteprima salvata in", a.png)
    sys.exit(0)

t = crea_trasporto(st)
t.apri()
try:
    print("Stato carta:", t.controlla_carta() or "non rilevabile (normale con il cavo USB)")
    t.invia(immagine_a_escpos(img, taglia=st.getboolean("taglierina", fallback=True)))
finally:
    t.chiudi()
print("Foglietto di prova inviato.")
