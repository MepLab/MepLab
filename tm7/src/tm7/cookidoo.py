"""Geprüfte Rezepte als eigene Rezepte in Cookidoo anlegen."""

import asyncio
import html
import json
import logging
import re
import time
from collections.abc import AsyncGenerator
from contextlib import suppress
from io import BytesIO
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
from PIL import Image, ImageOps
from yarl import URL

from .anzeige import einstellung_text, schritt_text
from .fehler import TM7Fehler
from .modell import Einstellung, Original, Rezeptdatei, Schritt

_LOG = logging.getLogger(__name__)

# Seit dem 16.12.2026 nimmt Cookidoo je Anfrage nur noch einen Abschnitt eines Rezepts an.
# Mehrere zusammen ergeben Fehler 400 "clientError" ohne Begründung.
ABSCHNITTE = (
    ("name",),
    ("tools",),
    ("yield",),
    ("prepTime", "cookTime", "totalTime"),
    ("ingredients",),
    ("instructions",),
    ("hints",),
)
# Ein neues Rezept lässt sich erst nach gut zwei Sekunden füllen, bis dahin kommt derselbe Fehler.
WARTEZEITEN = (2.5, 1, 1, 2, 2, 3)
# Cookidoo erlaubt etwa zehn Anfragen je Minute.
PAUSE_BEI_ANDRANG = 20
VERSUCHE_BEI_ANDRANG = 4
# Fotos liegen bei Cloudinary. Cookidoo unterschreibt das Hochladen, der Schlüssel ist öffentlich
# und steht so auch in der Cookidoo-Webseite.
BILD_ZIEL = "https://api-eu.cloudinary.com/v1_1/vorwerk-users-gc/image/upload"
BILD_SCHLUESSEL = "993585863591145"
BILD_VORGABE = "prod-customer-recipe-signed"
BILD_KANTE = 1600
VORSCHAU_FORMAT = "t_web_rdp_recipe_584x480_1_5x"
MERKLISTE_FORMAT = "application/vnd.vorwerk.organize.bookmark.mobile+json"
ORIGINAL = re.compile(r"r\d+")
ORIGINAL_LINK = re.compile(r"https?://(?:www\.)?cookidoo\.[a-z.]+/recipes/recipe/[\w-]+/(r\d+)\b")
# Cookidoo setzt Gerätesymbole als eigene Schriftzeichen in den Text.
SYMBOLE = {"\ue001": "Teig kneten", "\ue002": "Sanftrührstufe", "\ue003": "Linkslauf"}
EIGENE_ZEICHEN = re.compile(r"[\ue000-\uf8ff]")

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
        serving_size=max(1, round(o.portionen)),
        total_time=v.gesamtzeit_min * 60,
        active_time=v.arbeitszeit_min * 60,
        tools=[ThermomixMachineType.TM7],
        hints=v.hinweise,
    )


class CookidooZugang(Cookidoo):
    """Überträgt Rezepte abschnittsweise und meldet, was Cookidoo daran stört."""

    neu = False
    rezept_id: str | None = None
    gefuellt = False

    async def _patch_custom_recipe(self, recipe_id: str, payload: Any, operation: str) -> None:
        self.rezept_id = recipe_id
        # Foto und Status fasst die App hier nie an, deshalb fehlen sie in ABSCHNITTE.
        abschnitte = [{feld: payload[feld] for feld in felder} for felder in ABSCHNITTE]
        if self.neu:  # Der Name steht schon drin, und Hinweise hat es noch keine.
            abschnitte = [a for a in abschnitte[1:] if a.get("hints") != ""]
        wartezeiten = WARTEZEITEN if self.neu else (0,)
        for abschnitt in abschnitte:
            await self._sende(recipe_id, abschnitt, wartezeiten)
            wartezeiten = (0,)
        self.gefuellt = True

    async def _sende(self, recipe_id: str, abschnitt: dict[str, Any], wartezeiten: tuple) -> None:
        await self._ensure_endpoints()
        url = self.api_endpoint / self._path("customer-recipes:recipe-details").format(
            **self.localization.__dict__, id=recipe_id
        )
        fehler = ""
        for pause in wartezeiten:
            await asyncio.sleep(pause)
            status, text = await self._anfrage("PATCH", url, abschnitt)
            if status < 400:
                return
            fehler = f"{'/'.join(abschnitt)} abgelehnt (Fehler {status}): {text[:300]}"
            _LOG.warning("Cookidoo: %s", fehler)
        raise CookidooRequestException(fehler)

    async def _anfrage(self, art: str, url: URL, daten: dict[str, Any]) -> tuple[int, str]:
        """Eigene Anfrage, weil die Bibliothek Status und Begründung verschluckt."""
        for versuch in range(VERSUCHE_BEI_ANDRANG):
            await self._ensure_token()
            kopf = {**self._api_headers, "CONTENT-TYPE": "application/json"}
            async with self._session.request(art, url, headers=kopf, json=daten) as r:
                text = " ".join((await r.text()).split())
                status, warten = r.status, r.headers.get("Retry-After", "")
            if status != 429 or versuch == VERSUCHE_BEI_ANDRANG - 1:
                break
            await asyncio.sleep(min(int(warten), 60) if warten.isdigit() else PAUSE_BEI_ANDRANG)
        return status, text

    async def merkliste(self) -> list[str]:
        """Kennungen gemerkter Original-Rezepte. Die Bibliothek kennt die Merkliste nicht."""
        url = self.api_endpoint / f"organize/{self.localization.language}/api/bookmark"
        kennungen: list[str] = []
        for seite in range(50):
            daten: Any = await self._request_json(
                "get",
                url,
                "loading bookmarks",
                params={"page": str(seite)},
                headers={"ACCEPT": MERKLISTE_FORMAT},
            )
            kennungen += [str((b.get("recipe") or {}).get("id")) for b in daten["bookmarks"]]
            if seite + 1 >= (daten.get("page") or {}).get("totalPages", 1):
                break
        return kennungen

    async def eigene_listen(self) -> list[tuple[str, str, list[str]]]:
        """Kennung, Name und Rezepte der selbst angelegten Listen."""
        _, seiten = await self.count_custom_collections()
        return [
            (liste.id, liste.name, [r.id for k in liste.chapters for r in k.recipes])
            for seite in range(seiten)
            for liste in await self.get_custom_collections(seite)
        ]

    async def original(self, kennung: str) -> dict[str, Any]:
        """Ein Original-Rezept in der Form, die Tandoor liefert."""
        return (await self.original_mit_schritten(kennung))[0]

    async def original_mit_schritten(self, kennung: str) -> tuple[dict[str, Any], list[str]]:
        await self._ensure_endpoints()
        url = self.api_endpoint / self._path("recipe:details").format(
            **self.localization.__dict__, id=kennung
        )
        daten: Any = await self._request_json("get", url, "loading recipe details")
        link = str(self.api_endpoint / f"recipes/recipe/{self.localization.language}/{kennung}")
        return wie_tandoor(daten, link), zubereitung(daten)

    async def setze_bild(self, recipe_id: str, jpeg: bytes) -> None:
        zeit = int(time.time())
        url = self.api_endpoint / f"created-recipes/{self.localization.language}/image/signature"
        status, text = await self._anfrage("POST", url, {"timestamp": zeit, "source": "uw"})
        if status >= 400:
            raise CookidooRequestException(f"Bild nicht erlaubt (Fehler {status}): {text[:300]}")
        try:
            unterschrift = json.loads(text)["signature"]
            formular = aiohttp.FormData()
            for name, wert in {
                "api_key": BILD_SCHLUESSEL,
                "timestamp": str(zeit),
                "source": "uw",
                "upload_preset": BILD_VORGABE,
                "signature": unterschrift,
            }.items():
                formular.add_field(name, wert)
            formular.add_field("file", jpeg, filename="bild.jpg", content_type="image/jpeg")
            async with self._session.post(BILD_ZIEL, data=formular) as r:
                if r.status >= 400:
                    grund = (await r.text())[:300]
                    raise CookidooRequestException(f"Bild abgelehnt (Fehler {r.status}): {grund}")
                bild = await r.json(content_type=None)
            pfad = f"{bild['public_id']}.{bild['format']}"
        except (KeyError, TypeError, ValueError) as e:
            raise CookidooRequestException("Unerwartete Antwort beim Hochladen des Bilds.") from e
        # Die Webseite meldet bei privaten Rezepten ebenfalls keine eigenen Bildrechte.
        await self._sende(recipe_id, {"image": pfad, "isImageOwnedByUser": False}, (0,))


def bildadresse(daten: dict[str, Any]) -> str | None:
    for bild in daten.get("descriptiveAssets") or []:
        adresse = str(bild.get("square") or bild.get("landscape") or "")
        if adresse.startswith("https://"):
            return adresse.replace("{transformation}", VORSCHAU_FORMAT)
    return None


def klartext(markup: str) -> str:
    text = re.sub(r"<br\s*/?>|</(?:p|li|div)>", " ", markup, flags=re.IGNORECASE)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    for zeichen, wort in SYMBOLE.items():
        text = text.replace(zeichen, wort)
    if fremd := set(EIGENE_ZEICHEN.findall(text)):
        _LOG.info("Unbekannte Cookidoo-Symbole: %s", sorted(f"{ord(z):x}" for z in fremd))
        text = EIGENE_ZEICHEN.sub("", text)
    return " ".join(text.split())


def zubereitung(daten: dict[str, Any]) -> list[str]:
    schritte = []
    for gruppe in daten.get("recipeStepGroups") or []:
        texte = [klartext(s.get("formattedText") or "") for s in gruppe.get("recipeSteps") or []]
        texte = [t for t in texte if t]
        if texte and (titel := klartext(gruppe.get("title") or "")):
            texte[0] = f"{titel}: {texte[0]}"
        schritte += texte
    return schritte


def wie_tandoor(daten: dict[str, Any], link: str) -> dict[str, Any]:
    def menge(angabe: dict[str, Any] | None) -> tuple[float, str]:
        angabe = angabe or {}
        if angabe.get("value"):
            return float(angabe["value"]), ""
        von, bis = angabe.get("from"), angabe.get("to")
        # Bei „2 bis 3“ zählt für den Einkauf die größere Menge.
        return float(bis or von or 0), f"{von:g} bis {bis:g}" if von and bis else ""

    zutaten = []
    for gruppe in daten["recipeIngredientGroups"]:
        for z in gruppe["recipeIngredients"]:
            wert, spanne = menge(z.get("quantity"))
            zutaten.append(
                {
                    "food": {"name": z["ingredientNotation"]},
                    "unit": {"name": z["unitNotation"]} if z.get("unitNotation") else None,
                    "amount": wert,
                    "no_amount": not wert,
                    "note": ", ".join(t for t in (spanne, z.get("preparation")) if t),
                }
            )
    zeiten = {t["type"]: (t.get("quantity") or {}).get("value") or 0 for t in daten["times"]}
    arbeit, gesamt = zeiten.get("activeTime", 0) // 60, zeiten.get("totalTime", 0) // 60
    ausbeute = daten.get("servingSize") or {}
    return {
        "id": daten["id"],
        "name": daten["title"],
        "link": link,
        "image": bildadresse(daten),
        "servings": menge(ausbeute.get("quantity"))[0] or 1,
        "servings_text": ausbeute.get("unitNotation") or "",
        "working_time": int(arbeit),
        "waiting_time": int(max(0, gesamt - arbeit)),
        "keywords": [{"name": k["title"]} for k in daten.get("categories") or []],
        "steps": [{"instruction": "Geführtes Rezept in Cookidoo", "ingredients": zutaten}],
    }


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


async def lies_listen(
    email: str, passwort: str, land: str, sprache: str
) -> list[tuple[str, str, list[str]]]:
    async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True)) as session:
        try:
            cookidoo = await _angemeldet(session, email, passwort, land, sprache)
            return await cookidoo.eigene_listen()
        except (CookidooException, aiohttp.ClientError, TimeoutError) as e:
            raise _fehler(e) from e


async def lies_originale(
    liste: str,
    bekannt: dict[str, dict[str, Any]],
    hoechstens: int,
    email: str,
    passwort: str,
    land: str,
    sprache: str,
) -> tuple[list[str], dict[str, dict[str, Any]]]:
    """Kennungen einer Liste und dazu die Rezepte, die in bekannt noch fehlen.

    Bremst Cookidoo, kommen weniger zurück. Der nächste Aufruf holt den Rest.
    """
    async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True)) as session:
        try:
            cookidoo = await _angemeldet(session, email, passwort, land, sprache)
            if liste == "merkliste":
                kennungen = await cookidoo.merkliste()
            else:
                kennungen = next(
                    (k for i, _, k in await cookidoo.eigene_listen() if i == liste), []
                )
            # Eigene Kreationen haben andere Kennungen. Sie stehen schon in Tandoor.
            kennungen = [k for k in dict.fromkeys(kennungen) if ORIGINAL.fullmatch(k)][:hoechstens]
            neu: dict[str, dict[str, Any]] = {}
            pannen = 0
            for kennung in kennungen:
                if kennung in bekannt:
                    continue
                try:
                    neu[kennung] = await cookidoo.original(kennung)
                except (CookidooException, AttributeError, KeyError, TypeError, ValueError) as e:
                    _LOG.warning("Cookidoo-Rezept %s nicht lesbar: %s", kennung, e)
                    pannen += 1
                    if pannen == 3:
                        break
            return kennungen, neu
        except (CookidooException, aiohttp.ClientError, TimeoutError) as e:
            raise _fehler(e) from e
        except (AttributeError, KeyError, TypeError) as e:
            raise TM7Fehler("Cookidoo liefert die Liste in einem unbekannten Format.") from e


async def lies_zubereitungen(
    kennungen: list[str], email: str, passwort: str, land: str, sprache: str
) -> AsyncGenerator[tuple[str, tuple[dict[str, Any], list[str]] | TM7Fehler]]:
    """Rezept und Schritte nacheinander. Ein Fehler betrifft nur das eine Rezept."""
    async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True)) as session:
        try:
            cookidoo = await _angemeldet(session, email, passwort, land, sprache)
        except (CookidooException, aiohttp.ClientError, TimeoutError) as e:
            raise _fehler(e) from e
        for kennung in kennungen:
            fund: tuple[dict[str, Any], list[str]] | TM7Fehler
            try:
                fund = await cookidoo.original_mit_schritten(kennung)
                if not fund[1]:
                    fund = TM7Fehler("Cookidoo liefert zu diesem Rezept keine Schritte.")
            except (CookidooException, aiohttp.ClientError, TimeoutError) as e:
                fund = _fehler(e)
            except (AttributeError, KeyError, TypeError, ValueError):
                fund = TM7Fehler("Cookidoo liefert dieses Rezept in einem unbekannten Format.")
            yield kennung, fund


async def lies_nach(
    kennungen: list[str], email: str, passwort: str, land: str, sprache: str
) -> dict[str, dict[str, Any]]:
    """Liest schon bekannte Rezepte noch einmal, langsam, damit Cookidoo nicht bremst."""
    neu: dict[str, dict[str, Any]] = {}
    async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True)) as session:
        try:
            cookidoo = await _angemeldet(session, email, passwort, land, sprache)
            for kennung in kennungen:
                neu[kennung] = await cookidoo.original(kennung)
                await asyncio.sleep(1)
        except (
            CookidooException,
            aiohttp.ClientError,
            TimeoutError,
            AttributeError,
            KeyError,
            TypeError,
            ValueError,
        ) as e:
            _LOG.warning(
                "Cookidoo: %s von %s Rezepten nachgelesen: %s", len(neu), len(kennungen), e
            )
    return neu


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
            try:
                await cookidoo.update_custom_recipe(datei.cookidoo_id, aenderung)
            except (CookidooException, aiohttp.ClientError, TimeoutError):
                if not cookidoo.gefuellt:  # sonst schlug nur das abschließende Nachlesen fehl
                    raise
        except (CookidooException, aiohttp.ClientError, TimeoutError, ValueError) as e:
            raise _fehler(e) from e
    return datei.cookidoo_id


def als_jpeg(bild: bytes, kante: int = BILD_KANTE) -> bytes:
    """Cookidoo nimmt kein WebP oder GIF an, deshalb geht jedes Bild als JPEG hinaus."""
    try:
        with Image.open(BytesIO(bild)) as quelle:
            fertig = ImageOps.exif_transpose(quelle).convert("RGBA")
    except (OSError, ValueError, Image.DecompressionBombError) as e:
        raise TM7Fehler("Das Bild aus Tandoor ist nicht lesbar.") from e
    fertig.thumbnail((kante, kante))
    grund = Image.new("RGB", fertig.size, "white")
    grund.paste(fertig, mask=fertig.getchannel("A"))
    ausgabe = BytesIO()
    grund.save(ausgabe, "JPEG", quality=88)
    return ausgabe.getvalue()


async def uebertrage_bild(
    kennung: str, bild: bytes, schonen: bool, email: str, passwort: str, land: str, sprache: str
) -> bool:
    """Setzt das Rezeptbild. Mit schonen bleibt ein in Cookidoo gesetztes Foto stehen."""
    jpeg = await asyncio.to_thread(als_jpeg, bild)
    async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True)) as session:
        try:
            cookidoo = await _angemeldet(session, email, passwort, land, sprache)
            if schonen:
                vorhanden = (await cookidoo.get_custom_recipe(kennung)).image
                if cookidoo._custom_recipe_image_for_payload(vorhanden):
                    return False
            await cookidoo.setze_bild(kennung, jpeg)
        except (CookidooException, aiohttp.ClientError, TimeoutError) as e:
            raise _fehler(e) from e
    return True
