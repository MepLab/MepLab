import asyncio
import copy
import json
from datetime import date
from io import BytesIO

from beispiele import TANDOOR, ki_antwort
from PIL import Image
from test_web import KOPF, starte, wandle
from yarl import URL

from tm7 import web as tm7_web
from tm7.cookidoo import CookidooZugang, wie_tandoor
from tm7.dienste import lade
from tm7.fehler import TM7Fehler
from tm7.plan import Gericht, Vorgaben, Wahl, Wochenplan, berechne, lagerhinweis, waehle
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
    assert VORGABEN.pro_tag == 2.5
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


def gericht(nummer, tage=()):
    return Gericht(id=nummer, name=str(nummer), portionen=5, tage=list(tage), wahl=WAHL)


WAHL = Wahl(id=1, reicht_fuer=4)


def tage(plan):
    return {g.id: g.tage for g in plan.gerichte}


def test_tage_belegen_und_verschieben():
    plan = Wochenplan(
        vorgaben=VORGABEN, gerichte=[gericht(1, [0, 1]), gericht(2, [2, 3]), gericht(3, [4, 5])]
    )
    plan.verschiebe(plan.gericht(1), 1)
    assert tage(plan) == {2: [0, 1], 1: [2, 3], 3: [4, 5]}
    assert [g.id for g in plan.setze_tag(1, plan.gericht(3))] == [2, 3]
    assert tage(plan) == {2: [0], 3: [1, 4, 5], 1: [2, 3]}
    assert "4 Tage" in lagerhinweis(plan.gericht(3)) and lagerhinweis(plan.gericht(1)) is None
    # Verschieben behält, wie viele Tage ein Gericht reicht.
    plan.verschiebe(plan.gericht(3), -1)
    assert tage(plan) == {3: [0, 1, 4], 2: [5], 1: [2, 3]}
    assert sorted(t for g in plan.gerichte for t in g.tage) == list(range(6))
    plan.setze_tag(plan.gericht(2).tage[0], None)
    assert plan.gerichte[-1].id == 2 and plan.gericht(2).tage == []
    assert [t["gericht"] for t in plan.uebersicht()].count(None) == 1
    assert sum(t["kochen"] for t in plan.uebersicht()) == 2


def test_alter_plan_bekommt_tage():
    alt = {"id": 1, "name": "a", "portionen": 5}
    plan = Wochenplan.model_validate(
        {"vorgaben": VORGABEN.model_dump(), "gerichte": [alt, {**alt, "id": 2}]}
    )
    assert tage(plan) == {1: [0, 1], 2: [2, 3]}


def test_plan_von_hand_aendern(tmp_path, monkeypatch):
    ordner = tmp_path / "rezepte"
    ordner.mkdir()

    async def cookidoo(*_):
        return ["r7"], {"r7": ORIGINAL}

    async def daten(_self, _nummer):
        return TANDOOR

    async def suche(_self, _text=""):
        return [(42, "Kürbissuppe")]

    plan_umgebung(monkeypatch, cookidoo)
    monkeypatch.setattr(Tandoor, "daten", daten)
    monkeypatch.setattr(Tandoor, "suche", suche)
    antwort = {"gerichte": [{"id": "r7", "reicht_fuer": 4}]}

    async def ablauf(client):
        async def sende(pfad, status=200, **angaben):
            r = await client.post("/api/plan/" + pfad, json=angaben, headers=KOPF)
            assert r.status == status, await r.text()
            return (await fertig(client))["plan"]

        await sende("tag", 400, tag=0, id=None)  # noch kein Plan
        await client.post("/api/plan", json={**ANGABEN, "anzahl": 2}, headers=KOPF)
        plan = (await fertig(client))["plan"]
        assert plan["gerichte"][0]["tage"] == [0, 1]
        treffer = await (await client.get("/api/plan/rezepte?text=")).json()
        assert [t["id"] for t in treffer] == [42, "r7"]

        # Ein selbst gewähltes Gericht nur für einen Tag. Die KI beurteilt es nur.
        antwort["gerichte"] = [{"id": 42, "reicht_fuer": 4}]
        plan = await sende("tauschen", tag=1, neu=42)
        assert [(g["id"], g["tage"], g["portionen"]) for g in plan["gerichte"]] == [
            ("r7", [0], 4),
            (42, [1], 2.5),
        ]
        # Mehr Tage, mehr Portionen, ohne die KI zu fragen.
        plan = await sende("tag", tag=2, id=42)
        assert plan["gerichte"][1]["portionen"] == 5
        assert [t["id"] for t in plan["uebersicht"]] == ["r7", 42, 42, None]
        plan = await sende("verschieben", id=42, richtung=-1)
        assert [(g["id"], g["tage"]) for g in plan["gerichte"]] == [(42, [0, 1]), ("r7", [2])]
        await sende("verschieben", 400, id=42, richtung=-1)
        await sende("tag", 400, tag=9, id=42)
        # Ein Gericht, das schon im Plan steht, übernimmt die Tage des anderen.
        plan = await sende("tauschen", id="r7", neu=42)
        assert [(g["id"], g["tage"]) for g in plan["gerichte"]] == [(42, [0, 1, 2])]
        plan = await sende("entfernen", id=42)
        assert plan["gerichte"] == []

    starte(ablauf, ordner, monkeypatch, antwort=antwort)


def test_vorschaubilder(tmp_path, monkeypatch):
    ordner = tmp_path / "rezepte"
    ordner.mkdir()
    datei = BytesIO()
    Image.new("RGB", (2000, 1000), "red").save(datei, "PNG")
    anfragen, nachgelesen = [], []

    async def bild(_self, nummer):
        anfragen.append(nummer)
        return datei.getvalue() if nummer == 42 else None

    async def nach(kennungen, *_zugang):
        nachgelesen.extend(kennungen)
        return {k: {**ORIGINAL, "image": None} for k in kennungen}

    monkeypatch.setattr(Tandoor, "bild", bild)
    monkeypatch.setattr(tm7_web, "lies_nach", nach)
    alt = {k: v for k, v in ORIGINAL.items() if k != "image"}
    (tmp_path / "cookidoo-rezepte.json").write_text(json.dumps({"r7": alt, "r8": ORIGINAL}))

    async def ablauf(client):
        for _ in range(2):
            r = await client.get("/api/bild/42")
            assert Image.open(BytesIO(await r.read())).size == (640, 320)
            assert (await client.get("/api/bild/5")).status == 404
        assert (await client.get("/api/bild/r7")).status == 404
        assert (await client.get("/api/bild/..%2Fx")).status == 404

    starte(ablauf, ordner, monkeypatch)
    # Beides wird gemerkt, auch dass ein Bild fehlt.
    assert anfragen == [42, 5] and nachgelesen == ["r7"]
    bilder = [{"square": "https://assets.example/{transformation}/a"}]
    adresse = wie_tandoor({**COOKIDOO, "descriptiveAssets": bilder}, "x")["image"]
    assert adresse == "https://assets.example/t_web_rdp_recipe_584x480_1_5x/a"
