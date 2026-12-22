"""Geprüfte Rezepte als eigene Rezepte in Cookidoo anlegen."""

import asyncio
import logging
from contextlib import suppress
from http import HTTPStatus
from typing import Any

import aiohttp
from cookidoo_api import (
    Cookidoo,
    CookidooAnnotation,
    CookidooConfig,
    CookidooCreateCustomRecipe,
    CookidooCustomAnnotation,
    CookidooException,
    CookidooIngredientAnnotation,
    CookidooInstruction,
    CookidooModeAnnotation,
    CookidooRequestException,
    CookidooTemperatureSetting,
    CookidooTTSAnnotation,
    CookidooUpdateCustomRecipe,
    ThermomixBrowningPower,
    ThermomixDirection,
    ThermomixMachineType,
    ThermomixMode,
    ThermomixSteamingAccessory,
    get_localization_options,
)

from .anzeige import einstellung_text, schritt_text
from .fehler import TM7Fehler
from .modell import Einstellung, Original, Rezeptdatei, Schritt

_LOG = logging.getLogger(__name__)

# Cookidoo braucht nach dem Anlegen einen Moment, bis sich das leere Rezept füllen lässt.
WARTEZEITEN = (3, 5, 10)
VORUEBERGEHEND = {HTTPStatus.NOT_FOUND, HTTPStatus.CONFLICT, HTTPStatus.TOO_MANY_REQUESTS}

MODI = {
    "kneten": ThermomixMode.DOUGH,
    "anbraten": ThermomixMode.BROWNING,
    "dampfgaren": ThermomixMode.STEAMING,
    "puerieren": ThermomixMode.BLEND,
    "erwaermen": ThermomixMode.WARM_UP,
    "reis": ThermomixMode.RICE_COOKER,
}
LEISTUNG = {
    "sanft": ThermomixBrowningPower.GENTLE,
    "intensiv": ThermomixBrowningPower.INTENSE,
}
ZUBEHOER = {
    "varoma": ThermomixSteamingAccessory.VAROMA,
    "gareinsatz": ThermomixSteamingAccessory.SIMMERING_BASKET,
    "varoma_und_gareinsatz": ThermomixSteamingAccessory.VAROMA_AND_SIMMERING_BASKET,
}


def geraete_markierung(e: Einstellung) -> CookidooAnnotation:
    label = einstellung_text(e)
    if e.modus == "turbo":
        # Die Bibliothek kennt das Feld für die Impulse nicht.
        return CookidooCustomAnnotation(
            type="MODE",
            slot=label,
            name="turbo",
            data={"time": e.sekunden, "pulseCount": e.impulse},
        )
    zeit = int(e.sekunden) if e.sekunden is not None else None
    temperatur = CookidooTemperatureSetting(str(e.temperatur)) if e.temperatur is not None else None
    stufe = "soft" if e.stufe == "sanft" else e.stufe
    if e.modus == "manuell":
        return CookidooTTSAnnotation(
            slot=label,
            time=zeit,
            temperature=temperatur,
            speed=stufe,
            direction=ThermomixDirection.CCW if e.linkslauf else None,
        )
    richtung = None
    if e.modus == "dampfgaren":
        richtung = ThermomixDirection.CCW if e.linkslauf else ThermomixDirection.CW
    return CookidooModeAnnotation(
        slot=label,
        mode=MODI[e.modus],
        time=zeit,
        temperature=temperatur,
        speed=stufe,
        direction=richtung,
        power=LEISTUNG[e.leistung] if e.leistung else None,
        accessory=ZUBEHOER[e.zubehoer] if e.zubehoer else None,
    )


def anweisung(schritt: Schritt, original: Original) -> CookidooInstruction:
    markierungen: list[CookidooAnnotation] = [
        CookidooIngredientAnnotation(slot=z.wort, description=original.zutaten[z.nr - 1])
        for z in schritt.zutaten
    ]
    if schritt.einstellung is not None:
        markierungen.append(geraete_markierung(schritt.einstellung))
    return CookidooInstruction(text=schritt_text(schritt), annotations=markierungen)


def cookidoo_rezept(datei: Rezeptdatei) -> CookidooCreateCustomRecipe:
    o, v = datei.original, datei.vorschlag
    return CookidooCreateCustomRecipe(
        name=o.name,
        ingredients=o.zutaten,
        instructions=[anweisung(s, o) for s in v.schritte],
        serving_size=o.portionen,
        total_time=v.gesamtzeit_min * 60,
        active_time=v.arbeitszeit_min * 60,
        tools=[ThermomixMachineType.TM7],
        hints=v.hinweise,
    )


class CookidooZugang(Cookidoo):
    """Füllt neue Rezepte mit Geduld und meldet, was Cookidoo an einem Rezept stört."""

    neu = False
    rezept_id: str | None = None
    gefuellt = False

    async def _patch_custom_recipe(self, recipe_id: str, payload: Any, operation: str) -> None:
        self.rezept_id = recipe_id
        await self._ensure_endpoints()
        url = self.api_endpoint / self._path("customer-recipes:recipe-details").format(
            **self.localization.__dict__, id=recipe_id
        )
        kopf = {**self._api_headers, "CONTENT-TYPE": "application/json"}
        wartezeiten = WARTEZEITEN if self.neu else (0, *WARTEZEITEN[:1])
        for versuch, pause in enumerate(wartezeiten, 1):
            await asyncio.sleep(pause)
            await self._ensure_token()
            # Eigene Anfrage, weil die Bibliothek Status und Begründung verschluckt.
            async with self._session.patch(url, headers=kopf, json=payload) as r:
                if r.status < 400:
                    self.gefuellt = True
                    return
                text = " ".join((await r.text()).split())[:300]
                status = r.status
            _LOG.warning("Cookidoo antwortet auf Versuch %s mit %s: %s", versuch, status, text)
            if status not in VORUEBERGEHEND and status < 500:
                break
        raise CookidooRequestException(f"Das Rezept wurde abgelehnt (Fehler {status}): {text}")


async def _angemeldet(
    session: aiohttp.ClientSession, email: str, passwort: str, land: str, sprache: str
) -> CookidooZugang:
    orte = await get_localization_options(country=land, language=sprache)
    if not orte:
        raise TM7Fehler(f"Cookidoo kennt die Kombination {land}/{sprache} nicht.")
    cookidoo = CookidooZugang(
        session, CookidooConfig(localization=orte[0], email=email, password=passwort)
    )
    await cookidoo.login()
    return cookidoo


def _fehler(e: Exception, aufgeraeumt: bool = False) -> TM7Fehler:
    notizen = ""
    if any("Orphaned" in n for n in getattr(e, "__notes__", [])) and not aufgeraeumt:
        notizen = "Bitte das leere Rezept in Cookidoo unter „Meine Kreationen“ löschen."
    return TM7Fehler(f"Cookidoo: {e or type(e).__name__} {notizen}".strip())


async def teste_anmeldung(email: str, passwort: str, land: str, sprache: str) -> None:
    """Meldet sich nur an, ändert nichts."""
    async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True)) as session:
        try:
            await _angemeldet(session, email, passwort, land, sprache)
        except (CookidooException, aiohttp.ClientError, TimeoutError) as e:
            raise _fehler(e) from e


async def lege_an(datei: Rezeptdatei, email: str, passwort: str, land: str, sprache: str) -> str:
    rezept = cookidoo_rezept(datei)
    async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True)) as session:
        try:
            cookidoo = await _angemeldet(session, email, passwort, land, sprache)
            cookidoo.neu = True
            try:
                return (await cookidoo.create_custom_recipe(rezept)).id
            except (CookidooException, aiohttp.ClientError, TimeoutError) as e:
                if cookidoo.rezept_id is None:
                    raise
                if cookidoo.gefuellt:  # nur das abschließende Nachlesen schlug fehl
                    return cookidoo.rezept_id
                with suppress(CookidooException, aiohttp.ClientError, TimeoutError):
                    await cookidoo.remove_custom_recipe(cookidoo.rezept_id)
                    raise _fehler(e, aufgeraeumt=True) from e
                raise
        except (CookidooException, aiohttp.ClientError, TimeoutError) as e:
            raise _fehler(e) from e


async def aktualisiere(
    datei: Rezeptdatei, email: str, passwort: str, land: str, sprache: str
) -> str:
    """Überschreibt das früher angelegte Rezept. Ein Foto darin bleibt erhalten."""
    if datei.cookidoo_id is None:
        raise TM7Fehler("Das Rezept liegt noch nicht in Cookidoo.")
    neu = cookidoo_rezept(datei)
    aenderung = CookidooUpdateCustomRecipe(
        name=neu.name,
        ingredients=neu.ingredients,
        instructions=neu.instructions,
        serving_size=neu.serving_size,
        total_time=neu.total_time,
        active_time=neu.active_time,
        tools=neu.tools,
        hints=neu.hints,
    )
    async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True)) as session:
        try:
            cookidoo = await _angemeldet(session, email, passwort, land, sprache)
            await cookidoo.update_custom_recipe(datei.cookidoo_id, aenderung)
        except (CookidooException, aiohttp.ClientError, TimeoutError, ValueError) as e:
            raise _fehler(e) from e
    return datei.cookidoo_id
