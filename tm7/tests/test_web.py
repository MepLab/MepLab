import asyncio
import json

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from beispiele import TANDOOR, ki_antwort

from tm7 import config
from tm7 import web as tm7_web
from tm7.dienste import lade

KOPF = {"X-TM7": "1"}


@pytest.fixture
def aufrufe(monkeypatch):
    liste = []

    async def anlegen(datei, *_zugang):
        await asyncio.sleep(0.05)
        liste.append(("neu", datei.original.name))
        return f"c{len(liste)}"

    async def aktualisiere(datei, *_zugang):
        liste.append(("aktualisiert", datei.cookidoo_id))
        return datei.cookidoo_id

    monkeypatch.setattr(tm7_web, "lege_an", anlegen)
    monkeypatch.setattr(tm7_web, "aktualisiere", aktualisiere)
    return liste


def starte(ablauf, ordner, monkeypatch, antwort=None, erlaubt="127.0.0.1"):
    """Startet die App gegen lokale Nachbauten von Tandoor und KI."""
    gesendet = []

    async def ki(request):
        gesendet.append((await request.json())["messages"])
        inhalt = json.dumps(antwort or ki_antwort())
        return web.json_response({"choices": [{"message": {"content": inhalt}}]})

    async def lauf():
        dienste = web.Application()
        dienste.router.add_get(
            "/api/recipe/",
            lambda _: _json({"results": [{"id": 42, "name": "Kürbissuppe"}]}),
        )
        dienste.router.add_get("/api/recipe/42/", lambda _: _json(TANDOOR))
        dienste.router.add_patch("/api/recipe/42/", lambda _: _json({}))
        dienste.router.add_post("/v1/chat/completions", ki)
        async with TestServer(dienste) as server:
            url = str(server.make_url("")).rstrip("/")
            for name, wert in {
                "TANDOOR_URL": url,
                "TANDOOR_TOKEN": "t",
                "KI_URL": f"{url}/v1",
                "KI_MODELL": "m",
                "COOKIDOO_EMAIL": "a@example.com",
                "COOKIDOO_PASSWORT": "geheim",
            }.items():
                monkeypatch.setenv(name, wert)
            async with TestClient(TestServer(tm7_web.baue_app(ordner, {erlaubt}))) as client:
                await ablauf(client)

    asyncio.run(lauf())
    return gesendet


async def _json(daten):
    return web.json_response(daten)


async def wandle(client, wunsch=""):
    r = await client.post("/api/rezepte/42/umwandeln", json={"wunsch": wunsch}, headers=KOPF)
    assert r.status == 200
    for _ in range(100):
        daten = await (await client.get("/api/rezepte/42")).json()
        if not daten["laeuft"]:
            return daten
        await asyncio.sleep(0.02)
    raise AssertionError("Umwandlung endet nicht")


def test_ganzer_ablauf(tmp_path, monkeypatch, aufrufe):
    async def ablauf(client):
        assert (await (await client.get("/api/status")).json()) == {"fehlt": []}
        treffer = await (await client.get("/api/suche?text=suppe")).json()
        assert treffer == [{"id": 42, "name": "Kürbissuppe"}]
        rezept = (await wandle(client))["rezept"]
        assert rezept["fehler"] == []
        assert rezept["schritte"][0]["einstellung"] == "5 Sek./Stufe 5"

        url = "/api/rezepte/42/hochladen"
        doppelt = await asyncio.gather(
            *(client.post(url, json={"neu": False}, headers=KOPF) for _ in range(2))
        )
        assert sorted(r.status for r in doppelt) == [200, 400]
        assert aufrufe == [("neu", "Kürbissuppe")]

        # Nach dem Überarbeiten wird das vorhandene Rezept geändert, nicht verdoppelt.
        assert (await wandle(client, "Mit Ingwer"))["rezept"]["cookidoo"]
        assert (await client.post(url, json={}, headers=KOPF)).status == 200
        assert aufrufe[-1] == ("aktualisiert", "c1")
        assert (await client.post("/api/rezepte/42/loeschen", json={}, headers=KOPF)).status == 200
        assert await (await client.get("/api/rezepte")).json() == []

    gesendet = starte(ablauf, tmp_path, monkeypatch)
    assert "Mit Ingwer" in gesendet[-1][-1]["content"]
    assert gesendet[-1][-2]["role"] == "assistant"


def test_fehlerhaftes_rezept_wird_nicht_gesendet(tmp_path, monkeypatch, aufrufe):
    schlecht = ki_antwort()
    schlecht["schritte"][1]["einstellung"]["stufe"] = "9"

    async def ablauf(client):
        assert (await wandle(client))["rezept"]["fehler"]
        r = await client.post("/api/rezepte/42/hochladen", json={}, headers=KOPF)
        assert r.status == 400 and "Fehler" in (await r.json())["fehler"]

    starte(ablauf, tmp_path, monkeypatch, antwort=schlecht)
    assert aufrufe == []
    assert lade(tmp_path / "42.json").cookidoo_id is None


def test_nur_ueber_home_assistant(tmp_path, monkeypatch):
    async def fremd(client):
        assert (await client.get("/")).status == 403

    starte(fremd, tmp_path, monkeypatch, erlaubt="172.30.32.2")

    async def ohne_kopf(client):
        assert (await client.get("/")).status == 200
        assert (await client.post("/api/rezepte/42/hochladen", json={})).status == 403

    starte(ohne_kopf, tmp_path, monkeypatch)


def test_fehlende_einstellungen(tmp_path, monkeypatch):
    async def ablauf(client):
        monkeypatch.delenv("TANDOOR_URL")
        assert (await (await client.get("/api/status")).json())["fehlt"] == ["Tandoor-Adresse"]
        r = await client.get("/api/suche")
        assert r.status == 400 and "TANDOOR_URL" in (await r.json())["fehler"]

    starte(ablauf, tmp_path, monkeypatch)


def test_app_optionen(tmp_path, monkeypatch):
    monkeypatch.delenv("KI_MODELL", raising=False)
    datei = tmp_path / "options.json"
    datei.write_text('{"ki_modell": "modell-x", "ki_url": null}', encoding="utf-8")
    monkeypatch.setenv("KI_MODELL", "")
    config.lade_app_optionen(datei)
    assert config.pflicht("KI_MODELL") == "modell-x"
