"""Merkt sich, was die App auf welche Liste gesetzt hat.

So trägt ein zweites Senden nichts doppelt ein, und eine Planänderung ersetzt nur den eigenen Anteil.
"""

from datetime import date
from pathlib import Path
from typing import Any

from pydantic import Field, ValidationError

from .hausliste import Hauslisten
from .modell import Streng


class Eintrag(Streng):
    name: str
    fremd: str = ""  # stand schon auf der Liste, bevor die App etwas ergänzt hat
    plan: str | None = None  # Anteil aus dem Wochenplan, leer heißt: ohne Menge
    kennung: str | None = None  # zu welchem Wochenplan der Anteil gehört
    sonst: str = ""  # Anteile anderer Einkäufe
    tag: date = Field(default_factory=date.today)

    def text(self) -> str:
        return " + ".join(t for t in (self.fremd, self.plan, self.sonst) if t)


class Merkzettel(Streng):
    zuletzt: str | None = None
    listen: dict[str, dict[str, Eintrag]] = Field(default_factory=dict)


def lies(pfad: Path) -> Merkzettel:
    try:
        return Merkzettel.model_validate_json(pfad.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValidationError):
        return Merkzettel()


def schreibe(pfad: Path, zettel: Merkzettel) -> None:
    pfad.write_text(zettel.model_dump_json(indent=2), encoding="utf-8")


def _nach_namen(offen: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {p["summary"].casefold(): p for p in offen}


def _menge(posten: dict[str, Any]) -> str:
    return (posten.get("description") or "").strip()


def stand(zettel: Merkzettel, liste: str, offen: list[dict[str, Any]], plan: str | None) -> Any:
    """Was auf der Liste steht und was die App für diesen Wochenplan schon gesendet hat."""
    eigene = zettel.listen.get(liste, {})
    auf_liste = _nach_namen(offen)
    ergebnis = {"offen": [], "erledigt": []}
    for schluessel, posten in auf_liste.items():
        e = eigene.get(schluessel)
        # Hat jemand den Eintrag geändert, gehört er nicht mehr der App.
        eigen = e is not None and e.text() == _menge(posten)
        ergebnis["offen"].append(
            {
                "name": posten["summary"],
                "menge": _menge(posten),
                "plan": e.plan if eigen else None,
            }
        )
    for schluessel, e in eigene.items():
        if schluessel not in auf_liste and plan is not None and e.kennung == plan:
            ergebnis["erledigt"].append(
                {"name": e.name, "menge": e.plan or "", "tag": e.tag.isoformat()}
            )
    return ergebnis


async def trage_ein(
    ziel: Hauslisten,
    liste: dict[str, Any],
    zettel: Merkzettel,
    offen: list[dict[str, Any]],
    name: str,
    menge: str,
    plan: str | None,
) -> None:
    """Setzt eine Zutat auf die Liste oder ändert den vorhandenen Eintrag."""
    if not liste["beschreibung"]:
        text = f"{name} ({menge})" if menge else name
        if plan is None or text.casefold() not in _nach_namen(offen):
            await ziel.eintragen(liste, name, menge)
        return
    eigene = zettel.listen.setdefault(liste["id"], {})
    schluessel = name.casefold()
    posten = _nach_namen(offen).get(schluessel)
    bisher = eigene.get(schluessel)
    if posten is None:
        neu = Eintrag(name=name)
    elif bisher is not None and bisher.text() == _menge(posten):
        neu = bisher.model_copy(update={"tag": date.today()})
    else:
        neu = Eintrag(name=name, fremd=_menge(posten))
    if plan is None:
        neu.sonst = " + ".join(t for t in (neu.sonst, menge) if t)
    else:
        neu.plan, neu.kennung = menge, plan
    if posten is None:
        await ziel.eintragen(liste, name, neu.text())
    elif neu.text() != _menge(posten):
        await ziel.aendern(liste["id"], posten["uid"], neu.text())
    eigene[schluessel] = neu


async def nimm_weg(
    ziel: Hauslisten, liste: str, zettel: Merkzettel, offen: list[dict[str, Any]], name: str
) -> None:
    """Entfernt nur den Anteil aus dem Wochenplan. Alles andere bleibt stehen."""
    eigene = zettel.listen.get(liste, {})
    schluessel = name.casefold()
    bisher, posten = eigene.get(schluessel), _nach_namen(offen).get(schluessel)
    if bisher is None or bisher.plan is None or posten is None:
        return
    if bisher.text() != _menge(posten):
        return
    rest = bisher.model_copy(update={"plan": None, "kennung": None})
    if rest.text():
        await ziel.aendern(liste, posten["uid"], rest.text())
        eigene[schluessel] = rest
    else:
        await ziel.entfernen(liste, posten["uid"])
        del eigene[schluessel]
