import asyncio

import pytest
from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer
from beispiele import TANDOOR, ki_antwort
from cookidoo_api import CookidooConfig
from yarl import URL

from tm7 import cookidoo
from tm7.fehler import TM7Fehler
from tm7.modell import Rezeptdatei, Vorschlag
from tm7.tandoor import lese_rezept

DATEI = Rezeptdatei(original=lese_rezept(TANDOOR), vorschlag=Vorschlag.model_validate(ki_antwort()))


def lege_an(monkeypatch, antworten: list[int], lesen: int = 200) -> tuple[str | Exception, list]:
    """Spielt Cookidoo nach. antworten: Status je Versuch, das Rezept zu füllen."""
    ablauf = []

    async def antworte(request: web.Request) -> web.Response:
        ablauf.append(request.method)
        if request.method == "POST":
            return web.json_response({"recipeId": "neu-1"})
        if request.method == "PATCH":
            assert (await request.json())["name"] == DATEI.original.name
            return web.Response(status=antworten.pop(0), text="time must be <= 5")
        if request.method == "GET":
            inhalt = {"name": "x", "recipeIngredient": [], "recipeInstructions": []}
            return web.json_response({"recipeId": "neu-1", "recipeContent": inhalt}, status=lesen)
        return web.Response(status=204)

    async def nichts(*_args):
        return None

    async def los():
        app = web.Application()
        app.router.add_route("*", "/{rest:.*}", antworte)
        async with TestServer(app) as server:

            async def angemeldet(session: ClientSession, *_zugang):
                return cookidoo.CookidooZugang(session, CookidooConfig())

            klasse = cookidoo.CookidooZugang
            monkeypatch.setattr(klasse, "api_endpoint", URL(str(server.make_url("/"))))
            monkeypatch.setattr(klasse, "_ensure_endpoints", nichts)
            monkeypatch.setattr(klasse, "_ensure_token", nichts)
            monkeypatch.setattr(klasse, "_path", lambda _self, _rel: "rezept")
            monkeypatch.setattr(cookidoo, "_angemeldet", angemeldet)
            monkeypatch.setattr(cookidoo, "WARTEZEITEN", (0, 0, 0))
            try:
                return await cookidoo.lege_an(DATEI, "", "", "de", "de-DE")
            except TM7Fehler as e:
                return e

    return asyncio.run(los()), ablauf


@pytest.mark.parametrize("status", [404, 500])
def test_wartet_bis_cookidoo_bereit_ist(monkeypatch, status):
    ergebnis, ablauf = lege_an(monkeypatch, [status, 200])
    assert ergebnis == "neu-1"
    assert ablauf == ["POST", "PATCH", "PATCH", "GET"]


def test_abgelehntes_rezept_wird_aufgeraeumt_und_begruendet(monkeypatch):
    ergebnis, ablauf = lege_an(monkeypatch, [400])
    assert "400" in str(ergebnis) and "time must be <= 5" in str(ergebnis)
    assert "löschen" not in str(ergebnis)
    assert ablauf == ["POST", "PATCH", "DELETE"]


def test_gefuelltes_rezept_bleibt_auch_wenn_nachlesen_scheitert(monkeypatch):
    ergebnis, ablauf = lege_an(monkeypatch, [200], lesen=500)
    assert ergebnis == "neu-1" and "DELETE" not in ablauf
