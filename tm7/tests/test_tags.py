import asyncio
import json

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from tm7 import tags
from tm7 import web as tm7_web
from tm7.fehler import TM7Fehler

KOPF = {"X-TM7": "1"}


def test_liste():
    assert tags.trenne("Kuchen, brot\nKuchen; kuchen ,, Zum  Grillen") == [
        "Kuchen",
        "brot",
        "Zum Grillen",
    ]
    with pytest.raises(TM7Fehler):
        tags.trenne("x" * 61)


def test_vorschlagen_und_eintragen(tmp_path, monkeypatch):
    def rezept(nummer, name, *worte):
        return {
            "id": nummer,
            "name": name,
            "keywords": [{"id": i, "name": w, "label": w} for i, w in enumerate(worte, 1)],
            "steps": [{"id": 1, "ingredients": [{"food": {"name": "Mehl"}}]}],
        }

    bestand = {
        1: rezept(1, "Apfelkuchen", "Omas", "kuchen"),
        2: rezept(2, "Bauernbrot"),
        3: rezept(3, "Dip"),
    }
    geaendert, antworten = [], ['{"rezepte": []}', "kein JSON"]
    vergisst = False

    async def worte(_):
        return web.json_response({"results": [{"id": 5, "name": "brot", "label": "brot"}]})

    async def liste(_):
        return web.json_response({"results": list(bestand.values())})

    async def eins(r):
        return web.json_response(bestand[int(r.match_info["id"])])

    async def aendern(r):
        daten = await r.json()
        assert list(daten) == ["keywords"]
        geaendert.append(daten["keywords"])
        if not vergisst:
            nummer = int(r.match_info["id"])
            bestand[nummer] = bestand[nummer] | {
                "keywords": [{"id": 9, **k} for k in daten["keywords"]]
            }
        return web.json_response({})

    async def ki(_):
        zuordnung = [
            {"id": 1, "schlagwoerter": ["Kuchen", "Dessert", "Erfunden"]},
            {"id": 2, "schlagwoerter": ["Brot"]},
            {"id": 3, "schlagwoerter": []},
            {"id": 99, "schlagwoerter": ["Brot"]},
        ]
        inhalt = antworten.pop() if antworten else json.dumps({"rezepte": zuordnung})
        return web.json_response({"choices": [{"message": {"content": inhalt}}]})

    async def lauf():
        nonlocal vergisst
        dienste = web.Application()
        dienste.router.add_get("/api/recipe/", liste)
        dienste.router.add_get("/api/keyword/", worte)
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
            }.items():
                monkeypatch.setenv(n, w)
            app = tm7_web.baue_app(tmp_path / "rezepte", {"127.0.0.1"})
            async with TestClient(TestServer(app)) as c:

                async def sende(pfad, daten):
                    return (await c.post(f"/api/tags/{pfad}", json=daten, headers=KOPF)).status

                assert (await (await c.get("/api/tags")).json())["liste"] == tags.VORGABE
                assert await sende("liste", {"text": "Kuchen, Brot, Dessert"}) == 200
                assert await sende("vorschlagen", {}) == 200
                # Unlesbares und Lücken fragt die App noch einmal nach.
                while (d := await (await c.get("/api/tags")).json())["laeuft"]:
                    await asyncio.sleep(0.02)
                assert not antworten and d["fehler"] is None and geaendert == []
                assert [(r["id"], r["hat"], r["neu"]) for r in d["vorschlaege"]] == [
                    (1, ["Omas", "kuchen"], ["Dessert"]),
                    (2, [], ["Brot"]),
                    (3, [], []),
                ]

                # Vorhandene bleiben, Unbekanntes kommt nicht hinein.
                assert await sende("eintragen", {"id": 1, "neu": ["Dessert", "Quatsch"]}) == 200
                assert geaendert == [
                    [{"id": 1, "name": "Omas"}, {"id": 2, "name": "kuchen"}, {"name": "Dessert"}]
                ]
                assert await sende("eintragen", {"id": 1, "neu": ["Dessert"]}) == 200
                assert len(geaendert) == 1
                vergisst = True
                assert await sende("eintragen", {"id": 2, "neu": ["Brot"]}) == 400

                # Neue Rezepte bekommen sie gleich mit.
                vergisst = False
                await tm7_web.tagge_neues(app, 2)
                assert bestand[2]["keywords"] == [{"id": 5, "name": "brot"}]

    (tmp_path / "rezepte").mkdir()
    asyncio.run(lauf())
