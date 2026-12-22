"""Zutaten mehrerer Rezepte zu einer Einkaufsliste zusammenfassen."""

from dataclasses import dataclass, field
from typing import Any

from .tandoor import menge_text

# Einheit: (gemeinsame Einheit, Faktor)
EINHEITEN = {
    "g": ("g", 1),
    "gramm": ("g", 1),
    "kg": ("g", 1000),
    "kilogramm": ("g", 1000),
    "ml": ("ml", 1),
    "milliliter": ("ml", 1),
    "l": ("ml", 1000),
    "liter": ("ml", 1000),
}
GROSS = {"g": "kg", "ml": "l"}


@dataclass
class Posten:
    name: str
    mengen: dict[str, float] = field(default_factory=dict)
    notizen: list[str] = field(default_factory=list)
    rezepte: list[str] = field(default_factory=list)
    da: bool = False
    # Mindestens ein Rezept nennt keine Menge.
    offen: bool = False

    def menge(self) -> str:
        teile = [_menge(wert, einheit) for einheit, wert in self.mengen.items()]
        if self.offen and teile:
            teile.append("etwas mehr")
        return " + ".join(teile)


def _menge(wert: float, einheit: str) -> str:
    if einheit in GROSS:
        if wert >= 1000:
            return f"{menge_text(wert / 1000)} {GROSS[einheit]}"
        if wert >= 10:
            wert = round(wert)
    return f"{menge_text(wert)} {einheit}".strip()


def portionen_von(rezept: dict[str, Any]) -> float:
    return float(rezept.get("servings") or 1)


def namen(text: str) -> set[str]:
    return {n.strip().casefold() for n in text.replace("\n", ",").split(",") if n.strip()}


def im_vorrat(name: str, vorrat: set[str]) -> bool:
    """„Wasser“ gilt auch für „Wasser zum Kochen“, aber nicht für „Wassermelone“."""
    name = name.casefold()
    return any(name == v or name.startswith((f"{v} ", f"{v},")) for v in vorrat)


def sammle(rezepte: list[tuple[dict[str, Any], float]], vorrat: set[str]) -> list[Posten]:
    """rezepte: Tandoor-Daten und gewünschte Portionen. vorrat: Namen in Kleinschreibung."""
    ergebnis: dict[str, Posten] = {}
    for rezept, portionen in rezepte:
        faktor = portionen / portionen_von(rezept)
        for schritt in rezept["steps"]:
            for zutat in schritt["ingredients"]:
                lebensmittel = zutat.get("food")
                if zutat.get("is_header") or not lebensmittel:
                    continue
                name = lebensmittel["name"].strip()
                posten = ergebnis.setdefault(name.casefold(), Posten(name))
                posten.da = (
                    posten.da
                    or bool(lebensmittel.get("food_onhand"))
                    or bool(lebensmittel.get("ignore_shopping"))
                    or im_vorrat(name, vorrat)
                )
                if rezept["name"] not in posten.rezepte:
                    posten.rezepte.append(rezept["name"])
                notiz = (zutat.get("note") or "").strip()
                if notiz and notiz not in posten.notizen:
                    posten.notizen.append(notiz)
                menge = 0 if zutat.get("no_amount") else float(zutat.get("amount") or 0)
                if not menge:
                    posten.offen = True
                    continue
                einheit = ((zutat.get("unit") or {}).get("name") or "").strip()
                gemeinsam, mal = EINHEITEN.get(einheit.casefold(), (einheit, 1))
                bisher = posten.mengen.get(gemeinsam, 0)
                posten.mengen[gemeinsam] = bisher + menge * mal * faktor
    return sorted(ergebnis.values(), key=lambda p: p.name.casefold())
