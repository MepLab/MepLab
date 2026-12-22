"""Einkaufslisten in Home Assistant, darunter Bring über dessen Integration."""

import json
import os
from typing import Any

import aiohttp

from .fehler import TM7Fehler

KANN_ANLEGEN = 1
KANN_BESCHREIBUNG = 64
BRING = "{{ integration_entities('bring') | select('match', 'todo[.]') | list | to_json }}"


class Hauslisten:
    def __init__(self, session: aiohttp.ClientSession) -> None:
        self._session = session
        self._url = os.environ.get("HA_URL", "http://supervisor/core/api")
        self._kopf = {"Authorization": f"Bearer {os.environ.get('SUPERVISOR_TOKEN', '')}"}

    async def _anfrage(self, art: str, pfad: str, daten: Any = None) -> str:
        try:
            async with self._session.request(
                art, f"{self._url}/{pfad}", headers=self._kopf, json=daten
            ) as r:
                text = await r.text()
                if r.status >= 400:
                    raise TM7Fehler(f"Home Assistant meldet Fehler {r.status}: {text[:200]}")
                return text
        except (aiohttp.ClientError, TimeoutError) as e:
            raise TM7Fehler(f"Home Assistant ist nicht erreichbar: {e}") from e

    async def listen(self) -> list[dict[str, Any]]:
        """Alle Listen, in die sich etwas eintragen lässt, Bring zuerst."""
        bring = set(json.loads(await self._anfrage("POST", "template", {"template": BRING})))
        ergebnis = []
        for zustand in json.loads(await self._anfrage("GET", "states")):
            kennung, merkmale = zustand["entity_id"], zustand["attributes"]
            koennen = merkmale.get("supported_features") or 0
            if not kennung.startswith("todo.") or not koennen & KANN_ANLEGEN:
                continue
            if zustand["state"] == "unavailable":
                continue
            ergebnis.append(
                {
                    "id": kennung,
                    "name": merkmale.get("friendly_name") or kennung,
                    "bring": kennung in bring,
                    "beschreibung": bool(koennen & KANN_BESCHREIBUNG),
                }
            )
        return sorted(ergebnis, key=lambda x: (not x["bring"], x["name"].casefold()))

    async def eintragen(self, liste: dict[str, Any], name: str, menge: str) -> None:
        daten = {"entity_id": liste["id"], "item": name}
        if menge and liste["beschreibung"]:
            daten["description"] = menge
        elif menge:
            daten["item"] = f"{name} ({menge})"
        await self._anfrage("POST", "services/todo/add_item", daten)

    async def offene(self, kennung: str) -> list[dict[str, Any]]:
        """Einträge, die noch nicht abgehakt sind."""
        antwort = await self._anfrage(
            "POST",
            "services/todo/get_items?return_response",
            {"entity_id": kennung, "status": ["needs_action"]},
        )
        return json.loads(antwort)["service_response"][kennung]["items"]

    async def aendern(self, kennung: str, uid: str, menge: str) -> None:
        daten = {"entity_id": kennung, "item": uid, "description": menge}
        await self._anfrage("POST", "services/todo/update_item", daten)

    async def entfernen(self, kennung: str, uid: str) -> None:
        daten = {"entity_id": kennung, "item": uid}
        await self._anfrage("POST", "services/todo/remove_item", daten)

    async def zeige(self, kennung: str, zustand: str, merkmale: dict[str, Any]) -> None:
        """Legt einen Sensor an oder erneuert ihn. Nach einem Neustart ist er weg."""
        await self._anfrage("POST", f"states/{kennung}", {"state": zustand, "attributes": merkmale})

    async def melde(self, titel: str, text: str, kennung: str) -> None:
        """Zeigt eine Benachrichtigung in der Glocke von Home Assistant."""
        daten = {"title": titel, "message": text, "notification_id": f"tm7_{kennung}"}
        await self._anfrage("POST", "services/persistent_notification/create", daten)
