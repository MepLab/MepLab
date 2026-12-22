"""Geprüfte Rezepte als eigene Rezepte in Cookidoo anlegen."""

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


async def _angemeldet(
    session: aiohttp.ClientSession, email: str, passwort: str, land: str, sprache: str
) -> Cookidoo:
    orte = await get_localization_options(country=land, language=sprache)
    if not orte:
        raise TM7Fehler(f"Cookidoo kennt die Kombination {land}/{sprache} nicht.")
    cookidoo = Cookidoo(
        session, CookidooConfig(localization=orte[0], email=email, password=passwort)
    )
    await cookidoo.login()
    return cookidoo


def _fehler(e: Exception) -> TM7Fehler:
    notizen = " ".join(getattr(e, "__notes__", []))
    if "Orphaned" in notizen:
        notizen += " Bitte das leere Rezept in Cookidoo unter „Meine Kreationen“ löschen."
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
            return (await cookidoo.create_custom_recipe(rezept)).id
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
