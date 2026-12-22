import copy
import hashlib
from io import BytesIO

from aiohttp import web
from aiohttp.test_utils import TestServer
from beispiele import TANDOOR
from PIL import Image
from test_web import KOPF, aufrufe, starte, wandle  # noqa: F401

from tm7 import web as tm7_web
from tm7.cookidoo import als_jpeg
from tm7.dienste import lade
from tm7.einkauf import im_vorrat, namen, sammle
from tm7.fehler import TM7Fehler


def test_fasst_rezepte_zusammen():
    zweites = copy.deepcopy(TANDOOR)
    zweites["name"] = "Eintopf"
    zutaten = zweites["steps"][0]["ingredients"]
    zutaten[2] |= {"unit": {"name": "kg"}, "amount": 1.2, "note": "geschält"}
    zutaten[0]["food"]["food_onhand"] = True
    posten = {p.name: p for p in sammle([(TANDOOR, 2), (zweites, 4)], namen("Wasser,\nsalz"))}
    assert list(posten) == ["Brühe", "Hokkaido", "Salz", "Zwiebel"]
    assert posten["Hokkaido"].menge() == "1,5 kg"
    assert posten["Hokkaido"].notizen == ["in Stücken", "geschält"]
    assert posten["Hokkaido"].rezepte == ["Kürbissuppe", "Eintopf"]
    assert posten["Brühe"].menge() == "750 ml"
    assert posten["Zwiebel"].menge() == "1,5"
    assert [n for n, p in posten.items() if p.da] == ["Salz", "Zwiebel"]


def test_grundvorrat_erkennt_zusaetze():
    treffer = [im_vorrat(n, {"wasser"}) for n in ("Wasser zum Kochen", "wasser", "Wassermelone")]
    assert treffer == [True, True, False]


def test_bild_wird_zu_jpeg():
    quelle = BytesIO()
    Image.new("RGBA", (3000, 1500), (255, 0, 0, 0)).save(quelle, "WEBP")
    bild = Image.open(BytesIO(als_jpeg(quelle.getvalue())))
    assert (bild.format, bild.size, bild.getpixel((0, 0))) == ("JPEG", (1600, 800), (255,) * 3)


def ha(monkeypatch, abgelehnt=()):
    """Nachbau der Home-Assistant-Schnittstelle mit Bring und einer einfachen Liste."""
    eintraege, bestand = [], {}

    async def zustaende(_request):
        def eintrag(kennung, name, koennen, zustand="1"):
            merkmale = {"friendly_name": name, "supported_features": koennen}
            return {"entity_id": kennung, "state": zustand, "attributes": merkmale}

        return web.json_response(
            [
                eintrag("todo.alexa", "Alexa", 7),
                eintrag("todo.zuhause", "Zuhause", 127),
                eintrag("todo.nur_lesen", "Fest", 4),
                eintrag("todo.weg", "Weg", 127, "unavailable"),
                eintrag("light.kueche", "Küche", 127),
            ]
        )

    async def bring(_request):
        return web.Response(text='["todo.zuhause"]')

    async def eintragen(request):
        daten = await request.json()
        if daten["item"] in abgelehnt:
            return web.Response(status=500, text="kaputt")
        eintraege.append(daten)
        uid = f"u{len(eintraege)}"
        neu = {"summary": daten["item"], "description": daten.get("description", ""), "uid": uid}
        bestand.setdefault(daten["entity_id"], []).append(neu)
        return web.json_response([])

    async def lesen(request):
        assert "return_response" in request.query
        kennung = (await request.json())["entity_id"]
        return web.json_response(
            {"service_response": {kennung: {"items": bestand.get(kennung, [])}}}
        )

    async def aendern(request):
        daten = await request.json()
        posten = next(p for p in bestand[daten["entity_id"]] if p["uid"] == daten["item"])
        posten["description"] = daten["description"]
        return web.json_response([])

    async def entfernen(request):
        daten = await request.json()
        alle = bestand[daten["entity_id"]]
        alle[:] = [p for p in alle if p["uid"] != daten["item"]]
        return web.json_response([])

    app = web.Application()
    app.router.add_get("/states", zustaende)
    app.router.add_post("/template", bring)
    app.router.add_post("/services/todo/add_item", eintragen)
    app.router.add_post("/services/todo/get_items", lesen)
    app.router.add_post("/services/todo/update_item", aendern)
    app.router.add_post("/services/todo/remove_item", entfernen)
    server = TestServer(app)

    async def an():
        await server.start_server()
        monkeypatch.setenv("HA_URL", str(server.make_url("")).rstrip("/"))

    return eintraege, bestand, an, server


def test_einkauf_an_bring_und_andere_liste(tmp_path, monkeypatch):
    eintraege, _, an, server = ha(monkeypatch)
    ordner = tmp_path / "rezepte"
    ordner.mkdir()

    async def ablauf(client):
        await an()
        listen = await (await client.get("/api/einkauf/listen")).json()
        assert [(x["id"], x["bring"]) for x in listen] == [
            ("todo.zuhause", True),
            ("todo.alexa", False),
        ]
        await client.post("/api/vorrat", json={"text": "Brühe"}, headers=KOPF)
        r = await client.post(
            "/api/einkauf", json={"rezepte": [{"id": 42, "portionen": None}]}, headers=KOPF
        )
        daten = await r.json()
        assert daten["rezepte"] == [{"id": 42, "name": "Kürbissuppe", "portionen": 4}]
        assert [p["name"] for p in daten["posten"] if p["da"]] == ["Brühe"]
        for liste in ("todo.zuhause", "todo.alexa"):
            sendung = {"liste": liste, "posten": [{"name": "Hokkaido", "menge": "600 g"}]}
            r = await client.post("/api/einkauf/senden", json=sendung, headers=KOPF)
            assert await r.json() == {"gesendet": ["Hokkaido"], "fehler": None}
        sendung["liste"] = "todo.nur_lesen"
        r = await client.post("/api/einkauf/senden", json=sendung, headers=KOPF)
        assert r.status == 400
        await server.close()

    starte(ablauf, ordner, monkeypatch)
    assert eintraege == [
        {"entity_id": "todo.zuhause", "item": "Hokkaido", "description": "600 g"},
        {"entity_id": "todo.alexa", "item": "Hokkaido (600 g)"},
    ]


def test_einkauf_meldet_was_schon_eingetragen_ist(tmp_path, monkeypatch):
    _, _, an, server = ha(monkeypatch, abgelehnt=("B",))

    async def ablauf(client):
        await an()
        posten = [{"name": n, "menge": ""} for n in "ABC"]
        r = await client.post(
            "/api/einkauf/senden", json={"liste": "todo.zuhause", "posten": posten}, headers=KOPF
        )
        antwort = await r.json()
        assert antwort["gesendet"] == ["A"] and "„B“" in antwort["fehler"]
        await server.close()

    starte(ablauf, tmp_path, monkeypatch)


def test_zweites_senden_aendert_statt_doppelt_einzutragen(tmp_path, monkeypatch):
    _, bestand, an, server = ha(monkeypatch)
    ordner = tmp_path / "rezepte"
    ordner.mkdir()
    liste = "todo.zuhause"
    bestand[liste] = [{"summary": "Milch", "description": "Bio", "uid": "m"}]

    async def ablauf(client):
        await an()

        async def sende(plan, **posten):
            daten = [{"name": n, "menge": m} for n, m in posten.items()]
            r = await client.post(
                "/api/einkauf/senden",
                json={"liste": liste, "plan": plan, "posten": daten},
                headers=KOPF,
            )
            assert (await r.json())["fehler"] is None
            return {p["summary"]: p["description"] for p in bestand[liste]}

        async def stand(plan):
            r = await client.get("/api/einkauf/stand", params={"liste": liste, "plan": plan})
            d = await r.json()
            return {p["name"]: p["plan"] for p in d["offen"]}, [p["name"] for p in d["erledigt"]]

        async def entferne(name):
            daten = {"liste": liste, "name": name}
            r = await client.post("/api/einkauf/entfernen", json=daten, headers=KOPF)
            assert r.status == 200

        # Fremdes bleibt stehen und wird ergänzt, der eigene Anteil ersetzt.
        assert await sende("A", Milch="200 ml", Lauch="1") == {
            "Milch": "Bio + 200 ml",
            "Lauch": "1",
        }
        assert await sende("A", Milch="300 ml", Lauch="1") == {
            "Milch": "Bio + 300 ml",
            "Lauch": "1",
        }
        assert await sende(None, Lauch="2") == {"Milch": "Bio + 300 ml", "Lauch": "1 + 2"}
        assert await stand("A") == ({"Milch": "300 ml", "Lauch": "1"}, [])
        await entferne("Milch")
        await entferne("Lauch")
        assert {p["summary"]: p["description"] for p in bestand[liste]} == {
            "Milch": "Bio",
            "Lauch": "2",
        }
        # Gekauft gilt nur für denselben Plan.
        await sende("A", Hokkaido="600 g")
        bestand[liste].pop()
        assert (await stand("A"))[1] == ["Hokkaido"] and (await stand("B"))[1] == []
        # Von Hand Geändertes gehört nicht mehr der App.
        await sende("B", Reis="1 kg")
        bestand[liste][-1]["description"] = "2 kg Basmati"
        assert (await stand("B"))[0]["Reis"] is None
        await entferne("Reis")
        assert bestand[liste][-1]["description"] == "2 kg Basmati"
        listen = await (await client.get("/api/einkauf/listen")).json()
        assert [x["id"] for x in listen if x["zuletzt"]] == [liste]
        await server.close()

    starte(ablauf, ordner, monkeypatch)


def test_bild_geht_einmal_mit(tmp_path, monkeypatch, aufrufe):  # noqa: F811
    gesendet = []

    async def bild(_self, _id):
        return b"bild"

    async def uebertrage(kennung, daten, schonen, *_zugang):
        gesendet.append((kennung, schonen))
        if len(gesendet) == 3:
            raise TM7Fehler("zu groß")
        return True

    monkeypatch.setattr(tm7_web.tandoor.__globals__["Tandoor"], "bild", bild)
    monkeypatch.setattr(tm7_web, "uebertrage_bild", uebertrage)

    async def sende(client, neu=False):
        r = await client.post("/api/rezepte/42/hochladen", json={"neu": neu}, headers=KOPF)
        return (await r.json())["hinweis"]

    async def ablauf(client):
        await wandle(client)
        assert await sende(client) is None
        assert await sende(client) is None  # gleiches Bild, geht nicht noch einmal mit
        pfad = tmp_path / "42.json"
        assert lade(pfad).bild == hashlib.sha256(b"bild").hexdigest()
        # Vor 0.3.0 angelegt: ein in Cookidoo gesetztes Foto darf nicht verschwinden.
        pfad.write_text(lade(pfad).model_copy(update={"bild": None}).model_dump_json())
        assert await sende(client) is None
        assert "zu groß" in await sende(client, neu=True)

    starte(ablauf, tmp_path, monkeypatch)
    assert gesendet == [("c1", False), ("c1", True), ("c4", False)]
