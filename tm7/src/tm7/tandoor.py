"""Rezepte aus Tandoor lesen."""

from typing import Any

import aiohttp

from .fehler import TM7Fehler
from .modell import Original


class Tandoor:
    def __init__(self, session: aiohttp.ClientSession, url: str, token: str) -> None:
        self._session = session
        self._url = url.rstrip("/").removesuffix("/api")
        self._headers = {"Authorization": f"Bearer {token}"}

    async def _get(self, pfad: str, **params: str) -> Any:
        try:
            async with self._session.get(
                f"{self._url}/api/{pfad}", headers=self._headers, params=params
            ) as antwort:
                if antwort.status in (401, 403):
                    raise TM7Fehler("Tandoor lehnt den Zugriff ab. Bitte TANDOOR_TOKEN prüfen.")
                if antwort.status == 404:
                    raise TM7Fehler("Tandoor kennt dieses Rezept nicht.")
                if antwort.status >= 400:
                    raise TM7Fehler(f"Tandoor meldet Fehler {antwort.status}.")
                return await antwort.json()
        except (aiohttp.ClientError, TimeoutError, ValueError) as e:
            raise TM7Fehler(f"Tandoor ist nicht erreichbar oder antwortet nicht lesbar: {e}") from e

    async def suche(self, text: str = "") -> list[tuple[int, str]]:
        daten = await self._get("recipe/", query=text, page_size="50")
        return [(r["id"], r["name"]) for r in daten["results"]]

    async def rezept(self, rezept_id: int) -> Original:
        return lese_rezept(await self._get(f"recipe/{rezept_id}/"))


def menge_text(menge: float) -> str:
    return f"{menge:.2f}".rstrip("0").rstrip(".").replace(".", ",")


def zutat_text(zutat: dict[str, Any]) -> str:
    teile = []
    if not zutat.get("no_amount") and zutat.get("amount"):
        teile.append(menge_text(float(zutat["amount"])))
        if zutat.get("unit"):
            teile.append(zutat["unit"]["name"])
    teile.append(zutat["food"]["name"])
    text = " ".join(teile)
    notiz = (zutat.get("note") or "").strip()
    return f"{text}, {notiz}" if notiz else text


def lese_rezept(daten: dict[str, Any]) -> Original:
    zutaten: list[str] = []
    schritte: list[str] = []
    warnungen: list[str] = []
    for schritt in sorted(daten["steps"], key=lambda s: s.get("order") or 0):
        for zutat in sorted(schritt["ingredients"], key=lambda z: z.get("order") or 0):
            if zutat.get("is_header") or not zutat.get("food"):
                continue
            zutaten.append(zutat_text(zutat))
        text = (schritt.get("instruction") or "").strip()
        if text:
            titel = (schritt.get("name") or "").strip()
            schritte.append(f"{titel}: {text}" if titel else text)
        if schritt.get("step_recipe"):
            warnungen.append(
                "Das Rezept bindet ein anderes Rezept ein. Dessen Zutaten und Schritte fehlen hier."
            )
    if not zutaten or not schritte:
        raise TM7Fehler("Das Rezept hat in Tandoor keine Zutaten oder keine Zubereitung.")
    return Original(
        tandoor_id=daten["id"],
        name=daten["name"],
        portionen=max(1, round(float(daten.get("servings") or 1))),
        zutaten=zutaten,
        schritte=schritte,
        warnungen=warnungen,
    )
