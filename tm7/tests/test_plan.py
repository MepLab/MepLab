import asyncio
import copy
import json
from datetime import date

from beispiele import TANDOOR, ki_antwort
from test_web import KOPF, starte, wandle
from yarl import URL

from tm7 import web as tm7_web
from tm7.cookidoo import CookidooZugang, wie_tandoor
from tm7.dienste import lade
from tm7.fehler import TM7Fehler
from tm7.plan import Vorgaben, Wahl, berechne, waehle
from tm7.tandoor import Tandoor, lese_rezept

VORGABEN = Vorgaben(beginn=date(2026, 1, 5), kleinkinder=1)
COOKIDOO = {
    "id": "r7",
    "title": "Linsen-Bolognese",
    "servingSize": {"quantity": {"value": 4}, "unitNotation": "Portionen"},
    "times": [
        {"type": "activeTime", "quantity": {"value": 600}},
        {"type": "totalTime", "quantity": {"value": 2100}},
    ],
    "categories": [{"title": "Hauptgerichte"}],
    "recipeIngredientGroups": [
        {
            "recipeIngredients": [
                {"ingredientNotation": "Möhren", "quantity": {"value": 200}, "unitNotation": "g"},
                {
                    "ingredientNotation": "Knoblauchzehen",
                    "quantity": {"from": 1, "to": 2, "value": None},
                    "unitNotation": None,
                    "preparation": "halbiert",
                },
                {"ingredientNotation": "Salz", "quantity": None},
            ]
        }
    ],
}
ORIGINAL = wie_tandoor(COOKIDOO, "https://cookidoo.de/recipes/recipe/de-DE/r7")


def test_mengen_fuer_alle_tage():
    assert VORGABEN.esser == 5
    g = berechne(TANDOOR, Wahl(id=42, reicht_fuer=4, nutzt=["zwiebel", "Lauch"]), VORGABEN)
    assert (g.portionen, g.nutzt, g.hinweise) == (5, ["Zwiebel"], [])
    # Ein importiertes Rezept ohne Portionsangabe steht mit 1 Portion in Tandoor.
    ohne = {**TANDOOR, "servings": 1}
    g = berechne(ohne, Wahl(id=42, reicht_fuer=4, mixtopf_ml=2000), VORGABEN)
    assert g.portionen == 1.5
    assert "geschätzt für 4 Personen" in g.hinweise[0]
    assert "3 Liter" in g.hinweise[1] and "2 Durchgängen" in g.hinweise[1]


def test_cookidoo_original_wird_ganz_gekocht():
    assert (ORIGINAL["servings"], ORIGINAL["working_time"], ORIGINAL["waiting_time"]) == (4, 10, 25)
    assert lese_rezept(ORIGINAL).zutaten == [
        "200 g Möhren",
        "2 Knoblauchzehen, 1 bis 2, halbiert",
        "Salz",
    ]
    g = berechne(ORIGINAL, Wahl(id="r7", reicht_fuer=4, mixtopf_ml=2000), VORGABEN)
    assert g.portionen == 8
    assert g.hinweise == ["Koch das Rezept 2-mal. Das ergibt 8 Portionen, gebraucht werden etwa 5."]
    sechs = {**ORIGINAL, "servings": 6}
    assert berechne(sechs, Wahl(id="r7", reicht_fuer=5), VORGABEN).hinweise == []


def test_ki_muss_vorhandene_rezepte_waehlen():
    antworten = [
        {"gerichte": [{"id": 99, "reicht_fuer": 4}]},
        {"gerichte": [{"id": "42", "reicht_fuer": 4}, {"id": "r7", "reicht_fuer": 4}]},
    ]
    fragen = []

    async def frage(nachrichten):
        fragen.append(copy.deepcopy(nachrichten))
        return json.dumps(antworten[len(fragen) - 1])

    gerichte, _ = asyncio.run(waehle(frage, [TANDOOR, ORIGINAL], VORGABEN, 2))
    assert [g.id for g in gerichte] == [42, "r7"]
    assert "99" in fragen[1][-1]["content"]
    eingabe = json.loads(fragen[0][1]["content"])
    assert eingabe["kleinkinder"] == 1 and eingabe["benoetigte_portionen"] == 5
    assert [r["quelle"] for r in eingabe["rezepte"]] == ["Tandoor", "Cookidoo"]


def test_merkliste_liest_alle_seiten():
    class Zugang(CookidooZugang):
        def __init__(self):
            pass

        api_endpoint = URL("https://cookidoo.example")
        localization = type("Ort", (), {"language": "de-DE"})

        async def _request_json(self, _art, url, _was, params, headers):
            assert url.path == "/organize/de-DE/api/bookmark" and "bookmark" in headers["ACCEPT"]
            seite = int(params["page"])
            return {
                "bookmarks": [{"id": "FAV", "recipe": {"id": f"r{seite}"}}],
                "page": {"totalPages": 2},
            }

    assert asyncio.run(Zugang().merkliste()) == ["r0", "r1"]


def plan_umgebung(monkeypatch, cookidoo):
    async def alle(_self, _schlagwort, _hoechstens):
        return [TANDOOR], 1

    monkeypatch.setattr(Tandoor, "alle_daten", alle)
    monkeypatch.setattr(tm7_web, "lies_originale", cookidoo)


async def fertig(client):
    for _ in range(100):
        d = await (await client.get("/api/plan")).json()
        if not d["laeuft"]:
            return d
        await asyncio.sleep(0.02)
    raise AssertionError("Plan endet nicht")


ANGABEN = {"beginn": "2026-01-05", "kleinkinder": 1, "vorhanden": "Möhren"}


def test_plan_tauschen_und_einkaufen(tmp_path, monkeypatch):
    ordner = tmp_path / "rezepte"
    ordner.mkdir()
    geholt = []

    async def cookidoo(liste, bekannt, _hoechstens, *_zugang):
        geholt.append((liste, list(bekannt)))
        return ["r7"], {} if "r7" in bekannt else {"r7": ORIGINAL}

    plan_umgebung(monkeypatch, cookidoo)
    antwort = {"gerichte": [{"id": "r7", "reicht_fuer": 4, "nutzt": ["Möhren"]}]}

    async def ablauf(client):
        r = await client.post("/api/plan", json=ANGABEN, headers=KOPF)
        assert r.status == 200
        r = await client.post("/api/plan", json=ANGABEN, headers=KOPF)
        assert r.status == 400  # läuft schon
        d = await fertig(client)
        assert d["fehler"] is None
        assert "Nur 1 von 3" in d["plan"]["hinweis"]
        gericht = d["plan"]["gerichte"][0]
        assert (gericht["id"], gericht["portionen"], gericht["nutzt"]) == ("r7", 8, ["Möhren"])

        wahl = {"rezepte": [{"id": "r7", "portionen": 8}, {"id": 42, "portionen": 5}]}
        kauf = await (await client.post("/api/einkauf", json=wahl, headers=KOPF)).json()
        mengen = {p["name"]: p["menge"] for p in kauf["posten"]}
        assert mengen["Möhren"] == "400 g" and mengen["Hokkaido"] == "750 g"

        antwort["gerichte"] = [{"id": 42, "reicht_fuer": 4}]
        r = await client.post("/api/plan/tauschen", json={"id": "r7"}, headers=KOPF)
        assert r.status == 200
        d = await fertig(client)
        assert d["plan"]["gerichte"][0]["id"] == 42 and d["plan"]["abgelehnt"] == ["r7"]
        # Mehr Rezepte gibt es nicht: Der Plan bleibt, wie er ist.
        await client.post("/api/plan/tauschen", json={"id": 42}, headers=KOPF)
        d = await fertig(client)
        assert "kein weiteres" in d["fehler"] and d["plan"]["gerichte"][0]["id"] == 42

    starte(ablauf, ordner, monkeypatch, antwort=antwort)
    assert geholt[0] == ("merkliste", []) and geholt[1] == ("merkliste", ["r7"])


def test_plan_geht_auch_ohne_cookidoo(tmp_path, monkeypatch):
    ordner = tmp_path / "rezepte"
    ordner.mkdir()

    async def cookidoo(*_):
        raise TM7Fehler("Cookidoo: nicht erreichbar")

    plan_umgebung(monkeypatch, cookidoo)

    async def ablauf(client):
        await client.post("/api/plan", json={**ANGABEN, "anzahl": 1}, headers=KOPF)
        d = await fertig(client)
        assert d["plan"]["gerichte"][0]["id"] == 42
        assert "nicht erreichbar" in d["plan"]["hinweis"]
        r = await client.post("/api/plan", json={"beginn": "bald"}, headers=KOPF)
        assert r.status == 400

    starte(ablauf, ordner, monkeypatch, antwort={"gerichte": [{"id": 42, "reicht_fuer": 4}]})


def test_umwandlung_fuer_mehr_portionen(tmp_path, monkeypatch):
    async def ablauf(client):
        await wandle(client)
        r = await client.post("/api/rezepte/42/umwandeln", json={"portionen": 6}, headers=KOPF)
        assert r.status == 200
        for _ in range(100):
            if not (await (await client.get("/api/rezepte/42")).json())["laeuft"]:
                break
            await asyncio.sleep(0.02)

    gesendet = starte(ablauf, tmp_path, monkeypatch, antwort=ki_antwort())
    datei = lade(tmp_path / "42.json")
    assert datei.original.portionen == 6 and "900 g Hokkaido, in Stücken" in datei.original.zutaten
    # Die geprüften Schritte sind die Grundlage, nur die Menge ändert sich.
    assert gesendet[-1][-2]["role"] == "assistant"
    assert "6 statt 4 Portionen" in gesendet[-1][-1]["content"]
