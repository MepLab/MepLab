"""Oberfläche der Home-Assistant-App. Erreichbar nur über Ingress."""

import asyncio
import hashlib
import json
import logging
import os
import time
import uuid
from collections.abc import Awaitable, Callable
from contextlib import aclosing, suppress
from dataclasses import dataclass, field
from datetime import date, datetime
from importlib.resources import files
from pathlib import Path
from typing import Any

import aiohttp
from aiohttp import web
from pydantic import ValidationError

from . import config, klassisch, kptncook, merkzettel, tags, teilen
from .anzeige import einstellung_text, tandoor_text, zahl
from .cookidoo import (
    ORIGINAL,
    ORIGINAL_LINK,
    aktualisiere,
    als_jpeg,
    lege_an,
    lies_listen,
    lies_nach,
    lies_originale,
    lies_zubereitungen,
    teste_anmeldung,
    uebertrage_bild,
)
from .dienste import cookidoo_zugang, ki, lade, speichere, tandoor
from .eingang import Eintrag, Normalrezept, lies_rezept, pruefe_uebernahme
from .einkauf import namen, portionen_von, sammle
from .fehler import TM7Fehler
from .hausliste import Hauslisten
from .ki import wandle_um
from .modell import PLATZHALTER, Rezeptdatei
from .plan import (
    MAX_REZEPTE,
    Gericht,
    Vorgaben,
    Wahl,
    Wochenplan,
    berechne,
    kochbar,
    lagerhinweis,
    verteile,
    waehle,
)
from .quelle import finde_link, lade_bild, lies_link
from .regeln import pruefe
from .tandoor import lese_rezept

INGRESS = "172.30.32.2"
PFLICHT = {
    "TANDOOR_URL": "Tandoor-Adresse",
    "TANDOOR_TOKEN": "Tandoor-Token",
    "KI_URL": "KI-Adresse",
    "KI_MODELL": "KI-Modell",
    "COOKIDOO_EMAIL": "Cookidoo-E-Mail",
    "COOKIDOO_PASSWORT": "Cookidoo-Passwort",
}
MAX_ORIGINALE = 100
PLANSENSOR = "sensor.tm7_wochenplan"
SENSORTAKT = 300
VORSCHAUKANTE = 640
BILD_HALTBAR = 7 * 24 * 3600
OHNE_BILD_MERKEN = 3600
GRUNDVORRAT = "Wasser, Salz, Pfeffer"
_LOG = logging.getLogger("tm7")


@dataclass
class Uebertragung:
    """Cookidoo-Rezepte auf dem Weg nach Tandoor. Je Rezept schreibt die KI die Schritte um."""

    gesamt: int
    geholt: int = 0
    fertig: int = 0
    fehler: list[str] = field(default_factory=list)
    hinweise: list[str] = field(default_factory=list)
    aufgabe: asyncio.Task[None] | None = None


@dataclass
class Zustand:
    ordner: Path
    erlaubt: set[str]
    laufend: dict[int, asyncio.Task[None]] = field(default_factory=dict)
    fehler: dict[int, str] = field(default_factory=dict)
    liest: dict[str, asyncio.Task[None]] = field(default_factory=dict)
    speichert: set[str] = field(default_factory=set)
    plant: asyncio.Task[None] | None = None
    planfehler: str | None = None
    hochladen: asyncio.Lock = field(default_factory=asyncio.Lock)
    einkauf: asyncio.Lock = field(default_factory=asyncio.Lock)
    bildlader: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(4))
    ohne_bild: dict[int | str, float] = field(default_factory=dict)
    konto: kptncook.KptnCook | None = None
    favoriten: dict[str, dict[str, Any]] = field(default_factory=dict)
    uebernahme: asyncio.Lock = field(default_factory=asyncio.Lock)
    uebertragung: Uebertragung | None = None
    taggt: asyncio.Task[None] | None = None
    tagfehler: str | None = None
    tagvorschlaege: list[dict[str, Any]] | None = None

    def pfad(self, rezept_id: int) -> Path:
        return self.ordner / f"{rezept_id}.json"

    @property
    def eingang(self) -> Path:
        return self.ordner.parent / "eingang"

    @property
    def plan(self) -> Path:
        return self.ordner.parent / "wochenplan.json"

    @property
    def originale(self) -> Path:
        return self.ordner.parent / "cookidoo-rezepte.json"

    @property
    def bilder(self) -> Path:
        return self.ordner.parent / "bilder"

    @property
    def uebernommen(self) -> Path:
        """Aus KptnCook und Cookidoo Geholtes. Der Name stammt aus der Zeit nur mit KptnCook."""
        return self.ordner.parent / "kptncook.json"

    @property
    def schlagwoerter(self) -> Path:
        return self.ordner.parent / "schlagwoerter.txt"

    @property
    def merkzettel(self) -> Path:
        return self.ordner.parent / "gesendet.json"

    @property
    def vorrat(self) -> Path:
        return self.ordner.parent / "grundvorrat.txt"


ZUSTAND = web.AppKey("zustand", Zustand)
SITZUNG = web.AppKey("sitzung", aiohttp.ClientSession)
Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


@web.middleware
async def schutz(request: web.Request, handler: Handler) -> web.StreamResponse:
    if request.remote not in request.app[ZUSTAND].erlaubt:
        raise web.HTTPForbidden(text="Bitte über Home Assistant öffnen.")
    # Fremde Webseiten können diesen Header nicht mitschicken.
    if request.method != "GET" and request.headers.get("X-TM7") != "1":
        raise web.HTTPForbidden(text="Ungültige Anfrage.")
    try:
        antwort = await handler(request)
    except TM7Fehler as e:
        antwort = web.json_response({"fehler": str(e)}, status=400)
    antwort.headers["Cache-Control"] = "no-store"
    return antwort


def nummer(request: web.Request) -> int:
    return int(request.match_info["id"])


def gespeichert(request: web.Request) -> tuple[Path, Rezeptdatei]:
    pfad = request.app[ZUSTAND].pfad(nummer(request))
    if not pfad.is_file():
        raise TM7Fehler("Dieses Rezept wurde noch nicht umgewandelt.")
    return pfad, lade(pfad)


async def json_daten(request: web.Request) -> dict[str, Any]:
    try:
        daten = await request.json()
    except ValueError:
        daten = None
    if not isinstance(daten, dict):
        raise TM7Fehler("Ungültige Anfrage.")
    return daten


async def seite(_request: web.Request) -> web.Response:
    html = files("tm7").joinpath("seite.html").read_text(encoding="utf-8")
    return web.Response(text=html, content_type="text/html")


async def status(_request: web.Request) -> web.Response:
    return web.json_response({"fehlt": [n for k, n in PFLICHT.items() if not config.optional(k)]})


async def suche(request: web.Request) -> web.Response:
    treffer = await tandoor(request.app[SITZUNG]).suche(request.query.get("text", ""))
    return web.json_response([{"id": i, "name": n} for i, n in treffer])


async def rezepte(request: web.Request) -> web.Response:
    zustand = request.app[ZUSTAND]
    liste = []
    pfade = sorted(zustand.ordner.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for pfad in pfade:
        try:
            datei = lade(pfad)
        except TM7Fehler as e:
            _LOG.warning("%s", e)
            continue
        fehler, warnungen = pruefe(datei.original, datei.vorschlag)
        liste.append(
            {
                "id": datei.original.tandoor_id,
                "name": datei.original.name,
                "fehler": len(fehler),
                "warnungen": len(warnungen),
                "cookidoo": datei.cookidoo_id is not None,
            }
        )
    return web.json_response(liste)


def cookidoo_original(app: web.Application, rezept_id: int) -> str | None:
    """Kennung des Originals, wenn das Tandoor-Rezept aus Cookidoo stammt."""
    da = kptncook.lies_merkliste(app[ZUSTAND].uebernommen)
    return next((k for k, i in da.items() if i == rezept_id and ORIGINAL.fullmatch(k)), None)


def cookidoo_link(app: web.Application, rezept_id: int) -> str | None:
    original = cookidoo_original(app, rezept_id)
    if original is None:
        return None
    if gemerkt := lies_gemerkte(app).get(original):
        return gemerkt["link"]
    _, _, land, sprache = cookidoo_zugang()
    return f"https://cookidoo.{land}/recipes/recipe/{sprache}/{original}"


async def rezept(request: web.Request) -> web.Response:
    zustand, rezept_id = request.app[ZUSTAND], nummer(request)
    ergebnis: dict[str, Any] = {
        "id": rezept_id,
        "laeuft": rezept_id in zustand.laufend,
        "meldung": zustand.fehler.get(rezept_id),
        "original": cookidoo_link(request.app, rezept_id),
        "original_id": cookidoo_original(request.app, rezept_id),
        "rezept": None,
    }
    if zustand.pfad(rezept_id).is_file():
        datei = lade(zustand.pfad(rezept_id))
        o, v = datei.original, datei.vorschlag
        fehler, warnungen = pruefe(o, v)
        ergebnis["rezept"] = {
            "name": o.name,
            "portionen": o.portionen,
            "arbeitszeit": v.arbeitszeit_min,
            "gesamtzeit": v.gesamtzeit_min,
            "zutaten": o.zutaten,
            "original": o.schritte,
            "hinweise": v.hinweise,
            "schritte": [
                {
                    "teile": s.text.split(PLATZHALTER, 1),
                    "einstellung": einstellung_text(s.einstellung) if s.einstellung else None,
                }
                for s in v.schritte
            ],
            "fehler": fehler,
            "warnungen": warnungen,
            "cookidoo": datei.cookidoo_id is not None,
            "bild": datei.bild is not None,
        }
    return web.json_response(ergebnis)


def starte_umwandlung(
    app: web.Application, rezept_id: int, wunsch: str = "", portionen: float | None = None
) -> None:
    zustand = app[ZUSTAND]
    if rezept_id in zustand.laufend:
        raise TM7Fehler("Dieses Rezept wird gerade umgewandelt.")
    quelle, frage = tandoor(app[SITZUNG]), ki(app[SITZUNG])
    pfad = zustand.pfad(rezept_id)

    async def arbeite() -> None:
        try:
            alt = lade(pfad) if pfad.is_file() else None
            daten = await quelle.daten(rezept_id)
            original = lese_rezept(daten, portionen)
            passt, auftrag = False, wunsch
            if alt is not None:
                # Ein alter Vorschlag passt nur, solange die Zutatennummern gleich sind.
                damals = alt.original.portionen
                passt = lese_rezept(daten, damals).zutaten == alt.original.zutaten
                if damals != original.portionen:
                    auftrag = (
                        f"Das Rezept ist jetzt für {zahl(original.portionen)} statt "
                        f"{zahl(damals)} Portionen. Passe Zeiten, Mengen im Text und Durchgänge "
                        f"an. {wunsch}"
                    )
            vorschlag = await wandle_um(
                original, frage, bisher=alt.vorschlag if passt else None, wunsch=auftrag
            )
            speichere(
                Rezeptdatei(
                    original=original,
                    vorschlag=vorschlag,
                    cookidoo_id=alt.cookidoo_id if alt else None,
                    bild=alt.bild if alt else None,
                ),
                pfad,
            )
        except TM7Fehler as e:
            zustand.fehler[rezept_id] = str(e)
        except Exception:  # noqa: BLE001 - läuft im Hintergrund, sonst sieht es niemand
            _LOG.exception("Umwandlung von Rezept %s fehlgeschlagen", rezept_id)
            zustand.fehler[rezept_id] = "Unerwarteter Fehler. Einzelheiten stehen im Protokoll."
        finally:
            zustand.laufend.pop(rezept_id, None)

    zustand.fehler.pop(rezept_id, None)
    zustand.laufend[rezept_id] = asyncio.create_task(arbeite())


async def umwandeln(request: web.Request) -> web.Response:
    daten = await json_daten(request)
    wunsch = str(daten.get("wunsch") or "").strip()[:1000]
    try:
        portionen = float(daten["portionen"]) if daten.get("portionen") else None
    except (TypeError, ValueError) as e:
        raise TM7Fehler("Ungültige Anfrage.") from e
    if portionen is not None and not 0 < portionen <= 100:
        raise TM7Fehler("Bitte 1 bis 100 Portionen angeben.")
    starte_umwandlung(request.app, nummer(request), wunsch, portionen)
    return web.json_response({"laeuft": True})


async def hochladen(request: web.Request) -> web.Response:
    zustand = request.app[ZUSTAND]
    neu = (await json_daten(request)).get("neu") is True
    zugang = cookidoo_zugang()
    if zustand.hochladen.locked():
        raise TM7Fehler("Es wird gerade schon ein Rezept übertragen.")
    async with zustand.hochladen:
        if nummer(request) in zustand.laufend:
            raise TM7Fehler("Dieses Rezept wird gerade umgewandelt.")
        pfad, datei = gespeichert(request)
        if pruefe(datei.original, datei.vorschlag)[0]:
            raise TM7Fehler("Das Rezept hat noch Fehler und wird nicht hochgeladen.")
        ersetzt = datei.cookidoo_id is not None and not neu
        kennung = await (aktualisiere if ersetzt else lege_an)(datei, *zugang)
        merke(pfad, datei, cookidoo_id=kennung, bild=datei.bild if ersetzt else None)
        hinweise = [await sende_bild(request, pfad, datei, kennung, ersetzt, zugang)]
        try:
            quelle = tandoor(request.app[SITZUNG])
            await quelle.setze_tm7_schritt(nummer(request), tandoor_text(datei))
        except TM7Fehler as e:
            hinweise.append(f"Die TM7-Fassung steht noch nicht in Tandoor. {e}")
    return web.json_response({"ok": True, "hinweis": " ".join(h for h in hinweise if h) or None})


def merke(pfad: Path, datei: Rezeptdatei, **werte: str | None) -> None:
    """Inzwischen kann neu umgewandelt worden sein: nur diese Werte eintragen."""
    aktuell = lade(pfad) if pfad.is_file() else datei
    speichere(aktuell.model_copy(update=werte), pfad)


async def sende_bild(
    request: web.Request,
    pfad: Path,
    datei: Rezeptdatei,
    kennung: str,
    ersetzt: bool,
    zugang: tuple[str, str, str, str],
) -> str | None:
    """Ein Fehler beim Bild ist nur ein Hinweis, das Rezept ist dann schon in Cookidoo."""
    try:
        bild = await tandoor(request.app[SITZUNG]).bild(nummer(request))
        if bild is None:
            _LOG.info("Rezept %s hat in Tandoor kein Bild.", nummer(request))
            return None
        summe = hashlib.sha256(bild).hexdigest()
        bekannt = datei.bild if ersetzt else None
        if summe == bekannt:
            return None
        if await uebertrage_bild(kennung, bild, ersetzt and bekannt is None, *zugang):
            merke(pfad, datei, cookidoo_id=kennung, bild=summe)
            _LOG.info("Bild zu Rezept %s übertragen.", nummer(request))
        else:
            _LOG.info("Rezept %s hat in Cookidoo schon ein Foto, es bleibt.", nummer(request))
    except TM7Fehler as e:
        _LOG.warning("Bild zu Rezept %s: %s", nummer(request), e)
        return f"Das Bild kam nicht mit: {e}"
    return None


def grundvorrat(app: web.Application) -> str:
    pfad = app[ZUSTAND].vorrat
    return pfad.read_text(encoding="utf-8") if pfad.is_file() else GRUNDVORRAT


async def vorrat(request: web.Request) -> web.Response:
    if request.method == "POST":
        text = str((await json_daten(request)).get("text") or "")[:5000]
        request.app[ZUSTAND].vorrat.write_text(text, encoding="utf-8")
    return web.json_response({"text": grundvorrat(request.app)})


def kennung(wert: Any) -> int | str:
    return wert if isinstance(wert, str) and ORIGINAL.fullmatch(wert) else int(wert)


def lies_gemerkte(app: web.Application) -> dict[str, dict[str, Any]]:
    """Schon geladene Original-Rezepte aus Cookidoo."""
    pfad = app[ZUSTAND].originale
    try:
        return json.loads(pfad.read_text(encoding="utf-8")) if pfad.is_file() else {}
    except ValueError:
        return {}


async def hole_rezept(app: web.Application, nummer: int | str) -> dict[str, Any]:
    if isinstance(nummer, int):
        return await tandoor(app[SITZUNG]).daten(nummer)
    rezept = lies_gemerkte(app).get(nummer)
    if rezept is None:
        raise TM7Fehler("Ein Cookidoo-Rezept ist hier nicht mehr bekannt. Bitte entfernen.")
    return rezept


async def lade_vorschau(app: web.Application, nummer: int | str) -> bytes | None:
    if isinstance(nummer, int):
        bild = await tandoor(app[SITZUNG]).bild(nummer)
    else:
        adresse = (lies_gemerkte(app).get(nummer) or {}).get("image")
        if not adresse:
            return None
        try:
            async with app[SITZUNG].get(adresse, timeout=aiohttp.ClientTimeout(total=20)) as r:
                bild = await r.read() if r.status == 200 else None
        except (aiohttp.ClientError, TimeoutError):
            return None
    return await asyncio.to_thread(als_jpeg, bild, VORSCHAUKANTE) if bild else None


async def vorschaubild(request: web.Request) -> web.StreamResponse:
    """Kleines Rezeptbild. Tandoor selbst ist vom Handy aus oft nicht erreichbar."""
    zustand, nummer = request.app[ZUSTAND], kennung(request.match_info["id"])
    pfad = zustand.bilder / f"{nummer}.jpg"
    if not pfad.is_file() or time.time() - pfad.stat().st_mtime > BILD_HALTBAR:
        if time.time() - zustand.ohne_bild.get(nummer, 0) < OHNE_BILD_MERKEN:
            raise web.HTTPNotFound
        try:
            async with zustand.bildlader:
                bild = await lade_vorschau(request.app, nummer)
        except TM7Fehler as e:
            _LOG.info("Kein Vorschaubild zu %s: %s", nummer, e)
            bild = None
        if bild is None:
            zustand.ohne_bild[nummer] = time.time()
            raise web.HTTPNotFound
        zustand.bilder.mkdir(exist_ok=True)
        pfad.write_bytes(bild)
    return web.FileResponse(pfad, headers={"Cache-Control": "private, max-age=86400"})


async def ergaenze_bilder(app: web.Application) -> None:
    """Vor 0.8.0 gelesene Cookidoo-Rezepte kennen ihr Bild noch nicht."""
    fehlen = [i for i, r in lies_gemerkte(app).items() if "image" not in r]
    if not fehlen:
        return
    try:
        neu = await lies_nach(fehlen, *cookidoo_zugang())
    except TM7Fehler as e:
        _LOG.warning("Bilder aus Cookidoo: %s", e)
        return
    app[ZUSTAND].originale.write_text(json.dumps(lies_gemerkte(app) | neu), encoding="utf-8")
    app[ZUSTAND].ohne_bild.clear()
    _LOG.info("Bilder zu %s Cookidoo-Rezepten ergänzt.", len(neu))


async def einkauf(request: web.Request) -> web.Response:
    try:
        wahl = [
            (kennung(r["id"]), float(r["portionen"]) if r.get("portionen") else None)
            for r in (await json_daten(request))["rezepte"]
        ]
    except (KeyError, TypeError, ValueError) as e:
        raise TM7Fehler("Ungültige Anfrage.") from e
    if len(wahl) > 30 or any(p is not None and not 0 < p <= 100 for _, p in wahl):
        raise TM7Fehler("Bitte höchstens 30 Rezepte mit je 1 bis 100 Portionen wählen.")
    daten = await asyncio.gather(*(hole_rezept(request.app, i) for i, _ in wahl))
    gewaehlt = [(d, p or portionen_von(d)) for d, (_, p) in zip(daten, wahl, strict=True)]
    posten = sammle(gewaehlt, namen(grundvorrat(request.app)))
    return web.json_response(
        {
            "rezepte": [{"id": d["id"], "name": d["name"], "portionen": p} for d, p in gewaehlt],
            "posten": [
                {
                    "name": p.name,
                    "menge": p.menge(),
                    "notiz": ", ".join(p.notizen),
                    "rezepte": p.rezepte,
                    "da": p.da,
                }
                for p in posten
            ],
            "warnungen": [
                f"„{d['name']}“ bindet ein anderes Rezept ein. Dessen Zutaten fehlen hier."
                for d, _ in gewaehlt
                if any(s.get("step_recipe") for s in d["steps"])
            ],
        }
    )


async def listen(request: web.Request) -> web.Response:
    zuletzt = merkzettel.lies(request.app[ZUSTAND].merkzettel).zuletzt
    ergebnis = await Hauslisten(request.app[SITZUNG]).listen()
    return web.json_response([x | {"zuletzt": x["id"] == zuletzt} for x in ergebnis])


async def finde_liste(ziel: Hauslisten, kennung: Any) -> dict[str, Any]:
    liste = next((x for x in await ziel.listen() if x["id"] == kennung), None)
    if liste is None:
        raise TM7Fehler("Diese Liste gibt es in Home Assistant nicht mehr.")
    return liste


async def einkauf_stand(request: web.Request) -> web.Response:
    ziel = Hauslisten(request.app[SITZUNG])
    liste = await finde_liste(ziel, request.query.get("liste"))
    zettel = merkzettel.lies(request.app[ZUSTAND].merkzettel)
    offen = await ziel.offene(liste["id"]) if liste["beschreibung"] else []
    return web.json_response(
        merkzettel.stand(zettel, liste["id"], offen, request.query.get("plan"))
    )


async def einkauf_senden(request: web.Request) -> web.Response:
    daten = await json_daten(request)
    try:
        posten = [(str(p["name"])[:200], str(p["menge"])[:200]) for p in daten["posten"]]
    except (KeyError, TypeError) as e:
        raise TM7Fehler("Ungültige Anfrage.") from e
    if not posten or len(posten) > 300:
        raise TM7Fehler("Es ist nichts zum Einkaufen übrig.")
    plan = None if daten.get("plan") is None else str(daten["plan"])[:50]
    zustand, ziel = request.app[ZUSTAND], Hauslisten(request.app[SITZUNG])
    liste = await finde_liste(ziel, daten.get("liste"))
    gesendet: list[str] = []
    fehler = None
    async with zustand.einkauf:
        offen = await ziel.offene(liste["id"])
        zettel = merkzettel.lies(zustand.merkzettel)
        zettel.zuletzt = liste["id"]
        for name, menge in posten:
            try:
                await merkzettel.trage_ein(ziel, liste, zettel, offen, name, menge, plan)
            except TM7Fehler as e:
                fehler = f"Bei „{name}“ ging es nicht weiter. {e}"
                break
            gesendet.append(name)
        merkzettel.schreibe(zustand.merkzettel, zettel)
    return web.json_response({"gesendet": gesendet, "fehler": fehler})


async def einkauf_entfernen(request: web.Request) -> web.Response:
    daten = await json_daten(request)
    zustand, ziel = request.app[ZUSTAND], Hauslisten(request.app[SITZUNG])
    liste = (await finde_liste(ziel, daten.get("liste")))["id"]
    async with zustand.einkauf:
        zettel = merkzettel.lies(zustand.merkzettel)
        offen = await ziel.offene(liste)
        await merkzettel.nimm_weg(ziel, liste, zettel, offen, str(daten.get("name")))
        merkzettel.schreibe(zustand.merkzettel, zettel)
    return web.json_response({"ok": True})


async def loeschen(request: web.Request) -> web.Response:
    if nummer(request) in request.app[ZUSTAND].laufend:
        raise TM7Fehler("Dieses Rezept wird gerade umgewandelt.")
    pfad = request.app[ZUSTAND].pfad(nummer(request))
    pfad.unlink(missing_ok=True)
    pfad.with_suffix(".md").unlink(missing_ok=True)
    return web.json_response({"ok": True})


def lies_plan(app: web.Application) -> Wochenplan | None:
    pfad = app[ZUSTAND].plan
    if not pfad.is_file():
        return None
    try:
        return Wochenplan.model_validate_json(pfad.read_text(encoding="utf-8"))
    except ValidationError:
        _LOG.warning("Der gespeicherte Wochenplan ist nicht lesbar.")
        return None


async def plan(request: web.Request) -> web.Response:
    zustand, aktuell = request.app[ZUSTAND], lies_plan(request.app)
    daten = aktuell.model_dump(mode="json") if aktuell else None
    for gericht in daten["gerichte"] if daten else []:
        pfad = None if gericht["link"] else zustand.pfad(gericht["id"])
        datei = lade(pfad) if pfad and pfad.is_file() else None
        gericht["tm7"] = datei.original.portionen if datei else None
        gericht["cookidoo"] = bool(datei and datei.cookidoo_id)
        gericht["original"] = None if gericht["link"] else cookidoo_link(request.app, gericht["id"])
        if hinweis := lagerhinweis(aktuell.gericht(gericht["id"])):
            gericht["hinweise"].append(hinweis)
    if aktuell:
        daten["uebersicht"] = aktuell.uebersicht()
    return web.json_response(
        {"laeuft": zustand.plant is not None, "fehler": zustand.planfehler, "plan": daten}
    )


async def schlagwoerter(request: web.Request) -> web.Response:
    return web.json_response(await tandoor(request.app[SITZUNG]).schlagwoerter())


async def cookidoo_listen(_request: web.Request) -> web.Response:
    listen = await lies_listen(*cookidoo_zugang())
    return web.json_response([{"id": i, "name": n, "anzahl": len(k)} for i, n, k in listen])


async def auswahl_fuer(
    app: web.Application, vorgaben: Vorgaben, ohne: set[int | str]
) -> tuple[list[dict[str, Any]], list[str]]:
    """Rezepte aus Tandoor und Cookidoo, die in den Plan dürfen, und Hinweise dazu."""
    hinweise = []
    daten, gesamt = await tandoor(app[SITZUNG]).alle_daten(
        vorgaben.schlagwort, MAX_REZEPTE + len(ohne)
    )
    if gesamt > len(daten):
        hinweise.append(f"Aus Tandoor kamen {len(daten)} von {gesamt} Rezepten in die Auswahl.")
    if vorgaben.cookidoo:
        bekannt = lies_gemerkte(app)
        try:
            nummern, neu = await lies_originale(
                vorgaben.cookidoo, bekannt, MAX_ORIGINALE, *cookidoo_zugang()
            )
            bekannt |= neu
            if neu:
                app[ZUSTAND].originale.write_text(json.dumps(bekannt), encoding="utf-8")
            da = [bekannt[n] for n in nummern if n in bekannt]
            _LOG.info("Cookidoo-Liste: %s Rezepte, %s davon gelesen.", len(nummern), len(da))
            # Schon nach Tandoor geholte Originale kämen sonst doppelt in die Auswahl.
            in_tandoor = {r["id"] for r in daten}
            geholt = kptncook.lies_merkliste(app[ZUSTAND].uebernommen)
            daten = [*daten, *(r for r in da if geholt.get(r["id"]) not in in_tandoor)]
            if len(da) < len(nummern):
                hinweise.append(
                    f"Aus Cookidoo kamen {len(da)} von {len(nummern)} Rezepten in die Auswahl. "
                    "Beim nächsten Plan holt die App weitere."
                )
        except TM7Fehler as e:
            _LOG.warning("Cookidoo-Liste: %s", e)
            hinweise.append(f"Die Cookidoo-Liste fehlt in der Auswahl. {e}")
    return [r for r in kochbar(daten) if r["id"] not in ohne], hinweise


async def sichere_plan(app: web.Application, plan: Wochenplan) -> None:
    app[ZUSTAND].plan.write_text(plan.model_dump_json(indent=2), encoding="utf-8")
    try:
        await zeige_sensor(app)
    except TM7Fehler as e:
        _LOG.warning("Wochenplan-Sensor: %s", e)


async def zeige_sensor(app: web.Application) -> None:
    """Stellt den Plan für Karten in Home Assistant als Sensor bereit."""
    plan = lies_plan(app)
    if plan is None or not os.environ.get("SUPERVISOR_TOKEN"):
        return
    tage = plan.uebersicht()
    heute = next((t for t in tage if t["datum"] == date.today().isoformat()), None)
    await Hauslisten(app[SITZUNG]).zeige(
        PLANSENSOR,
        ((heute and heute["gericht"]) or "Nichts geplant")[:250],
        {
            "friendly_name": "Wochenplan",
            "icon": "mdi:silverware-fork-knife",
            "tage": [{k: t[k] for k in ("datum", "gericht", "kochen")} for t in tage],
        },
    )


async def pflege_sensor(app: web.Application) -> None:
    """Erneuert den Sensor am neuen Tag und nach einem Neustart von Home Assistant."""
    gemeldet = False
    while True:
        try:
            await zeige_sensor(app)
            gemeldet = False
        except TM7Fehler as e:
            if not gemeldet:
                _LOG.warning("Wochenplan-Sensor: %s", e)
                gemeldet = True
        await asyncio.sleep(SENSORTAKT)


def starte_plan(app: web.Application, arbeit: Callable[[], Awaitable[Wochenplan]]) -> None:
    zustand = app[ZUSTAND]
    if zustand.plant is not None:
        raise TM7Fehler("Der Wochenplan wird gerade erstellt.")

    async def arbeite() -> None:
        try:
            neu = await arbeit()
            await sichere_plan(app, neu)
        except TM7Fehler as e:
            zustand.planfehler = str(e)
        except Exception:  # noqa: BLE001 - läuft im Hintergrund, sonst sieht es niemand
            _LOG.exception("Wochenplan fehlgeschlagen")
            zustand.planfehler = "Unerwarteter Fehler. Einzelheiten stehen im Protokoll."
        finally:
            zustand.plant = None

    zustand.planfehler = None
    zustand.plant = asyncio.create_task(arbeite())


async def plan_neu(request: web.Request) -> web.Response:
    try:
        vorgaben = Vorgaben.model_validate(await json_daten(request))
    except ValidationError as e:
        raise TM7Fehler("Bitte die Angaben zum Wochenplan prüfen.") from e
    frage = ki(request.app[SITZUNG])
    alt = lies_plan(request.app)

    async def arbeit() -> Wochenplan:
        auswahl, hinweise = await auswahl_fuer(request.app, vorgaben, set())
        if not auswahl:
            raise TM7Fehler(" ".join(["Es gibt dafür keine passenden Rezepte.", *hinweise]))
        gerichte, hinweis = await waehle(
            frage,
            auswahl,
            vorgaben,
            vorgaben.anzahl,
            zuletzt=[g.name for g in alt.gerichte] if alt else [],
        )
        if not gerichte:
            raise TM7Fehler(f"Kein Rezept passt als Hauptgericht. {hinweis}".strip())
        if len(gerichte) < vorgaben.anzahl:
            hinweis = f"Nur {len(gerichte)} von {vorgaben.anzahl} Gerichten gefunden. {hinweis}"
        verteile(gerichte, vorgaben.tage)
        hinweis = " ".join([hinweis, *hinweise]).strip()
        erstellt = datetime.now().astimezone().isoformat(timespec="seconds")
        return Wochenplan(vorgaben=vorgaben, gerichte=gerichte, hinweis=hinweis, erstellt=erstellt)

    starte_plan(request.app, arbeit)
    return web.json_response({"laeuft": True})


def plan_zum_aendern(app: web.Application) -> Wochenplan:
    if app[ZUSTAND].plant is not None:
        raise TM7Fehler("Der Wochenplan wird gerade erstellt.")
    aktuell = lies_plan(app)
    if aktuell is None:
        raise TM7Fehler("Es gibt noch keinen Wochenplan.")
    return aktuell


def gericht_aus(aktuell: Wochenplan, nummer: Any) -> Gericht:
    gericht = aktuell.gericht(nummer)
    if gericht is None:
        raise TM7Fehler("Dieses Gericht steht nicht mehr im Plan.")
    return gericht


def tag_aus(aktuell: Wochenplan, wert: Any) -> int:
    if not isinstance(wert, int) or not 0 <= wert < aktuell.laenge:
        raise TM7Fehler("Diesen Tag gibt es im Plan nicht.")
    return wert


async def rechne_neu(app: web.Application, aktuell: Wochenplan, betroffen: list[Gericht]) -> None:
    for alt in betroffen:
        rezept = await hole_rezept(app, alt.id)
        wahl = alt.wahl or Wahl(
            id=alt.id,
            reicht_fuer=max(0.5, portionen_von(rezept)),
            **alt.model_dump(include={"grund", "nutzt", "zweiter_tag", "kleinkind"}),
        )
        neu = berechne(rezept, wahl, aktuell.vorgaben, len(alt.tage))
        aktuell.gerichte[aktuell.gerichte.index(alt)] = neu.model_copy(update={"tage": alt.tage})


async def plan_tag(request: web.Request) -> web.Response:
    """Belegt einen Tag mit einem Gericht aus dem Plan oder lässt ihn frei."""
    daten = await json_daten(request)
    aktuell = plan_zum_aendern(request.app)
    tag = tag_aus(aktuell, daten.get("tag"))
    gericht = None if daten.get("id") is None else gericht_aus(aktuell, daten["id"])
    await rechne_neu(request.app, aktuell, aktuell.setze_tag(tag, gericht))
    await sichere_plan(request.app, aktuell)
    return web.json_response({"ok": True})


async def plan_verschieben(request: web.Request) -> web.Response:
    daten = await json_daten(request)
    aktuell = plan_zum_aendern(request.app)
    richtung = -1 if daten.get("richtung") == -1 else 1
    aktuell.verschiebe(gericht_aus(aktuell, daten.get("id")), richtung)
    await sichere_plan(request.app, aktuell)
    return web.json_response({"ok": True})


async def plan_entfernen(request: web.Request) -> web.Response:
    aktuell = plan_zum_aendern(request.app)
    aktuell.gerichte.remove(gericht_aus(aktuell, (await json_daten(request)).get("id")))
    await sichere_plan(request.app, aktuell)
    return web.json_response({"ok": True})


async def plan_rezepte(request: web.Request) -> web.Response:
    """Rezepte zum Selbstwählen, aus Tandoor und schon gelesenen Cookidoo-Listen.

    Ein nach Tandoor geholtes Original steht nur einmal da, mit "original" als Verweis.
    """
    text = request.query.get("text", "").strip()
    ziel = tandoor(request.app[SITZUNG])
    vorhanden = await ziel.alle_namen()
    gemerkt = lies_gemerkte(request.app)
    geholt = {
        k: i
        for k, i in kptncook.lies_merkliste(request.app[ZUSTAND].uebernommen).items()
        if ORIGINAL.fullmatch(k) and i in vorhanden
    }
    original = {i: k for k, i in geholt.items()}

    def passt(name: str) -> bool:
        return text.casefold() in name.casefold()

    treffer = {i for i, n in vorhanden.items() if passt(n)}
    # In Tandoor kann das Rezept inzwischen anders heißen als in Cookidoo.
    treffer |= {i for k, i in geholt.items() if k in gemerkt and passt(gemerkt[k]["name"])}
    if text:  # Tandoor findet auch ähnliche Schreibweisen.
        treffer |= {i for i, _ in await ziel.suche(text) if i in vorhanden}
    liste = [
        {"id": i, "name": vorhanden[i], "quelle": "Tandoor", "original": original.get(i)}
        for i in treffer
    ]
    liste += [
        {"id": k, "name": r["name"], "quelle": "Cookidoo", "link": r["link"], "original": None}
        for k, r in gemerkt.items()
        if k not in geholt and passt(r["name"])
    ]
    return web.json_response(sorted(liste, key=lambda t: t["name"].casefold()))


async def plan_tauschen(request: web.Request) -> web.Response:
    """Ersetzt ein Gericht: mit "neu" durch ein bestimmtes, sonst wählt die KI.

    Mit "tag" gilt das nur für diesen Tag, sonst für alle Tage des Gerichts.
    """
    app, daten = request.app, await json_daten(request)
    aktuell = plan_zum_aendern(app)
    if daten.get("tag") is None:
        alt = gericht_aus(aktuell, daten.get("id"))
        tage = list(alt.tage)
        if not tage:
            raise TM7Fehler("Dieses Gericht steht an keinem Tag.")
    else:
        alt, tage = None, [tag_aus(aktuell, daten["tag"])]
    try:
        neu = None if daten.get("neu") is None else kennung(daten["neu"])
    except (TypeError, ValueError) as e:
        raise TM7Fehler("Ungültige Anfrage.") from e

    async def setze_ein(gericht: Gericht) -> Wochenplan:
        betroffen: dict[int | str, Gericht] = {}
        for tag in tage:
            betroffen |= {g.id: g for g in aktuell.setze_tag(tag, gericht)}
        await rechne_neu(app, aktuell, [g for g in betroffen.values() if g.tage])
        if alt is not None and alt.id != gericht.id:
            aktuell.gerichte = [g for g in aktuell.gerichte if g.id != alt.id]
        return aktuell

    if neu is not None and (vorhanden := aktuell.gericht(neu)):
        await sichere_plan(app, await setze_ein(vorhanden))
        return web.json_response({"laeuft": False})
    frage = ki(app[SITZUNG])
    rezept = None if neu is None else await hole_rezept(app, neu)
    if rezept is not None and not kochbar([rezept]):
        raise TM7Fehler("Das Rezept hat keine Zutaten oder keine Zubereitung.")

    async def arbeit() -> Wochenplan:
        bleibt = [g.name for g in aktuell.gerichte if g is not alt]
        if rezept is not None:
            try:
                gerichte, _ = await waehle(
                    frage, [rezept], aktuell.vorgaben, 1, bleibt, tage=len(tage), festgelegt=True
                )
            except TM7Fehler as e:
                _LOG.warning("Gewähltes Gericht ohne Einschätzung der KI: %s", e)
                gerichte = []
            if not gerichte:
                wahl = Wahl(id=neu, reicht_fuer=max(0.5, portionen_von(rezept)))
                gerichte = [berechne(rezept, wahl, aktuell.vorgaben, len(tage))]
        else:
            weg = {g.id for g in aktuell.gerichte} | set(aktuell.abgelehnt)
            auswahl, _ = await auswahl_fuer(app, aktuell.vorgaben, weg)
            gerichte = []
            if auswahl:
                gerichte, _ = await waehle(
                    frage, auswahl, aktuell.vorgaben, 1, bleibt, tage=len(tage)
                )
            if not gerichte:
                raise TM7Fehler("Es gibt kein weiteres passendes Hauptgericht.")
            if alt is not None:
                aktuell.abgelehnt.append(alt.id)
        aktuell.gerichte.append(gerichte[0])
        return await setze_ein(gerichte[0])

    starte_plan(app, arbeit)
    return web.json_response({"laeuft": True})


def sichere(app: web.Application, eintrag: Eintrag) -> None:
    ordner = app[ZUSTAND].eingang
    ordner.mkdir(parents=True, exist_ok=True)
    (ordner / f"{eintrag.id}.json").write_text(eintrag.model_dump_json(), encoding="utf-8")


def eintraege(app: web.Application) -> list[Eintrag]:
    pfade = sorted(
        app[ZUSTAND].eingang.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True
    )
    return [Eintrag.model_validate_json(p.read_text(encoding="utf-8")) for p in pfade]


def eintrag_aus(request: web.Request) -> Eintrag:
    pfad = request.app[ZUSTAND].eingang / f"{request.match_info['id']}.json"
    if not pfad.is_file():
        raise TM7Fehler("Dieser Eintrag ist nicht mehr da.")
    return Eintrag.model_validate_json(pfad.read_text(encoding="utf-8"))


def starte_lesen(
    app: web.Application, eintrag: Eintrag, wunsch: str = "", melden: bool = False
) -> None:
    zustand = app[ZUSTAND]
    if eintrag.id in zustand.liest:
        raise TM7Fehler("Dieses Rezept wird gerade gelesen.")
    frage = ki(app[SITZUNG])

    async def arbeite() -> None:
        try:
            if kptncook.ist_link(eintrag.link) and not eintrag.text and not eintrag.bilder:
                await lies_kptncook(app, eintrag)
                return
            if ORIGINAL_LINK.match(eintrag.link or "") and not eintrag.text and not eintrag.bilder:
                await lies_cookidoo(app, eintrag)
                return
            if eintrag.link and not eintrag.text and not eintrag.bilder:
                fund = await lies_link(eintrag.link)
                eintrag.text, eintrag.bildadresse = fund.text, fund.bild
            eintrag.rezept = await lies_rezept(
                frage, eintrag.text, eintrag.bilder, eintrag.rezept, wunsch
            )
            material = None if eintrag.bilder else f"{eintrag.text} {wunsch}"
            eintrag.warnungen = pruefe_uebernahme(eintrag.rezept, material)
            eintrag.fehler = None
        except TM7Fehler as e:
            eintrag.fehler = str(e)
        except Exception:  # noqa: BLE001 - läuft im Hintergrund, sonst sieht es niemand
            _LOG.exception("Lesen von Eintrag %s fehlgeschlagen", eintrag.id)
            eintrag.fehler = "Unerwarteter Fehler. Einzelheiten stehen im Protokoll."
        finally:
            sichere(app, eintrag)
            zustand.liest.pop(eintrag.id, None)

    async def arbeite_und_melde() -> None:
        await arbeite()
        if melden:
            text = eintrag.fehler or f"„{eintrag.rezept.name}“ liegt zum Prüfen im Eingang."
            with suppress(TM7Fehler):
                await Hauslisten(app[SITZUNG]).melde(
                    "TM7-Rezepte", f"{text}\n\n{eintrag.link}", eintrag.id
                )

    eintrag.fehler = None
    sichere(app, eintrag)
    zustand.liest[eintrag.id] = asyncio.create_task(arbeite_und_melde())


def nimm_link(app: web.Application, link: str, melden: bool = False) -> str:
    """Liest einen Link ein. Denselben Link kein zweites Mal, außer er schlug fehl."""
    for alt in eintraege(app):
        if alt.link == link:
            if (alt.fehler or not alt.rezept) and alt.id not in app[ZUSTAND].liest:
                starte_lesen(app, alt, melden=melden)
            return alt.id
    eintrag = Eintrag(id=uuid.uuid4().hex[:12], link=link)
    starte_lesen(app, eintrag, melden=melden)
    return eintrag.id


async def eingang_neu(request: web.Request) -> web.Response:
    daten = await json_daten(request)
    text = str(daten.get("text") or "").strip()[:40_000]
    bilder = daten.get("bilder") or []
    if not isinstance(bilder, list) or len(bilder) > 5:
        raise TM7Fehler("Bitte höchstens fünf Bilder auf einmal.")
    if not all(isinstance(b, str) and b.startswith("data:image/jpeg;base64,") for b in bilder):
        raise TM7Fehler("Ein Bild lässt sich nicht lesen.")
    if len(kptncook.finde_links(text)) > 1:
        raise TM7Fehler("Mehrere KptnCook-Links fügst du unten bei „KptnCook“ ein.")
    link = finde_link(text)
    # Ein geteilter Link bringt oft Titel oder Werbesatz mit. Ein ganzes Rezept ist länger.
    if link and not bilder and len(text) - len(link) < 200:
        return web.json_response({"id": nimm_link(request.app, link)})
    if not text and not bilder:
        raise TM7Fehler("Bitte einen Link, einen Text oder ein Bild angeben.")
    eintrag = Eintrag(id=uuid.uuid4().hex[:12], link=link, text=text or None, bilder=bilder)
    starte_lesen(request.app, eintrag)
    return web.json_response({"id": eintrag.id})


async def eingang_liste(request: web.Request) -> web.Response:
    liest = request.app[ZUSTAND].liest
    return web.json_response(
        [
            {
                "id": e.id,
                "name": e.rezept.name if e.rezept else e.link or "Eingefügtes Rezept",
                "stand": "liest"
                if e.id in liest
                else "bereit"
                if e.rezept and not e.fehler
                else "fehler",
            }
            for e in eintraege(request.app)
            if e.tandoor_id is None
        ]
    )


async def eingang_eintrag(request: web.Request) -> web.Response:
    e = eintrag_aus(request)
    return web.json_response(
        {
            "laeuft": e.id in request.app[ZUSTAND].liest,
            "link": e.link,
            "text": e.text,
            "rezept": e.rezept.model_dump() if e.rezept else None,
            "warnungen": e.warnungen,
            "fehler": e.fehler or (None if e.rezept else "Das Lesen wurde unterbrochen."),
            "tandoor_id": e.tandoor_id,
            "original": e.cookidoo_id is not None,
        }
    )


async def eingang_korrigieren(request: web.Request) -> web.Response:
    e = eintrag_aus(request)
    if e.tandoor_id is not None:
        raise TM7Fehler("Das Rezept liegt schon in Tandoor. Bitte dort ändern.")
    starte_lesen(
        request.app, e, str((await json_daten(request)).get("wunsch") or "").strip()[:1000]
    )
    return web.json_response({"laeuft": True})


async def eingang_speichern(request: web.Request) -> web.Response:
    """Legt das normale Rezept in Tandoor an und startet die TM7-Fassung."""
    zustand, e = request.app[ZUSTAND], eintrag_aus(request)
    if e.rezept is None or e.id in zustand.liest or e.id in zustand.speichert:
        raise TM7Fehler("Das Rezept ist noch nicht fertig.")
    if e.tandoor_id is not None:
        return web.json_response({"id": e.tandoor_id, "hinweis": None})
    zustand.speichert.add(e.id)
    try:
        e.tandoor_id, hinweis = await uebernimm(
            request.app,
            e.rezept,
            e.link,
            e.bildadresse,
            e.kptncook_id or e.cookidoo_id,
            e.tm7_text,
        )
        e.bilder = []
        sichere(request.app, e)
    finally:
        zustand.speichert.discard(e.id)
    if e.rezept.eignung != "nicht" and not e.cookidoo_id:
        starte_umwandlung(request.app, e.tandoor_id)
    return web.json_response({"id": e.tandoor_id, "hinweis": hinweis})


async def uebernimm(
    app: web.Application,
    rezept: Normalrezept,
    link: str | None,
    bildadresse: str | None,
    herkunft: str | None = None,
    tm7_text: str | None = None,
) -> tuple[int, str | None]:
    """Legt ein Rezept in Tandoor an. Mit herkunft nie zweimal, außer es ist dort gelöscht."""
    zustand, ziel = app[ZUSTAND], tandoor(app[SITZUNG])
    async with zustand.uebernahme:
        da = kptncook.lies_merkliste(zustand.uebernommen)
        if herkunft in da and await ziel.gibt_es(da[herkunft]):
            return da[herkunft], None
        nummer = await ziel.lege_an(rezept, link)
        if herkunft:
            da[herkunft] = nummer
            zustand.uebernommen.write_text(json.dumps(da), encoding="utf-8")
    hinweise = []
    if tm7_text:
        try:
            await ziel.setze_tm7_schritt(nummer, tm7_text)
        except TM7Fehler as e:
            _LOG.warning("TM7-Schritt zu Rezept %s: %s", nummer, e)
            hinweise.append("Die Einstellungen für den TM7 stehen nicht mit in Tandoor.")
    if bildadresse:
        try:
            bild = await lade_bild(bildadresse)
            await ziel.setze_bild(nummer, await asyncio.to_thread(als_jpeg, bild))
        except TM7Fehler:
            # Die Bildadresse kann einen Schlüssel enthalten, deshalb steht sie nicht im Protokoll.
            _LOG.warning("Das Bild zu Rezept %s kam nicht mit.", nummer)
            hinweise.append("Das Bild kam nicht mit. Du kannst es in Tandoor selbst hinzufügen.")
    await tagge_neues(app, nummer)
    return nummer, " ".join(hinweise) or None


async def tagge_neues(app: web.Application, nummer: int) -> None:
    """Schlagwörter sind Beiwerk: Klappt es nicht, ist das Rezept trotzdem gespeichert."""
    erlaubt = tags.lies_liste(app[ZUSTAND].schlagwoerter)
    if not erlaubt:
        return
    try:
        ziel = tandoor(app[SITZUNG])
        neu = await tags.ordne_zu(ki(app[SITZUNG]), [await ziel.daten(nummer)], erlaubt)
        await ziel.ergaenze_schlagwoerter(nummer, neu.get(nummer, []))
    except TM7Fehler as e:
        _LOG.warning("Schlagwörter zu Rezept %s: %s", nummer, e)


async def tags_stand(request: web.Request) -> web.Response:
    zustand = request.app[ZUSTAND]
    return web.json_response(
        {
            "liste": tags.lies_liste(zustand.schlagwoerter),
            "laeuft": zustand.taggt is not None,
            "fehler": zustand.tagfehler,
            "vorschlaege": zustand.tagvorschlaege,
        }
    )


async def tags_liste(request: web.Request) -> web.Response:
    liste = tags.trenne(str((await json_daten(request)).get("text") or "")[:5000])
    request.app[ZUSTAND].schlagwoerter.write_text("\n".join(liste), encoding="utf-8")
    return web.json_response({"liste": liste})


async def tags_vorschlagen(request: web.Request) -> web.Response:
    """Schlägt für alle Rezepte in Tandoor Schlagwörter vor und trägt noch nichts ein."""
    app, zustand = request.app, request.app[ZUSTAND]
    if zustand.taggt:
        raise TM7Fehler("Die KI ordnet gerade schon Schlagwörter zu.")
    erlaubt = tags.lies_liste(zustand.schlagwoerter)
    if not erlaubt:
        raise TM7Fehler("Bitte zuerst mindestens ein Schlagwort angeben.")
    frage, ziel = ki(app[SITZUNG]), tandoor(app[SITZUNG])

    async def arbeite() -> None:
        try:
            daten, _ = await ziel.alle_daten(None, 2000)
            neu = await tags.ordne_zu(frage, daten, erlaubt)
            liste = {w.casefold() for w in erlaubt}
            # Rezepte ganz ohne passendes Schlagwort kommen mit, damit sie nicht unbemerkt bleiben.
            zustand.tagvorschlaege = sorted(
                (
                    {"id": r["id"], "name": r["name"], "hat": hat, "neu": neu.get(r["id"], [])}
                    for r in daten
                    for hat in [tags.namen(r)]
                    if neu.get(r["id"]) or not liste & {n.casefold() for n in hat}
                ),
                key=lambda r: r["name"].casefold(),
            )
        except TM7Fehler as e:
            zustand.tagfehler = str(e)
        except Exception:  # noqa: BLE001 - läuft im Hintergrund, sonst sieht es niemand
            _LOG.exception("Schlagwörter vorschlagen fehlgeschlagen")
            zustand.tagfehler = "Unerwarteter Fehler. Einzelheiten stehen im Protokoll."
        finally:
            zustand.taggt = None

    zustand.tagfehler = zustand.tagvorschlaege = None
    zustand.taggt = asyncio.create_task(arbeite())
    return web.json_response({"laeuft": True})


async def tags_eintragen(request: web.Request) -> web.Response:
    daten, zustand = await json_daten(request), request.app[ZUSTAND]
    nummer, neu = daten.get("id"), daten.get("neu")
    if not isinstance(nummer, int) or not isinstance(neu, list):
        raise TM7Fehler("Ungültige Anfrage.")
    erlaubt = tags.lies_liste(zustand.schlagwoerter)
    await tandoor(request.app[SITZUNG]).ergaenze_schlagwoerter(
        nummer, [w for w in erlaubt if w in neu]
    )
    zustand.tagvorschlaege = [r for r in zustand.tagvorschlaege or [] if r["id"] != nummer]
    return web.json_response({"ok": True})


async def eingang_loeschen(request: web.Request) -> web.Response:
    zustand, e = request.app[ZUSTAND], eintrag_aus(request)
    if e.id in zustand.liest or e.id in zustand.speichert:
        raise TM7Fehler("Dieses Rezept wird gerade bearbeitet.")
    (zustand.eingang / f"{e.id}.json").unlink(missing_ok=True)
    return web.json_response({"ok": True})


def kptncook_konto(app: web.Application) -> kptncook.KptnCook:
    """Geteilte Links gehen auch ohne Konto, dann bleiben E-Mail und Passwort leer."""
    zustand = app[ZUSTAND]
    if zustand.konto is None:
        zustand.konto = kptncook.KptnCook(
            app[SITZUNG],
            config.optional("KPTNCOOK_EMAIL"),
            config.optional("KPTNCOOK_PASSWORT"),
        )
    return zustand.konto


def kptncook_eingerichtet() -> bool:
    return bool(config.optional("KPTNCOOK_EMAIL") and config.optional("KPTNCOOK_PASSWORT"))


async def abgleich(app: web.Application, namen: dict[str, str]) -> list[dict[str, Any]]:
    """Sagt zu fremden Rezepten, ob sie schon in Tandoor liegen."""
    zustand = app[ZUSTAND]
    async with zustand.uebernahme:
        # In Tandoor gelöschte Rezepte lassen sich wieder holen.
        vorhanden = await tandoor(app[SITZUNG]).alle_namen()
        da = {
            k: i for k, i in kptncook.lies_merkliste(zustand.uebernommen).items() if i in vorhanden
        }
        zustand.uebernommen.write_text(json.dumps(da), encoding="utf-8")
    namen_da = {n.casefold() for n in vorhanden.values()}
    liste = [
        {
            "id": k,
            "name": n,
            "tandoor_id": da.get(k),
            "gleicher_name": k not in da and n.casefold() in namen_da,
        }
        for k, n in namen.items()
    ]
    return sorted(liste, key=lambda x: x["name"].casefold())


async def kptncook_auswahl(
    app: web.Application, rezepte: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Merkt sich die Rezepte zum Übernehmen."""
    neu = {kptncook.rezept_kennung(r): r for r in rezepte}
    app[ZUSTAND].favoriten |= neu
    return await abgleich(app, {k: kptncook.name(r) for k, r in neu.items()})


async def kptncook_liste(request: web.Request) -> web.Response:
    if not kptncook_eingerichtet():
        return web.json_response({"konto": False, "rezepte": []})
    favoriten = await kptncook_konto(request.app).favoriten()
    return web.json_response(
        {"konto": True, "rezepte": await kptncook_auswahl(request.app, favoriten)}
    )


async def kptncook_links(request: web.Request) -> web.Response:
    links = kptncook.finde_links(str((await json_daten(request)).get("text") or "")[:40_000])
    if not links:
        raise TM7Fehler("Darin steht kein Link von KptnCook.")
    if len(links) > 100:
        raise TM7Fehler("Bitte höchstens 100 Links auf einmal.")
    gleichzeitig = asyncio.Semaphore(5)

    async def loese(link: str) -> dict[str, str] | None:
        async with gleichzeitig:
            return await kptncook.kennung_zu_link(link)

    kennungen = [k for k in await asyncio.gather(*map(loese, links)) if k]
    rezepte = await kptncook_konto(request.app).suche(kennungen) if kennungen else []
    return web.json_response(
        {
            "rezepte": await kptncook_auswahl(request.app, rezepte),
            "links": len(links),
        }
    )


async def lies_kptncook(app: web.Application, eintrag: Eintrag) -> None:
    """Ein einzelner Link: KptnCook liefert das Rezept fertig, die KI muss nichts lesen."""
    kennung = await kptncook.kennung_zu_link(eintrag.link)
    rezepte = await kptncook_konto(app).suche([kennung]) if kennung else []
    if not rezepte:
        raise TM7Fehler(
            "KptnCook liefert zu diesem Link kein Rezept. Geteilte Links können ablaufen. Teile "
            "das Rezept noch einmal oder lade Screenshots hoch."
        )
    eintrag.rezept = kptncook.uebersetze(rezepte[0])
    eintrag.text = kptncook.als_text(eintrag.rezept)
    eintrag.bildadresse = kptncook.bildadresse(rezepte[0])
    eintrag.kptncook_id = kptncook.rezept_kennung(rezepte[0])
    eintrag.warnungen, eintrag.fehler = [], None


def favorit_aus(request: web.Request) -> tuple[str, dict[str, Any]]:
    kennung = request.match_info["id"]
    rezept = request.app[ZUSTAND].favoriten.get(kennung)
    if rezept is None:
        raise TM7Fehler("Bitte die Rezepte aus KptnCook neu laden.")
    return kennung, rezept


async def kptncook_bild(request: web.Request) -> web.StreamResponse:
    zustand = request.app[ZUSTAND]
    kennung, rezept = favorit_aus(request)
    pfad = zustand.bilder / f"k{kennung}.jpg"
    if not pfad.is_file():
        adresse = kptncook.bildadresse(rezept)
        if adresse is None:
            raise web.HTTPNotFound
        try:
            async with zustand.bildlader:
                bild = await asyncio.to_thread(als_jpeg, await lade_bild(adresse), VORSCHAUKANTE)
        except TM7Fehler as e:
            _LOG.info("Kein Bild zu KptnCook-Rezept %s.", kennung)
            raise web.HTTPNotFound from e
        zustand.bilder.mkdir(exist_ok=True)
        pfad.write_bytes(bild)
    return web.FileResponse(pfad, headers={"Cache-Control": "private, max-age=86400"})


async def kptncook_uebernehmen(request: web.Request) -> web.Response:
    kennung, rezept = favorit_aus(request)
    nummer, hinweis = await uebernimm(
        request.app,
        kptncook.uebersetze(rezept),
        kptncook.link(rezept),
        kptncook.bildadresse(rezept),
        kennung,
    )
    return web.json_response({"id": nummer, "hinweis": "ohne Bild" if hinweis else None})


async def hole_original(kennung: str) -> tuple[dict[str, Any], list[str]]:
    async with aclosing(lies_zubereitungen([kennung], *cookidoo_zugang())) as funde:
        _, fund = await anext(funde)
    if isinstance(fund, TM7Fehler):
        raise fund
    return fund


async def lies_cookidoo(app: web.Application, eintrag: Eintrag) -> None:
    """Ein einzelnes Original: erst ansehen, dann speichern."""
    kennung = ORIGINAL_LINK.match(eintrag.link)[1]
    rezept, schritte = await hole_original(kennung)
    eintrag.rezept, eintrag.warnungen = await klassisch.schreibe_um(
        ki(app[SITZUNG]), rezept, schritte
    )
    eintrag.text = "\n".join([rezept["name"], *lese_rezept(rezept).zutaten, *schritte])
    eintrag.bildadresse = rezept["image"]
    eintrag.cookidoo_id = kennung
    eintrag.tm7_text = klassisch.tm7_text(rezept["link"], schritte)
    eintrag.fehler = None


async def ansicht(request: web.Request) -> web.Response:
    """Das ganze Rezept zum Lesen, so wie es in Tandoor oder Cookidoo steht."""
    app, nummer = request.app, kennung(request.match_info["id"])
    hinweis = None
    if isinstance(nummer, int):
        daten = await tandoor(app[SITZUNG]).daten(nummer)
        schritte, quelle, link = None, "Tandoor", daten.get("source_url") or None
    else:
        gemerkt = lies_gemerkte(app)
        daten, quelle = gemerkt.get(nummer), "Cookidoo"
        schritte = (daten or {}).get("zubereitung")
        if schritte is None:
            try:
                neu, schritte = await hole_original(nummer)
                if daten:
                    # Zwischendurch kann die Liste gewachsen sein.
                    alle = lies_gemerkte(app) | {nummer: neu | {"zubereitung": schritte}}
                    app[ZUSTAND].originale.write_text(json.dumps(alle), encoding="utf-8")
                daten = neu
            except TM7Fehler as e:
                if daten is None:
                    raise
                schritte, hinweis = [], f"Die Schritte fehlen gerade. {e}"
        link = daten["link"]
    try:
        gelesen = lese_rezept(daten)
        zutaten, texte = gelesen.zutaten, gelesen.schritte
    except TM7Fehler as e:
        zutaten, texte, hinweis = [], [], str(e)
    in_tandoor = kptncook.lies_merkliste(app[ZUSTAND].uebernommen).get(str(nummer))
    return web.json_response(
        {
            "name": daten["name"],
            "quelle": quelle,
            "beschreibung": daten.get("description") or "",
            "portionen": portionen_von(daten),
            "einheit": daten.get("servings_text") or "",
            "arbeit": daten.get("working_time") or 0,
            "warten": daten.get("waiting_time") or 0,
            "zutaten": zutaten,
            "schritte": texte if schritte is None else schritte,
            "link": link,
            "bild": bool(daten.get("image")),
            "tandoor_id": in_tandoor,
            "hinweis": hinweis,
        }
    )


async def cookidoo_merkliste(request: web.Request) -> web.Response:
    app = request.app
    bekannt = lies_gemerkte(app)
    nummern, neu = await lies_originale("merkliste", bekannt, MAX_ORIGINALE, *cookidoo_zugang())
    if neu:
        bekannt = lies_gemerkte(app) | neu
        app[ZUSTAND].originale.write_text(json.dumps(bekannt), encoding="utf-8")
    namen = {n: bekannt[n]["name"] for n in nummern if n in bekannt}
    return web.json_response(
        {"rezepte": await abgleich(app, namen), "fehlen": len(nummern) - len(namen)}
    )


async def cookidoo_holen(request: web.Request) -> web.Response:
    """Holt Originale im Hintergrund nach Tandoor. Bei vielen Rezepten dauert das Minuten."""
    app, zustand = request.app, request.app[ZUSTAND]
    kennungen = (await json_daten(request)).get("ids")
    if not isinstance(kennungen, list) or not all(
        isinstance(k, str) and ORIGINAL.fullmatch(k) for k in kennungen
    ):
        raise TM7Fehler("Ungültige Anfrage.")
    kennungen = list(dict.fromkeys(kennungen))[:MAX_ORIGINALE]
    if not kennungen:
        raise TM7Fehler("Bitte mindestens ein Rezept auswählen.")
    if zustand.uebertragung and zustand.uebertragung.aufgabe:
        raise TM7Fehler("Es werden gerade schon Rezepte geholt.")
    frage, zugang = ki(app[SITZUNG]), cookidoo_zugang()
    stand = Uebertragung(gesamt=len(kennungen))
    gemerkt = lies_gemerkte(app)

    async def hole(kennung: str, fund: Any) -> None:
        name = (gemerkt.get(kennung) or {}).get("name", kennung)
        try:
            if isinstance(fund, TM7Fehler):
                raise fund
            rezept, schritte = fund
            fertig, warnungen = await klassisch.schreibe_um(frage, rezept, schritte)
            _, hinweis = await uebernimm(
                app,
                fertig,
                rezept["link"],
                rezept["image"],
                kennung,
                klassisch.tm7_text(rezept["link"], schritte),
            )
            stand.geholt += 1
            if hinweis or warnungen:
                stand.hinweise.append(f"{name}: {' '.join([*warnungen, hinweis or '']).strip()}")
        except TM7Fehler as e:
            stand.fehler.append(f"{name}: {e}")
        stand.fertig += 1

    async def arbeite() -> None:
        try:
            async with aclosing(lies_zubereitungen(kennungen, *zugang)) as funde:
                async for kennung, fund in funde:
                    await hole(kennung, fund)
        except TM7Fehler as e:
            stand.fehler.append(str(e))
        except Exception:  # noqa: BLE001 - läuft im Hintergrund, sonst sieht es niemand
            _LOG.exception("Holen aus Cookidoo fehlgeschlagen")
            stand.fehler.append("Unerwarteter Fehler. Einzelheiten stehen im Protokoll.")
        finally:
            stand.aufgabe = None

    zustand.uebertragung = stand
    stand.aufgabe = asyncio.create_task(arbeite())
    return web.json_response({"laeuft": True})


async def cookidoo_stand(request: web.Request) -> web.Response:
    s = request.app[ZUSTAND].uebertragung
    if s is None:
        return web.json_response({"laeuft": False, "gesamt": 0})
    return web.json_response(
        {
            "laeuft": s.aufgabe is not None,
            "gesamt": s.gesamt,
            "fertig": s.fertig,
            "geholt": s.geholt,
            "fehler": s.fehler,
            "hinweise": s.hinweise,
        }
    )


async def anmeldung(request: web.Request) -> web.Response:
    zeilen = []
    try:
        darf = await tandoor(request.app[SITZUNG]).darf_schreiben()
        zeilen.append(
            "Tandoor: in Ordnung."
            if darf
            else "Tandoor: Der Token gilt nicht oder darf nur lesen. Zum Speichern neuer Rezepte "
            "braucht er Lese- und Schreibrechte."
        )
    except TM7Fehler as e:
        zeilen.append(f"Tandoor: {e}")
    try:
        await teste_anmeldung(*cookidoo_zugang())
        zeilen.append("Cookidoo: in Ordnung.")
    except TM7Fehler as e:
        zeilen.append(str(e))
    if kptncook_eingerichtet():
        try:
            await kptncook_konto(request.app).melde_an()
            zeilen.append("KptnCook: in Ordnung.")
        except TM7Fehler as e:
            zeilen.append(str(e))
    return web.json_response({"text": " ".join(zeilen)})


async def _dienste(app: web.Application):
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as session:
        app[SITZUNG] = session

        async def annehmen(link: str) -> None:
            try:
                nimm_link(app, link, melden=True)
            except TM7Fehler as e:
                _LOG.warning("Geteilter Link nicht angenommen: %s", e)

        ohr = asyncio.create_task(teilen.horche(session, annehmen))
        sensor = asyncio.create_task(pflege_sensor(app))
        bilder = asyncio.create_task(ergaenze_bilder(app))
        yield
        aufgaben = [
            ohr,
            sensor,
            bilder,
            *app[ZUSTAND].laufend.values(),
            *app[ZUSTAND].liest.values(),
        ]
        if app[ZUSTAND].plant:
            aufgaben.append(app[ZUSTAND].plant)
        if app[ZUSTAND].taggt:
            aufgaben.append(app[ZUSTAND].taggt)
        if (u := app[ZUSTAND].uebertragung) and u.aufgabe:
            aufgaben.append(u.aufgabe)
        for aufgabe in aufgaben:
            aufgabe.cancel()
        await asyncio.gather(*aufgaben, return_exceptions=True)


def baue_app(ordner: Path, erlaubt: set[str]) -> web.Application:
    app = web.Application(middlewares=[schutz], client_max_size=20_000_000)
    app[ZUSTAND] = Zustand(ordner, erlaubt)
    app.cleanup_ctx.append(_dienste)
    app.add_routes(
        [
            web.get("/", seite),
            web.get("/api/status", status),
            web.get("/api/suche", suche),
            web.get(r"/api/bild/{id:r?\d+}", vorschaubild),
            web.get(r"/api/ansicht/{id:r?\d+}", ansicht),
            web.get("/api/rezepte", rezepte),
            web.get(r"/api/rezepte/{id:\d+}", rezept),
            web.post(r"/api/rezepte/{id:\d+}/umwandeln", umwandeln),
            web.post(r"/api/rezepte/{id:\d+}/hochladen", hochladen),
            web.post(r"/api/rezepte/{id:\d+}/loeschen", loeschen),
            web.post("/api/anmeldung", anmeldung),
            web.get("/api/eingang", eingang_liste),
            web.post("/api/eingang", eingang_neu),
            web.get(r"/api/eingang/{id:[0-9a-f]{12}}", eingang_eintrag),
            web.post(r"/api/eingang/{id:[0-9a-f]{12}}/korrigieren", eingang_korrigieren),
            web.post(r"/api/eingang/{id:[0-9a-f]{12}}/speichern", eingang_speichern),
            web.post(r"/api/eingang/{id:[0-9a-f]{12}}/loeschen", eingang_loeschen),
            web.get("/api/kptncook", kptncook_liste),
            web.post("/api/kptncook/links", kptncook_links),
            web.get(r"/api/kptncook/{id:[0-9a-fA-F]{24}}/bild", kptncook_bild),
            web.post(r"/api/kptncook/{id:[0-9a-fA-F]{24}}/uebernehmen", kptncook_uebernehmen),
            web.get("/api/plan", plan),
            web.post("/api/plan", plan_neu),
            web.post("/api/plan/tauschen", plan_tauschen),
            web.post("/api/plan/tag", plan_tag),
            web.post("/api/plan/verschieben", plan_verschieben),
            web.post("/api/plan/entfernen", plan_entfernen),
            web.get("/api/plan/rezepte", plan_rezepte),
            web.get("/api/schlagwoerter", schlagwoerter),
            web.get("/api/tags", tags_stand),
            web.post("/api/tags/liste", tags_liste),
            web.post("/api/tags/vorschlagen", tags_vorschlagen),
            web.post("/api/tags/eintragen", tags_eintragen),
            web.get("/api/cookidoo/listen", cookidoo_listen),
            web.get("/api/cookidoo/merkliste", cookidoo_merkliste),
            web.get("/api/cookidoo/holen", cookidoo_stand),
            web.post("/api/cookidoo/holen", cookidoo_holen),
            web.get("/api/vorrat", vorrat),
            web.post("/api/vorrat", vorrat),
            web.post("/api/einkauf", einkauf),
            web.get("/api/einkauf/listen", listen),
            web.post("/api/einkauf/senden", einkauf_senden),
            web.get("/api/einkauf/stand", einkauf_stand),
            web.post("/api/einkauf/entfernen", einkauf_entfernen),
        ]
    )
    return app


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    daten = Path(os.environ.get("TM7_DATEN", "/data"))
    config.lade_app_optionen(daten / "options.json")
    ordner = daten / "rezepte"
    ordner.mkdir(parents=True, exist_ok=True)
    web.run_app(baue_app(ordner, {INGRESS}), port=8099, access_log=None, print=lambda *_: None)
