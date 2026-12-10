"""
foglietto.py — costruisce il foglietto cucina a partire da un ordine di Firestore.

Il foglietto viene DISEGNATO come immagine (nero su bianco) e poi inviato alla
stampante come immagine ESC/POS. Vantaggio: non dipende dalla tabella dei
caratteri della stampante (accenti, "×", ecc. escono sempre giusti) e l'anteprima
PNG che puoi generare sul computer è identica a ciò che esce su carta.
"""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont

_SENZA_DITHER = getattr(getattr(Image, "Dither", Image), "NONE", 0)

# ------------------------------------------------------------------
# Testi dell'ordine (copia fedele di qtyLabel / buildMods di app.js)
# ------------------------------------------------------------------

def etichetta_quantita(item):
    unita = item.get("unit")
    if unita and unita != "pezzo":
        return f"{item.get('qty', 1)} {unita} di"
    return f"{item.get('qty', 1)}×"


def modifiche_piatto(item):
    """Righe di aggiunte / rimozioni / varianti. Niente prezzi."""
    famiglia = item.get("famiglia")
    if famiglia:
        righe = []
        for i, g in enumerate(famiglia):
            sub = []
            if g.get("removed"):
                sub.append("senza " + ", ".join(g["removed"]))
            if g.get("added"):
                sub.append("+ " + ", ".join(a.get("name", "") for a in g["added"]))
            if g.get("varianti"):
                sub.append(", ".join(v.get("name", "") for v in g["varianti"]))
            testo = f"Gusto {i + 1}: {g.get('name', '')}"
            if sub:
                testo += " (" + " · ".join(sub) + ")"
            righe.append(testo)
        return righe

    mods = []
    if item.get("removed"):
        mods.append("SENZA " + ", ".join(item["removed"]))
    if item.get("added"):
        mods.append("+ " + ", ".join(a.get("name", "") for a in item["added"]))
    if item.get("varianti"):
        mods.append(", ".join(v.get("name", "") for v in item["varianti"]))
    return mods


def piatti_del_reparto(ordine, reparto="cucina"):
    return [i for i in (ordine.get("items") or []) if (i.get("reparto") or "cucina") == reparto]


def _a_datetime(valore):
    """Timestamp di Firestore (datetime) o stringa ISO → datetime con fuso, oppure None."""
    if valore is None:
        return None
    if isinstance(valore, datetime):
        return valore if valore.tzinfo else valore.replace(tzinfo=timezone.utc)
    try:
        return datetime.fromisoformat(str(valore).replace("Z", "+00:00"))
    except ValueError:
        return None


def intestazione(ordine, fuso):
    """
    Restituisce (titolo_grande, sottotitolo, riga_ritiro_o_None, sottotitolo_grande).
    Tavolo:  ("TAVOLO 3", "Sala 1", None, False)
    Asporto: ("ASPORTO", "Mario", "RITIRO ore 20:30", True)
    """
    etichetta = (ordine.get("tableLabel") or ordine.get("table") or "").strip()
    ritiro, grande = None, False
    if etichetta.lower().startswith("asporto"):
        nome = etichetta.split(":", 1)[1].strip() if ":" in etichetta else ""
        titolo, sotto, grande = "ASPORTO", nome, True
        pronto = _a_datetime(ordine.get("readyBy"))
        if pronto:
            ritiro = "RITIRO ore " + pronto.astimezone(fuso).strftime("%H:%M")
    elif " · " in etichetta:
        sala, tavolo = etichetta.split(" · ", 1)
        titolo, sotto = tavolo.strip().upper(), sala.strip()
    else:
        titolo, sotto = etichetta.upper(), ""
    return titolo, sotto, ritiro, grande


# ------------------------------------------------------------------
# Disegno
# ------------------------------------------------------------------

class Stile:
    """Misure in punti stampante (a 203 dpi 576 punti = 72 mm)."""
    def __init__(self, larghezza=576, percorso_font=None):
        self.larghezza = larghezza
        self.margine = 20
        self.font_path = percorso_font
        self.f_titolo = self._font(64)
        self.f_sotto = self._font(32)
        self.f_ritiro = self._font(44)
        self.f_piatto = self._font(44)
        self.f_mod = self._font(34)
        self.f_nota = self._font(34)
        self.f_piccolo = self._font(24)
        self.f_avviso = self._font(34)

    def _font(self, dimensione):
        if self.font_path:
            return ImageFont.truetype(self.font_path, dimensione)
        return ImageFont.load_default(size=dimensione)


def _a_capo(testo, font, larghezza_max):
    """Spezza il testo in righe che stanno nella larghezza (misura in pixel reali)."""
    righe, corrente = [], ""
    for parola in str(testo).split():
        prova = f"{corrente} {parola}".strip()
        if font.getlength(prova) <= larghezza_max or not corrente:
            corrente = prova
            # parola singola più larga della riga: la spezziamo a caratteri
            while font.getlength(corrente) > larghezza_max and len(corrente) > 1:
                taglio = len(corrente)
                while taglio > 1 and font.getlength(corrente[:taglio]) > larghezza_max:
                    taglio -= 1
                righe.append(corrente[:taglio])
                corrente = corrente[taglio:]
        else:
            righe.append(corrente)
            corrente = parola
    if corrente:
        righe.append(corrente)
    return righe or [""]


def disegna_foglietto(ordine, stile, fuso, reparto="cucina", possibile_doppione=False, id_breve=""):
    """Restituisce un'immagine PIL in bianco e nero pronta per la stampa."""
    L, M = stile.larghezza, stile.margine
    util = L - 2 * M
    piatti = piatti_del_reparto(ordine, reparto)
    titolo, sotto, ritiro, sotto_grande = intestazione(ordine, fuso)
    creato = _a_datetime(ordine.get("createdAt"))
    quando = creato.astimezone(fuso) if creato else datetime.now(fuso)

    # Elenco di "blocchi" da disegnare: (tipo, righe, font, rientro, spazio_dopo)
    blocchi = []
    if possibile_doppione:
        blocchi.append(("avviso", _a_capo("POSSIBILE DOPPIONE: controlla se è già uscito", stile.f_avviso, util - 20),
                        stile.f_avviso, 0, 14))
    blocchi.append(("titolo", _a_capo(titolo, stile.f_titolo, util), stile.f_titolo, 0, 4))
    if sotto:
        f_sotto = stile.f_ritiro if sotto_grande else stile.f_sotto
        blocchi.append(("titolo" if sotto_grande else "testo", _a_capo(sotto, f_sotto, util), f_sotto, 0, 6))
    if ritiro:
        blocchi.append(("ritiro", _a_capo(ritiro, stile.f_ritiro, util - 20), stile.f_ritiro, 0, 10))
    blocchi.append(("testo", [quando.strftime("%d/%m/%Y  ore %H:%M")], stile.f_piccolo, 0, 14))
    blocchi.append(("linea", [], None, 0, 14))

    for n, item in enumerate(piatti):
        blocchi.append(("piatto",
                        _a_capo(f"{etichetta_quantita(item)} {item.get('name', '')}", stile.f_piatto, util),
                        stile.f_piatto, 0, 2))
        for mod in modifiche_piatto(item):
            blocchi.append(("testo", _a_capo(mod, stile.f_mod, util - 24), stile.f_mod, 24, 2))
        if item.get("note"):
            blocchi.append(("testo", _a_capo(f"NOTA: {item['note']}", stile.f_nota, util - 24), stile.f_nota, 24, 2))
        blocchi.append(("sep" if n < len(piatti) - 1 else "spazio", [], None, 0, 12))

    if not piatti:
        blocchi.append(("testo", ["(nessun piatto di cucina)"], stile.f_mod, 0, 10))

    if id_breve:
        blocchi.append(("testo", [f"#{id_breve}"], stile.f_piccolo, 0, 4))

    # Prima passata: altezza totale
    def altezza_riga(font):
        box = font.getbbox("Ågy")
        return int((box[3] - box[1]) * 1.25) + 4

    altezza = M
    for tipo, righe, font, rientro, dopo in blocchi:
        if tipo in ("linea", "sep"):
            altezza += 12
        elif tipo == "spazio":
            pass
        else:
            extra = 16 if tipo in ("ritiro", "avviso") else 0
            altezza += len(righe) * altezza_riga(font) + extra
        altezza += dopo
    altezza += M

    img = Image.new("L", (L, altezza), 255)
    d = ImageDraw.Draw(img)
    y = M
    for tipo, righe, font, rientro, dopo in blocchi:
        if tipo == "linea":
            d.line([(M, y + 4), (L - M, y + 4)], fill=0, width=3)
            y += 12
        elif tipo == "sep":
            for x in range(M, L - M, 12):
                d.line([(x, y + 4), (x + 5, y + 4)], fill=0, width=2)
            y += 12
        elif tipo == "spazio":
            pass
        elif tipo in ("ritiro", "avviso"):
            h = len(righe) * altezza_riga(font) + 16
            d.rectangle([M, y, L - M, y + h], fill=0)
            yy = y + 8
            for r in righe:
                larg = font.getlength(r)
                d.text(((L - larg) / 2, yy), r, font=font, fill=255)
                yy += altezza_riga(font)
            y += h
        else:
            for r in righe:
                if tipo == "titolo" or (tipo == "testo" and font in (stile.f_sotto, stile.f_piccolo) and rientro == 0):
                    larg = font.getlength(r)
                    d.text(((L - larg) / 2, y), r, font=font, fill=0)
                else:
                    d.text((M + rientro, y), r, font=font, fill=0)
                y += altezza_riga(font)
        y += dopo
    return img.convert("1", dither=_SENZA_DITHER)


# ------------------------------------------------------------------
# ESC/POS
# ------------------------------------------------------------------

def immagine_a_escpos(img, taglia=True, altezza_banda=256, avanzamento=4):
    """
    Converte l'immagine 1-bit in comandi ESC/POS (GS v 0, a bande).
    Tutte le stampanti termiche ESC/POS 80 mm capiscono questo comando.
    """
    if img.mode != "1":
        img = img.convert("1", dither=_SENZA_DITHER)
    larghezza, altezza = img.size
    if larghezza % 8:
        nuova = Image.new("1", (larghezza + 8 - larghezza % 8, altezza), 1)
        nuova.paste(img, (0, 0))
        img, larghezza = nuova, nuova.size[0]
    byte_per_riga = larghezza // 8
    # In PIL "1": 0 = nero. In ESC/POS bit 1 = punto nero → invertiamo.
    pixels = img.tobytes()  # 1 = bianco in PIL, MSB = pixel più a sinistra
    invertiti = bytes(b ^ 0xFF for b in pixels)

    out = bytearray(b"\x1b@")  # ESC @ : inizializza
    for inizio in range(0, altezza, altezza_banda):
        h = min(altezza_banda, altezza - inizio)
        out += b"\x1dv0\x00" + bytes([byte_per_riga & 0xFF, byte_per_riga >> 8, h & 0xFF, h >> 8])
        out += invertiti[inizio * byte_per_riga:(inizio + h) * byte_per_riga]
    out += b"\x1bd" + bytes([avanzamento])        # ESC d n : avanza n righe
    if taglia:
        out += b"\x1dVB\x00"                       # GS V 66 0 : taglio parziale
    return bytes(out)


def fuso_orario(nome):
    return ZoneInfo(nome)
