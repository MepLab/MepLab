"""Oberfläche der Home-Assistant-App. Erreichbar nur über Ingress."""

import asyncio
import logging
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from typing import Any

import aiohttp
from aiohttp import web

from . import config
from .anzeige import einstellung_text
from .cookidoo import aktualisiere, lege_an, teste_anmeldung
from .dienste import cookidoo_zugang, ki, lade, speichere, tandoor
from .fehler import TM7Fehler
from .ki import wandle_um
from .modell import PLATZHALTER, Rezeptdatei
from .regeln import pruefe

INGRESS = "172.30.32.2"
PFLICHT = {
    "TANDOOR_URL": "Tandoor-Adresse",
    "TANDOOR_TOKEN": "Tandoor-Token",
    "KI_URL": "KI-Adresse",
    "KI_MODELL": "KI-Modell",
    "COOKIDOO_EMAIL": "Cookidoo-E-Mail",
    "COOKIDOO_PASSWORT": "Cookidoo-Passwort",
}
_LOG = logging.getLogger("tm7")


@dataclass
class Zustand:
    ordner: Path
    erlaubt: set[str]
    laufend: dict[int, asyncio.Task[None]] = field(default_factory=dict)
    fehler: dict[int, str] = field(default_factory=dict)
    hochladen: asyncio.Lock = field(default_factory=asyncio.Lock)

    def pfad(self, rezept_id: int) -> Path:
        return self.ordner / f"{rezept_id}.json"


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


async def rezept(request: web.Request) -> web.Response:
    zustand, rezept_id = request.app[ZUSTAND], nummer(request)
    ergebnis: dict[str, Any] = {
        "id": rezept_id,
        "laeuft": rezept_id in zustand.laufend,
        "meldung": zustand.fehler.get(rezept_id),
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
        }
    return web.json_response(ergebnis)


async def umwandeln(request: web.Request) -> web.Response:
    app, rezept_id = request.app, nummer(request)
    zustand = app[ZUSTAND]
    wunsch = str((await json_daten(request)).get("wunsch") or "").strip()[:1000]
    if rezept_id in zustand.laufend:
        raise TM7Fehler("Dieses Rezept wird gerade umgewandelt.")
    quelle, frage = tandoor(app[SITZUNG]), ki(app[SITZUNG])
    pfad = zustand.pfad(rezept_id)

    async def arbeite() -> None:
        try:
            alt = lade(pfad) if pfad.is_file() else None
            original = await quelle.rezept(rezept_id)
            # Ein alter Vorschlag passt nur, solange die Zutatennummern gleich sind.
            passt = alt is not None and alt.original.zutaten == original.zutaten
            vorschlag = await wandle_um(
                original, frage, bisher=alt.vorschlag if passt else None, wunsch=wunsch
            )
            speichere(
                Rezeptdatei(
                    original=original,
                    vorschlag=vorschlag,
                    cookidoo_id=alt.cookidoo_id if alt else None,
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
        if datei.cookidoo_id and not neu:
            await aktualisiere(datei, *zugang)
        else:
            kennung = await lege_an(datei, *zugang)
            # Inzwischen kann neu umgewandelt worden sein: nur die Kennung eintragen.
            datei = lade(pfad) if pfad.is_file() else datei
            datei.cookidoo_id = kennung
            speichere(datei, pfad)
    return web.json_response({"ok": True})


async def loeschen(request: web.Request) -> web.Response:
    if nummer(request) in request.app[ZUSTAND].laufend:
        raise TM7Fehler("Dieses Rezept wird gerade umgewandelt.")
    pfad = request.app[ZUSTAND].pfad(nummer(request))
    pfad.unlink(missing_ok=True)
    pfad.with_suffix(".md").unlink(missing_ok=True)
    return web.json_response({"ok": True})


async def anmeldung(_request: web.Request) -> web.Response:
    await teste_anmeldung(*cookidoo_zugang())
    return web.json_response({"ok": True})


async def _dienste(app: web.Application):
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as session:
        app[SITZUNG] = session
        yield
        aufgaben = list(app[ZUSTAND].laufend.values())
        for aufgabe in aufgaben:
            aufgabe.cancel()
        await asyncio.gather(*aufgaben, return_exceptions=True)


def baue_app(ordner: Path, erlaubt: set[str]) -> web.Application:
    app = web.Application(middlewares=[schutz])
    app[ZUSTAND] = Zustand(ordner, erlaubt)
    app.cleanup_ctx.append(_dienste)
    app.add_routes(
        [
            web.get("/", seite),
            web.get("/api/status", status),
            web.get("/api/suche", suche),
            web.get("/api/rezepte", rezepte),
            web.get(r"/api/rezepte/{id:\d+}", rezept),
            web.post(r"/api/rezepte/{id:\d+}/umwandeln", umwandeln),
            web.post(r"/api/rezepte/{id:\d+}/hochladen", hochladen),
            web.post(r"/api/rezepte/{id:\d+}/loeschen", loeschen),
            web.post("/api/anmeldung", anmeldung),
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
