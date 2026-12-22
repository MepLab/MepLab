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


ABSCHNITTE = ["tools", "yield", "prepTime", "ingredients", "instructions", "hints"]


def lege_an(monkeypatch, antworten: list[int], lesen: int = 200) -> tuple[str | Exception, list]:
    """Spielt Cookidoo nach. antworten: Status der ersten Versuche, danach 200."""
    ablauf = []

    async def antworte(request: web.Request) -> web.Response:
        if request.method != "PATCH":
            ablauf.append(request.method)
        if request.method == "POST":
            return web.json_response({"recipeId": "neu-1"})
        if request.method == "PATCH":
            felder = await request.json()
            ablauf.append(next(iter(felder)))
            einzeln = len(felder) == 1 or set(felder) == {"prepTime", "cookTime", "totalTime"}
            status = antworten.pop(0) if antworten else 200
            return web.Response(status=status if einzeln else 400, text="time must be <= 5")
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
            monkeypatch.setattr(cookidoo, "PAUSE_BEI_ANDRANG", 0)
            try:
                return await cookidoo.lege_an(DATEI, "", "", "de", "de-DE")
            except TM7Fehler as e:
                return e

    return asyncio.run(los()), ablauf


def test_sendet_abschnitte_einzeln(monkeypatch):
    ergebnis, ablauf = lege_an(monkeypatch, [])
    assert ergebnis == "neu-1"
    assert ablauf == ["POST", *ABSCHNITTE, "GET"]


@pytest.mark.parametrize("status", [400, 429])
def test_wartet_bis_cookidoo_bereit_ist(monkeypatch, status):
    ergebnis, ablauf = lege_an(monkeypatch, [status])
    assert ergebnis == "neu-1"
    assert ablauf == ["POST", "tools", *ABSCHNITTE, "GET"]


def test_abgelehnter_abschnitt_wird_genannt_und_aufgeraeumt(monkeypatch):
    ergebnis, ablauf = lege_an(monkeypatch, [200, 200, 200, 200, 400])
    assert "instructions abgelehnt (Fehler 400): time must be <= 5" in str(ergebnis)
    assert "löschen" not in str(ergebnis)
    assert ablauf == ["POST", *ABSCHNITTE[:5], "DELETE"]


def test_gefuelltes_rezept_bleibt_auch_wenn_nachlesen_scheitert(monkeypatch):
    ergebnis, ablauf = lege_an(monkeypatch, [], lesen=500)
    assert ergebnis == "neu-1" and "DELETE" not in ablauf
