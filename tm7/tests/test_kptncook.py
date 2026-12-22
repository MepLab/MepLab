import asyncio

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from tm7 import kptncook
from tm7 import web as tm7_web
from tm7.fehler import TM7Fehler

KOPF = {"X-TM7": "1"}
A, B = "a" * 24, "b" * 24


def favorit(kennung=A, titel="Ofengemüse"):
    return {
        "_id": {"$oid": kennung},
        "uid": "abc12345",
        "localizedTitle": {"en": "Veggies", "de": titel},
        "authorComment": {"de": "Schnell gemacht."},
        "preparationTime": 20,
        "cookingTime": None,
        "imageList": [
            {"type": "favorite", "url": "https://images.kptncook.com/klein.jpg"},
            {"type": "cover", "url": "http://images.kptncook.com/gross.jpg"},
        ],
        "ingredients": [
            {
                "quantity": 150.0,
                "measure": "g",
                "ingredient": {
                    "typ": "regular",
                    "localizedTitle": {"de": "Karotte"},
                    "uncountableTitle": {"de": "Karotten"},
                },
            },
            {
                "quantity": None,
                "ingredient": {
                    "typ": "basic",
                    "localizedTitle": {"singular": {"de": "Salz"}, "plural": {"de": "Salz"}},
                },
            },
        ],
        "steps": [
            {"title": {"de": "Alles schneiden."}},
            {
                "title": {"de": "Im Ofen <timer> backen, dann <timer>. Fertig."},
                "timers": [{"minOrExact": 20, "max": 25}, {"minOrExact": 5}],
            },
        ],
    }


def test_uebersetzung():
    r = kptncook.uebersetze(favorit())
    assert (r.name, r.portionen, r.arbeitszeit_min) == ("Ofengemüse", 2, 20)
    assert [(z.menge, z.einheit, z.name) for z in r.zutaten] == [
        (300, "g", "Karotten"),
        (None, "", "Salz"),
    ]
    assert r.schritte[1] == "Im Ofen 20 bis 25 Min. backen, dann 5 Min. Fertig."
    assert kptncook.uebersetze(favorit() | {"fixedPortionCount": 12}).zutaten[0].menge == 1800
    with pytest.raises(TM7Fehler):
        kptncook.uebersetze(favorit() | {"steps": []})


def test_bild_nur_von_kptncook():
    adresse = kptncook.bildadresse(favorit())
    assert adresse.startswith("https://images.kptncook.com/gross.jpg?kptnkey=")
    fremd = {"imageList": [{"type": "cover", "url": "https://example.com/x.jpg"}]}
    assert kptncook.bildadresse(fremd) is None


def test_kennungen():
    daten = {"data": {"favorites": [A, {"recipeId": {"$oid": B}}, A, {"uid": "abc12345"}]}}
    assert kptncook.finde_kennungen(daten) == [
        {"identifier": A},
        {"identifier": B},
        {"uid": "abc12345"},
    ]
    assert kptncook.finde_kennungen({"favorites": []}) == []
    for unklar in ({}, {"favorites": [{"neu": 1}]}):
        with pytest.raises(TM7Fehler):
            kptncook.finde_kennungen(unklar)


def test_favoriten_holen(tmp_path, monkeypatch):
    angelegt, bilder, anmeldungen = {}, [], []
    gueltig = {"token": ""}

    async def login(r):
        daten = await r.json()
        if daten != {"email": "a@example.com", "password": "geheim"}:
            return web.json_response({}, status=401)
        anmeldungen.append(r.headers["kptnkey"])
        gueltig["token"] = f"t{len(anmeldungen)}"
        return web.json_response({"accessToken": gueltig["token"]})

    async def favoriten(r):
        if r.headers.get("Token") != gueltig["token"]:
            return web.json_response({}, status=401)
        return web.json_response({"favorites": [{"identifier": A}, {"identifier": B}]})

    async def suchen(r):
        assert await r.json() == [{"identifier": A}, {"identifier": B}]
        return web.json_response([favorit(A), favorit(B, "Kürbissuppe")])

    async def liste(_):
        rezepte = [{"id": i, "name": d["name"]} for i, d in angelegt.items()]
        return web.json_response({"results": [{"id": 1, "name": "Kürbissuppe"}, *rezepte]})

    async def anlegen(r):
        await asyncio.sleep(0.02)
        angelegt[100 + len(angelegt)] = await r.json()
        return web.json_response({"id": 99 + len(angelegt)})

    async def bild(r):
        bilder.append(r.match_info["id"])
        return web.json_response({})

    async def lade_bild(adresse):
        assert "gross.jpg" in adresse
        return b"x"

    monkeypatch.setattr(tm7_web, "lade_bild", lade_bild)
    monkeypatch.setattr(tm7_web, "als_jpeg", lambda b, *_: b)

    async def lauf():
        dienste = web.Application()
        dienste.router.add_post("/auth/login", login)
        dienste.router.add_get("/accounts/me/favorites", favoriten)
        dienste.router.add_post("/recipes/search", suchen)
        dienste.router.add_get("/api/recipe/", liste)
        dienste.router.add_post("/api/recipe/", anlegen)
        dienste.router.add_put("/api/recipe/{id}/image/", bild)
        async with TestServer(dienste) as server:
            url = str(server.make_url("")).rstrip("/")
            for n, w in {"TANDOOR_URL": url, "TANDOOR_TOKEN": "t", "KPTNCOOK_URL": url}.items():
                monkeypatch.setenv(n, w)
            app = tm7_web.baue_app(tmp_path / "rezepte", {"127.0.0.1"})
            async with TestClient(TestServer(app)) as c:
                monkeypatch.delenv("KPTNCOOK_EMAIL", raising=False)
                r = await c.get("/api/kptncook")
                assert r.status == 400 and "Konfiguration" in (await r.json())["fehler"]

                monkeypatch.setenv("KPTNCOOK_EMAIL", "a@example.com")
                monkeypatch.setenv("KPTNCOOK_PASSWORT", "geheim")
                suppe, gemuese = await (await c.get("/api/kptncook")).json()
                assert suppe["gleicher_name"] and suppe["tandoor_id"] is None
                assert gemuese == {
                    "id": A,
                    "name": "Ofengemüse",
                    "tandoor_id": None,
                    "gleicher_name": False,
                }
                assert (await c.get(f"/api/kptncook/{A}/bild")).status == 200

                # Doppelt getippt entsteht trotzdem nur ein Rezept.
                pfad = f"/api/kptncook/{A}/uebernehmen"
                antworten = await asyncio.gather(
                    *(c.post(pfad, json={}, headers=KOPF) for _ in range(2))
                )
                assert [(await r.json())["id"] for r in antworten] == [100, 100]
                assert len(angelegt) == 1 and bilder == ["100"]
                assert angelegt[100]["source_url"] == "https://share.kptncook.com/abc12345"

                # Der Zugang läuft ab, die App meldet sich selbst neu an.
                gueltig["token"] = "abgelaufen"
                _, gemuese = await (await c.get("/api/kptncook")).json()
                assert gemuese["tandoor_id"] == 100 and len(anmeldungen) == 2

                # In Tandoor gelöscht: wieder zu haben.
                angelegt.clear()
                _, gemuese = await (await c.get("/api/kptncook")).json()
                assert gemuese["tandoor_id"] is None

    (tmp_path / "rezepte").mkdir()
    asyncio.run(lauf())


def test_falsches_passwort(monkeypatch):
    async def lauf():
        dienste = web.Application()

        async def nein(_):
            return web.json_response({}, status=401)

        dienste.router.add_post("/auth/login", nein)
        async with TestServer(dienste) as server, TestClient(server) as c:
            monkeypatch.setenv("KPTNCOOK_URL", str(server.make_url("")).rstrip("/"))
            with pytest.raises(TM7Fehler, match="E-Mail oder Passwort"):
                await kptncook.KptnCook(c.session, "a", "b").favoriten()

    asyncio.run(lauf())
