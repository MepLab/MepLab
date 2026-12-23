"""Rezepte aus Tandoor lesen."""

import asyncio
import random
from typing import Any

import aiohttp
from yarl import URL

from .eingang import Normalrezept
from .fehler import TM7Fehler
from .modell import Original

TM7_SCHRITT = "TM7-Fassung"


class Tandoor:
    def __init__(self, session: aiohttp.ClientSession, url: str, token: str) -> None:
        self._session = session
        self._url = url.rstrip("/").removesuffix("/api")
        self._headers = {"Authorization": f"Bearer {token}"}

    async def _anfrage(self, art: str, pfad: str, **mehr: Any) -> Any:
        try:
            async with self._session.request(
                art, f"{self._url}/api/{pfad}", headers=self._headers, **mehr
            ) as antwort:
                if antwort.status == 403 and art != "GET":
                    raise TM7Fehler(
                        "Der Tandoor-Token darf nur lesen. Bitte in Tandoor einen Token mit Lese- "
                        "und Schreibrechten erstellen und in den Einstellungen der App eintragen."
                    )
                if antwort.status in (401, 403):
                    raise TM7Fehler("Tandoor lehnt den Zugriff ab. Bitte TANDOOR_TOKEN prüfen.")
                if antwort.status == 404:
                    raise TM7Fehler("Tandoor kennt dieses Rezept nicht.")
                if antwort.status >= 400:
                    grund = (await antwort.text())[:200] if antwort.status == 400 else ""
                    raise TM7Fehler(f"Tandoor meldet Fehler {antwort.status}. {grund}".strip())
                return await antwort.json()
        except (aiohttp.ClientError, TimeoutError, ValueError) as e:
            raise TM7Fehler(f"Tandoor ist nicht erreichbar oder antwortet nicht lesbar: {e}") from e

    async def _get(self, pfad: str, **params: str) -> Any:
        return await self._anfrage("GET", pfad, params=params)

    async def darf_schreiben(self) -> bool:
        """Fragt mit leeren Daten. Tandoor lehnt sie immer ab, legt also nichts an."""
        try:
            async with self._session.post(
                f"{self._url}/api/recipe/", headers=self._headers, json={}
            ) as antwort:
                if antwort.status == 400:
                    return True
                if antwort.status in (401, 403):
                    return False
                raise TM7Fehler(f"Tandoor meldet Fehler {antwort.status}.")
        except (aiohttp.ClientError, TimeoutError) as e:
            raise TM7Fehler(f"Tandoor ist nicht erreichbar: {e}") from e

    async def lege_an(self, rezept: Normalrezept, link: str | None) -> int:
        zutaten = [
            {
                "food": {"name": z.name},
                "unit": {"name": z.einheit} if z.einheit and z.menge else None,
                "amount": round(z.menge or 0, 4),
                "no_amount": not z.menge,
                "note": z.notiz,
                "order": i,
            }
            for i, z in enumerate(rezept.zutaten)
        ]
        schritte = [
            {"name": "", "instruction": text, "order": i, "ingredients": [] if i else zutaten}
            for i, text in enumerate(rezept.schritte)
        ]
        daten = {
            "name": rezept.name,
            "description": rezept.beschreibung[:512],
            "servings": rezept.portionen or 1,
            "working_time": rezept.arbeitszeit_min or 0,
            "waiting_time": rezept.wartezeit_min or 0,
            "internal": True,
            "steps": schritte,
        }
        if link and len(link) <= 1024:
            daten["source_url"] = link
        return (await self._anfrage("POST", "recipe/", json=daten))["id"]

    async def setze_bild(self, rezept_id: int, jpeg: bytes) -> None:
        formular = aiohttp.FormData()
        formular.add_field("image", jpeg, filename="bild.jpg", content_type="image/jpeg")
        await self._anfrage("PUT", f"recipe/{rezept_id}/image/", data=formular)

    async def setze_tm7_schritt(self, rezept_id: int, text: str) -> None:
        """Hängt die TM7-Fassung als eigenen Schritt an oder erneuert nur diesen.

        Die übrigen Schritte gehen nur mit ihrer Nummer zurück. So kann Tandoor an ihnen
        nichts ändern.
        """
        vorher = (await self.daten(rezept_id))["steps"]
        for schritt in vorher:
            if schritt.get("name") == TM7_SCHRITT:
                await self._anfrage("PATCH", f"step/{schritt['id']}/", json={"instruction": text})
                return
        neu = {
            "name": TM7_SCHRITT,
            "instruction": text,
            "order": max((s.get("order") or 0 for s in vorher), default=0) + 1,
            "ingredients": [],
            "show_ingredients_table": False,
        }
        schritte = [{"id": s["id"]} for s in vorher] + [neu]
        await self._anfrage("PATCH", f"recipe/{rezept_id}/", json={"steps": schritte})

    async def suche(self, text: str = "") -> list[tuple[int, str]]:
        daten = await self._get("recipe/", query=text, page_size="50")
        return [(r["id"], r["name"]) for r in daten["results"]]

    async def daten(self, rezept_id: int) -> dict[str, Any]:
        return await self._get(f"recipe/{rezept_id}/")

    async def schlagwoerter(self) -> list[dict[str, Any]]:
        daten = await self._get("keyword/", page_size="200")
        return [{"id": k["id"], "name": k.get("label") or k["name"]} for k in daten["results"]]

    async def ergaenze_schlagwoerter(self, rezept_id: int, neu: list[str]) -> None:
        """Hängt Schlagwörter an. Tandoor legt fehlende an, vorhandene bleiben am Rezept."""
        vorher = await self.daten(rezept_id)
        alte = [{"id": k["id"], "name": k["name"]} for k in vorher.get("keywords") or []]
        hat = {k["name"].casefold() for k in alte}
        neu = [n for n in neu if n.casefold() not in hat]
        if not neu:
            return
        # Tandoor unterscheidet groß und klein. Gibt es „beilage“ schon, kommt kein „Beilage“ dazu.
        bekannt: dict[str, dict[str, Any]] = {}
        for seite in range(1, 51):
            daten = await self._get("keyword/", page_size="200", page=str(seite))
            for k in daten["results"]:
                bekannt.setdefault(k["name"].casefold(), {"id": k["id"], "name": k["name"]})
            if not daten.get("next"):
                break
        dazu = [bekannt.get(n.casefold(), {"name": n}) for n in neu]
        await self._anfrage("PATCH", f"recipe/{rezept_id}/", json={"keywords": alte + dazu})
        nachher = await self.daten(rezept_id)
        jetzt = {k["name"].casefold() for k in nachher.get("keywords") or []}
        erwartet = hat | {k["name"].casefold() for k in dazu}
        if not erwartet <= jetzt or len(nachher["steps"]) != len(vorher["steps"]):
            raise TM7Fehler("Tandoor hat die Schlagwörter nicht wie erwartet gespeichert.")

    async def alle_daten(
        self, schlagwort: int | None, hoechstens: int
    ) -> tuple[list[dict[str, Any]], int]:
        """Vollständige Rezepte und wie viele es insgesamt gibt.

        Sind es mehr als hoechstens, kommen die dran, die am längsten nicht gekocht wurden.
        """
        filter_ = {} if schlagwort is None else {"keywords_or": str(schlagwort)}
        kurz: dict[int, str] = {}
        for seite in range(1, 51):
            daten = await self._get("recipe/", page_size="100", page=str(seite), **filter_)
            kurz |= {r["id"]: r.get("last_cooked") or "" for r in daten["results"]}
            if not daten.get("next"):
                break
        nummern = list(kurz)
        random.shuffle(nummern)
        nummern = sorted(nummern, key=lambda i: kurz[i])[:hoechstens]
        gleichzeitig = asyncio.Semaphore(8)

        async def hole(nummer: int) -> dict[str, Any]:
            async with gleichzeitig:
                return await self.daten(nummer)

        return await asyncio.gather(*map(hole, nummern)), len(kurz)

    async def gibt_es(self, rezept_id: int) -> bool:
        try:
            async with self._session.get(
                f"{self._url}/api/recipe/{rezept_id}/", headers=self._headers
            ) as antwort:
                if antwort.status in (200, 404):
                    return antwort.status == 200
                raise TM7Fehler(f"Tandoor meldet Fehler {antwort.status}.")
        except (aiohttp.ClientError, TimeoutError) as e:
            raise TM7Fehler(f"Tandoor ist nicht erreichbar: {e}") from e

    async def alle_namen(self) -> dict[int, str]:
        namen: dict[int, str] = {}
        for seite in range(1, 101):
            daten = await self._get("recipe/", page_size="100", page=str(seite))
            namen |= {r["id"]: r["name"] for r in daten["results"]}
            if not daten.get("next"):
                break
        return namen

    async def rezept(self, rezept_id: int) -> Original:
        return lese_rezept(await self.daten(rezept_id))

    async def bild(self, rezept_id: int) -> bytes | None:
        """Lädt das Rezeptbild. None, wenn das Rezept keins hat."""
        adresse = (await self.daten(rezept_id)).get("image")
        if not adresse:
            return None
        eigene = URL(self._url)
        bild = eigene.join(URL(adresse))
        # Hinter einem Proxy nennt Tandoor manchmal eine Adresse, die von hier nicht erreichbar ist.
        ziele = dict.fromkeys([bild, eigene.join(URL(bild.raw_path, encoded=True))])
        for ziel in ziele:
            kopf = self._headers if ziel.origin() == eigene.origin() else {}
            try:
                async with self._session.get(
                    ziel, headers=kopf, timeout=aiohttp.ClientTimeout(total=20)
                ) as antwort:
                    if antwort.status == 200 and antwort.content_type.startswith("image/"):
                        return await antwort.read()
            except (aiohttp.ClientError, TimeoutError):
                continue
        raise TM7Fehler("Das Bild lässt sich nicht aus Tandoor laden.")


def menge_text(menge: float) -> str:
    return f"{menge:.2f}".rstrip("0").rstrip(".").replace(".", ",")


def zutat_text(zutat: dict[str, Any], faktor: float = 1) -> str:
    teile = []
    if not zutat.get("no_amount") and zutat.get("amount"):
        teile.append(menge_text(float(zutat["amount"]) * faktor))
        if zutat.get("unit"):
            teile.append(zutat["unit"]["name"])
    teile.append(zutat["food"]["name"])
    text = " ".join(teile)
    notiz = (zutat.get("note") or "").strip()
    return f"{text}, {notiz}" if notiz else text


def lese_rezept(daten: dict[str, Any], portionen: float | None = None) -> Original:
    """portionen rechnet die Mengen um. Ohne Angabe gilt, was in Tandoor steht."""
    laut_rezept = float(daten.get("servings") or 1)
    portionen = portionen or laut_rezept
    zutaten: list[str] = []
    schritte: list[str] = []
    warnungen: list[str] = []
    for schritt in sorted(daten["steps"], key=lambda s: s.get("order") or 0):
        if schritt.get("name") == TM7_SCHRITT:  # stammt von dieser App
            continue
        for zutat in sorted(schritt["ingredients"], key=lambda z: z.get("order") or 0):
            if zutat.get("is_header") or not zutat.get("food"):
                continue
            zutaten.append(zutat_text(zutat, portionen / laut_rezept))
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
        portionen=portionen,
        zutaten=zutaten,
        schritte=schritte,
        warnungen=warnungen,
    )
