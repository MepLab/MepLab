"""Cookidoo-Originale nach Tandoor holen. Alle Rezepttexte hier sind erfunden."""

import asyncio
import copy
import json

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from test_plan import COOKIDOO

from tm7 import klassisch, kptncook
from tm7 import web as tm7_web
from tm7.cookidoo import klartext, wie_tandoor, zubereitung
from tm7.fehler import TM7Fehler

KOPF = {"X-TM7": "1"}
LINK = "https://cookidoo.de/recipes/recipe/de-DE/r7"
DATEN = {
    **COOKIDOO,
    "recipeStepGroups": [
        {
            "title": "Soße",
            "recipeSteps": [
                {
                    "title": "1",
                    "formattedText": "Möhren <b>5 Sek./Stufe 5</b> zerkleinern &amp; umfüllen.",
                },
                {
                    "title": "2",
                    "formattedText": "Alles <nobr>10 Min./100°C/\ue003/Stufe 1</nobr> garen und \ue0ff /Kurz \ue01e .",
                },
            ],
        }
    ],
}
REZEPT, SCHRITTE = wie_tandoor(DATEN, LINK), zubereitung(DATEN)


def antwort(*schritte):
    return json.dumps({"schritte": schritte})


def test_schritte_als_text():
    assert SCHRITTE == [
        "Soße: Möhren 5 Sek./Stufe 5 zerkleinern & umfüllen.",
        "Alles 10 Min./100°C/Linkslauf/Stufe 1 garen und/Kurz.",
    ]
    assert klartext("<p>Eins</p><p>zwei<br/>drei</p>") == "Eins zwei drei"
    assert zubereitung(COOKIDOO) == []


def test_umschreiben_ohne_geraet():
    fragen = []
    antworten = [antwort("Im Mixtopf garen."), antwort("Möhren reiben.", "Im Topf garen.")]

    async def frage(nachrichten):
        fragen.append(copy.deepcopy(nachrichten))
        return antworten[len(fragen) - 1]

    rezept, warnungen = asyncio.run(klassisch.schreibe_um(frage, REZEPT, SCHRITTE))
    assert len(fragen) == 2 and warnungen == []
    assert rezept.schritte == ["Möhren reiben.", "Im Topf garen."]
    # Mengen kommen aus Cookidoo, nicht von der KI.
    assert [(z.menge, z.einheit, z.name) for z in rezept.zutaten] == [
        (200, "g", "Möhren"),
        (2, "", "Knoblauchzehen"),
        (None, "", "Salz"),
    ]
    assert (rezept.portionen, rezept.arbeitszeit_min, rezept.wartezeit_min) == (4, 10, 25)

    # Spülwasser fällt weg, andere Zutaten nie.
    wasser = {"food": {"name": "Wasser"}, "unit": {"name": "g"}, "amount": 1000.0, "note": ""}
    schritt = REZEPT["steps"][0]
    nass = {**REZEPT, "steps": [{**schritt, "ingredients": [wasser, *schritt["ingredients"]]}]}

    async def spuelt(_):
        return json.dumps({"schritte": ["Garen."], "nur_zum_spuelen": [1, 2]})

    rezept, _ = asyncio.run(klassisch.schreibe_um(spuelt, nass, SCHRITTE))
    assert [z.name for z in rezept.zutaten] == ["Möhren", "Knoblauchzehen", "Salz"]

    async def stur(_):
        return antwort("Im Mixtopf garen.")

    assert asyncio.run(klassisch.schreibe_um(stur, REZEPT, SCHRITTE))[1]

    async def unsinn(_):
        return "nein"

    with pytest.raises(TM7Fehler):
        asyncio.run(klassisch.schreibe_um(unsinn, REZEPT, SCHRITTE))


def test_holen_und_ansehen(tmp_path, monkeypatch):
    angelegt, tm7_schritte = {}, []

    async def liste(_):
        rezepte = [{"id": i, "name": d["name"]} for i, d in angelegt.items()]
        return web.json_response({"results": rezepte})

    async def anlegen(r):
        nummer = 50 + len(angelegt)
        angelegt[nummer] = {**await r.json(), "id": nummer}
        return web.json_response({"id": nummer})

    async def eins(r):
        daten = angelegt.get(int(r.match_info["id"]))
        if daten is None:
            return web.json_response({}, status=404)
        return web.json_response(
            {**daten, "steps": [{**s, "id": i} for i, s in enumerate(daten["steps"])]}
        )

    async def aendern(r):
        tm7_schritte.append((await r.json())["steps"][-1])
        return web.json_response({})

    async def ki(_):
        return web.json_response(
            {"choices": [{"message": {"content": antwort("Möhren reiben.", "Im Topf garen.")}}]}
        )

    async def lies_originale(_liste, bekannt, *_):
        return ["r7", "r8"], {k: w for k, w in {"r7": REZEPT}.items() if k not in bekannt}

    gelesen = []

    async def lies_zubereitungen(kennungen, *_):
        for k in kennungen:
            gelesen.append(k)
            yield k, (REZEPT, SCHRITTE) if k == "r7" else TM7Fehler("weg")

    monkeypatch.setattr(tm7_web, "lies_originale", lies_originale)
    monkeypatch.setattr(tm7_web, "lies_zubereitungen", lies_zubereitungen)

    async def lauf():
        dienste = web.Application()
        dienste.router.add_get("/api/recipe/", liste)
        dienste.router.add_post("/api/recipe/", anlegen)
        dienste.router.add_get("/api/recipe/{id}/", eins)
        dienste.router.add_patch("/api/recipe/{id}/", aendern)
        dienste.router.add_post("/v1/chat/completions", ki)
        async with TestServer(dienste) as server:
            url = str(server.make_url("")).rstrip("/")
            for n, w in {
                "TANDOOR_URL": url,
                "TANDOOR_TOKEN": "t",
                "KI_URL": f"{url}/v1",
                "KI_MODELL": "m",
                "COOKIDOO_EMAIL": "a@example.com",
                "COOKIDOO_PASSWORT": "geheim",
            }.items():
                monkeypatch.setenv(n, w)
            app = tm7_web.baue_app(tmp_path / "rezepte", {"127.0.0.1"})
            async with TestClient(TestServer(app)) as c:

                async def hole(pfad):
                    return await (await c.get(pfad)).json()

                async def sende(pfad, daten):
                    r = await c.post(pfad, json=daten, headers=KOPF)
                    return r.status, await r.json()

                d = await hole("/api/cookidoo/merkliste")
                assert d["fehlen"] == 1
                assert [(r["id"], r["tandoor_id"]) for r in d["rezepte"]] == [("r7", None)]

                # Das Original lässt sich ganz ansehen und wird dafür nur einmal gelesen.
                for _ in range(2):
                    r = await hole("/api/ansicht/r7")
                assert r["schritte"] == SCHRITTE and r["link"] == LINK and len(r["zutaten"]) == 3
                assert gelesen == ["r7"]

                assert (await sende("/api/cookidoo/holen", {"ids": ["42"]}))[0] == 400
                for _ in range(2):  # Ein zweites Mal legt nichts doppelt an.
                    assert (await sende("/api/cookidoo/holen", {"ids": ["r7", "r8"]}))[0] == 200
                    while (stand := await hole("/api/cookidoo/holen"))["laeuft"]:
                        await asyncio.sleep(0.02)
                    assert (stand["fertig"], stand["geholt"]) == (2, 1)
                    assert stand["fehler"] == ["r8: weg"]
                assert len(angelegt) == 1 and angelegt[50]["source_url"] == LINK
                assert tm7_schritte[0]["name"] == "TM7-Fassung"
                assert "Stufe 5" in tm7_schritte[0]["instruction"]
                assert (await hole("/api/cookidoo/merkliste"))["rezepte"][0]["tandoor_id"] == 50

                r = await hole("/api/ansicht/50")
                assert r["schritte"] == ["Möhren reiben.", "Im Topf garen."]
                assert r["quelle"] == "Tandoor" and r["zutaten"][0] == "200 g Möhren"
                assert (await hole("/api/rezepte/50"))["original"] == LINK

                # In der Liste steht es nur einmal, auch wenn es in Tandoor anders heißt.
                assert [(r["id"], r["original"]) for r in await hole("/api/plan/rezepte")] == [
                    (50, "r7")
                ]
                angelegt[50]["name"] = "Unsere Bolo"
                assert [r["id"] for r in await hole("/api/plan/rezepte?text=linsen")] == [50]

                # Der Weg über einen eingefügten Link: ansehen, speichern, keine KI-Fassung.
                angelegt.clear()
                assert [r["id"] for r in await hole("/api/plan/rezepte")] == ["r7"]
                _, d = await sende("/api/eingang", {"text": LINK})
                while (e := await hole(f"/api/eingang/{d['id']}"))["laeuft"]:
                    await asyncio.sleep(0.02)
                assert e["original"] and e["rezept"]["schritte"][0] == "Möhren reiben."
                _, d = await sende(f"/api/eingang/{d['id']}/speichern", {})
                assert d == {"id": 50, "hinweis": None} and len(angelegt) == 1
                assert not (await hole("/api/rezepte/50"))["laeuft"]
                assert kptncook.lies_merkliste(tmp_path / "kptncook.json") == {"r7": 50}

    (tmp_path / "rezepte").mkdir()
    asyncio.run(lauf())
