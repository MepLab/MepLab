"""Schritte und Vorschau als lesbaren Text ausgeben."""

from .modell import PLATZHALTER, Einstellung, Rezeptdatei, Schritt

ZUBEHOER = {
    "varoma": "Varoma",
    "gareinsatz": "Gareinsatz",
    "varoma_und_gareinsatz": "Varoma und Gareinsatz",
}


def zahl(wert: float) -> str:
    return f"{wert:g}".replace(".", ",")


def zeit_text(sekunden: float) -> str:
    if sekunden < 60 or sekunden != int(sekunden):
        return f"{zahl(sekunden)} Sek."
    minuten, rest = divmod(int(sekunden), 60)
    return f"{minuten} Min. {rest} Sek." if rest else f"{minuten} Min."


def einstellung_text(e: Einstellung) -> str:
    teile: list[str] = []
    namen = {
        "kneten": "Teig kneten",
        "anbraten": "Anbraten",
        "dampfgaren": "Dampfgaren",
        "turbo": "Turbo",
        "puerieren": "Pürieren",
        "erwaermen": "Erwärmen",
        "reis": "Reis kochen",
    }
    if e.modus in namen:
        teile.append(namen[e.modus])
    if e.sekunden is not None:
        teile.append(zeit_text(e.sekunden))
    if e.temperatur is not None:
        teile.append(f"{e.temperatur}°C")
    if e.zubehoer:
        teile.append(ZUBEHOER[e.zubehoer])
    if e.leistung:
        teile.append(e.leistung.capitalize())
    if e.impulse is not None:
        teile.append(f"{e.impulse} Mal")
    if e.linkslauf:
        teile.append("Linkslauf")
    if e.stufe == "sanft":
        teile.append("Sanftrührstufe")
    elif e.stufe:
        teile.append(f"Stufe {e.stufe.replace('.', ',')}")
    return "/".join(teile)


def schritt_text(schritt: Schritt) -> str:
    if schritt.einstellung is None:
        return schritt.text
    return schritt.text.replace(PLATZHALTER, einstellung_text(schritt.einstellung), 1)


def tandoor_text(datei: Rezeptdatei) -> str:
    """Die TM7-Fassung als Text für einen eigenen Schritt in Tandoor."""
    zeilen = [f"Für den Thermomix TM7, {zahl(datei.original.portionen)} Portionen:", ""]
    for i, s in enumerate(datei.vorschlag.schritte, 1):
        text = s.text
        if s.einstellung:
            text = text.replace(PLATZHALTER, f"**{einstellung_text(s.einstellung)}**", 1)
        zeilen.append(f"{i}. {text}")
    zeilen += ["", "*Automatisch erstellt. Die App TM7-Rezepte überschreibt Änderungen hier.*"]
    return "\n".join(zeilen)


def vorschau(datei: Rezeptdatei, fehler: list[str], warnungen: list[str]) -> str:
    o, v = datei.original, datei.vorschlag
    zeilen = [
        f"# {o.name}",
        "",
        f"{zahl(o.portionen)} Portionen, {v.arbeitszeit_min} Min. Arbeit, {v.gesamtzeit_min} Min. gesamt",
        "",
    ]
    if fehler:
        zeilen += ["## Muss korrigiert werden", "", *(f"- {f}" for f in fehler), ""]
    if warnungen:
        zeilen += ["## Bitte prüfen", "", *(f"- {w}" for w in warnungen), ""]
    zeilen += ["## Zutaten", "", *(f"- {z}" for z in o.zutaten), "", "## TM7-Fassung", ""]
    zeilen += [f"{i}. {schritt_text(s)}" for i, s in enumerate(v.schritte, 1)]
    if v.hinweise:
        zeilen += ["", "## Hinweise", "", *(f"- {h}" for h in v.hinweise)]
    zeilen += ["", "## Original", ""]
    zeilen += [f"{i}. {s}" for i, s in enumerate(o.schritte, 1)]
    return "\n".join(zeilen) + "\n"
