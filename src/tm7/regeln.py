"""Feste Prüfregeln. Fehler verhindern das Hochladen, Warnungen nicht."""

import re

from .anzeige import einstellung_text, schritt_text
from .modell import PLATZHALTER, Einstellung, Original, Vorschlag

# Werte, die der Cookidoo-Editor für eigene Rezepte zulässt.
TEMPERATUREN = {37, 98, *range(40, 121, 5)}
ANBRATEN = set(range(140, 161, 5))
STUFEN = {"sanft"} | {f"{s / 2:g}" for s in range(1, 21)}
MAX_SEKUNDEN = 99 * 60
MAX_FUELLMENGE = 2200

FELDER: dict[str, tuple[set[str], set[str]]] = {
    # Modus: (Pflichtfelder, zusätzlich erlaubte Felder)
    "manuell": ({"sekunden", "stufe"}, {"temperatur", "linkslauf"}),
    "kneten": ({"sekunden"}, set()),
    "anbraten": ({"sekunden", "temperatur", "leistung"}, set()),
    "dampfgaren": ({"sekunden", "stufe", "zubehoer"}, {"linkslauf"}),
    "turbo": ({"sekunden", "impulse"}, set()),
    "puerieren": ({"sekunden", "stufe"}, set()),
    "erwaermen": ({"temperatur", "stufe"}, set()),
    "reis": (set(), set()),
}
MENGE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(kg|g|ml|l)\b", re.IGNORECASE)


def pruefe_einstellung(e: Einstellung) -> list[str]:
    fehler = []
    gesetzt = {n for n, w in e.model_dump().items() if n != "modus" and w not in (None, False)}
    pflicht, erlaubt = FELDER[e.modus]
    if fehlt := pflicht - gesetzt:
        fehler.append(f"Modus {e.modus}: es fehlt {', '.join(sorted(fehlt))}.")
    if zu_viel := gesetzt - pflicht - erlaubt:
        fehler.append(f"Modus {e.modus}: nicht erlaubt ist {', '.join(sorted(zu_viel))}.")

    if e.stufe is not None and e.stufe not in STUFEN:
        fehler.append(f'Stufe {e.stufe} gibt es nicht (erlaubt: "sanft" oder 0.5 bis 10).')
    elif e.stufe not in (None, "sanft"):
        if e.temperatur is not None and float(e.stufe) > 6:
            fehler.append(f"Stufe {e.stufe} mit Hitze ist gefährlich, höchstens Stufe 6.")
        if e.modus == "dampfgaren" and float(e.stufe) > 5:
            fehler.append("Beim Dampfgaren ist höchstens Stufe 5 erlaubt.")

    if e.temperatur is not None:
        werte = ANBRATEN if e.modus == "anbraten" else TEMPERATUREN
        if e.temperatur not in werte:
            liste = ", ".join(map(str, sorted(werte)))
            fehler.append(f"{e.temperatur} °C ist im Modus {e.modus} nicht erlaubt ({liste}).")

    if e.sekunden is not None:
        if e.modus == "turbo":
            if e.sekunden not in (0.5, 1, 2):
                fehler.append("Turbo erlaubt nur 0.5, 1 oder 2 Sekunden.")
        elif e.sekunden != int(e.sekunden) or not 1 <= e.sekunden <= MAX_SEKUNDEN:
            fehler.append(
                "Die Zeit muss zwischen 1 Sekunde und 99 Minuten liegen, in ganzen Sekunden."
            )
        elif e.modus == "anbraten" and e.sekunden > 30 * 60:
            fehler.append("Anbraten ist auf 30 Minuten begrenzt.")
    if e.impulse is not None and not 1 <= e.impulse <= 10:
        fehler.append("Turbo erlaubt 1 bis 10 Impulse.")
    return fehler


def finde_wort(text: str, wort: str) -> tuple[int, int] | None:
    """Erste Fundstelle. Die Cookidoo-Bibliothek markiert ebenfalls die erste."""
    start = text.find(wort) if wort.strip() else -1
    if start < 0:
        return None
    ende = start + len(wort)
    im_wort = (start > 0 and text[start - 1].isalnum() and text[start].isalnum()) or (
        ende < len(text) and text[ende].isalnum() and text[ende - 1].isalnum()
    )
    return None if im_wort else (start, ende)


def mengen(text: str) -> list[tuple[float, str]]:
    ergebnis = []
    for treffer in MENGE.finditer(text):
        wert, einheit = float(treffer[1].replace(",", ".")), treffer[2].lower()
        if einheit in ("kg", "l"):
            wert, einheit = wert * 1000, "g" if einheit == "kg" else "ml"
        ergebnis.append((round(wert, 2), einheit))
    return ergebnis


def pruefe(original: Original, vorschlag: Vorschlag) -> tuple[list[str], list[str]]:
    """Liefert (Fehler, Warnungen)."""
    fehler: list[str] = []
    warnungen = list(original.warnungen)
    if not vorschlag.schritte:
        fehler.append("Es gibt keine Schritte.")
    if (
        not 0 <= vorschlag.arbeitszeit_min <= vorschlag.gesamtzeit_min
        or not vorschlag.gesamtzeit_min
    ):
        fehler.append("Die Arbeitszeit muss kleiner oder gleich der Gesamtzeit sein.")

    benutzt: set[int] = set()
    bekannt = {m for z in original.zutaten for m in mengen(z)}
    for nr, schritt in enumerate(vorschlag.schritte, 1):
        ort = f"Schritt {nr}"
        if not schritt.text.strip():
            fehler.append(f"{ort}: Der Text ist leer.")
        anzahl = schritt.text.count(PLATZHALTER)
        if schritt.einstellung is None:
            if anzahl:
                fehler.append(f"{ort}: {PLATZHALTER} steht im Text, aber die Einstellung fehlt.")
        else:
            if anzahl != 1:
                fehler.append(f"{ort}: Der Text muss {PLATZHALTER} genau einmal enthalten.")
            fehler += [f"{ort}: {f}" for f in pruefe_einstellung(schritt.einstellung)]

        text = schritt_text(schritt)
        belegt = []
        if schritt.einstellung is not None and anzahl == 1:
            label = einstellung_text(schritt.einstellung)
            start = schritt.text.index(PLATZHALTER)
            if text.find(label) != start:
                fehler.append(f"{ort}: „{label}“ darf nicht zusätzlich im Text stehen.")
            belegt.append((start, start + len(label)))
        for verweis in schritt.zutaten:
            if not 1 <= verweis.nr <= len(original.zutaten):
                fehler.append(f"{ort}: Zutat Nr. {verweis.nr} gibt es nicht.")
                continue
            stelle = finde_wort(text, verweis.wort)
            if stelle is None:
                fehler.append(f"{ort}: „{verweis.wort}“ steht nicht als ganzes Wort im Text.")
                continue
            if any(stelle[0] < b and a < stelle[1] for a, b in belegt):
                fehler.append(f"{ort}: „{verweis.wort}“ überschneidet sich mit einer Markierung.")
                continue
            belegt.append(stelle)
            benutzt.add(verweis.nr)
        for wert, einheit in mengen(schritt.text):
            if (wert, einheit) not in bekannt:
                warnungen.append(
                    f"{ort}: {wert:g} {einheit} steht so nicht in der Zutatenliste. "
                    "Teilmenge, Wasser zum Dämpfen oder Fehler?"
                )

    for nr, zutat in enumerate(original.zutaten, 1):
        if nr not in benutzt:
            fehler.append(f"Zutat Nr. {nr} ({zutat}) kommt in keinem Schritt vor.")
    summe = sum(wert for z in original.zutaten for wert, _ in mengen(z)[:1])
    if summe > MAX_FUELLMENGE:
        warnungen.append(
            f"Die Zutaten wiegen zusammen etwa {summe:g} g, der Mixtopf fasst 2,2 Liter. "
            "Passt alles hinein, oder sind weniger Portionen besser?"
        )
    return fehler, warnungen
