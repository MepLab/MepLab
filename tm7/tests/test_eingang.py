import asyncio
import json

import pytest
from aiohttp import WSMsgType, web
from aiohttp.test_utils import TestServer
from beispiele import TANDOOR
from test_web import KOPF, starte

from tm7 import quelle, teilen
from tm7 import web as tm7_web
from tm7.eingang import Normalrezept, lies_rezept, pruefe_uebernahme, zahlen
from tm7.fehler import TM7Fehler
from tm7.quelle import Fund, finde_link, lies_html, oeffentlich
from tm7.tandoor import TM7_SCHRITT, lese_rezept

REZEPT = {
    "name": "Pfannkuchen",
    "beschreibung": "Schnell gemacht.",
    "portionen": 2,
    "arbeitszeit_min": 20,
    "wartezeit_min": None,
    "zutaten": [
        {"menge": 250, "einheit": "g", "name": "Mehl", "notiz": ""},
        {"menge": 0.5, "einheit": "l", "name": "Milch", "notiz": ""},
        {"menge": None, "einheit": "", "name": "Salz", "notiz": "nach Geschmack"},
    ],
    "schritte": ["Alles verrühren.", "In der Pfanne backen."],
    "eignung": "teilweise",
    "eignung_grund": "Nur der Teig.",
    "fehlt": [],
}
SEITE = """<html><head><title>Pfannkuchen</title><meta property="og:image" content="/b.jpg">
<script type="application/ld+json">{"@graph": [{"@type": ["Recipe"], "name": "Pfannkuchen",
"recipeIngredient": ["250 g Mehl", "&frac12; l Milch"], "image": [{"url": "https://e.de/a.jpg"}],
"recipeInstructions": [{"@type": "HowToStep", "text": "Alles
verrühren."}]}]}</script></head><body><nav>Menü</nav><p>Text</p></body></html>"""


def test_liest_rezeptdaten_der_seite():
    fund = lies_html(SEITE, "https://e.de/rezept")
    assert "½ l Milch" in fund.text and "Menü" not in fund.text
    assert fund.bild == "https://e.de/a.jpg"


def test_seite_ohne_rezeptdaten_liefert_den_text():
    fund = lies_html(SEITE.replace("Recipe", "Article"), "https://e.de/x/rezept")
    assert fund.text == "Pfannkuchen\nText" and fund.bild == "https://e.de/b.jpg"


def test_instagram_mit_und_ohne_text():
    seite = '<meta property="og:description" content="{}"><body>Anmelden</body>'
    lang = "Zutaten: 250 g Mehl. " * 10
    adresse = "https://www.instagram.com/p/abc/"
    assert lies_html(seite.format(lang), adresse).text == lang
    with pytest.raises(TM7Fehler, match="Screenshot"):
        lies_html(seite.format("Melde dich an"), adresse)


def test_youtube_nimmt_beschreibung_und_untertitel(monkeypatch):
    details = {"videoDetails": {"title": "Pfannkuchen", "shortDescription": "250 g Mehl; {Milch}"}}
    seite = f"<script>var ytInitialPlayerResponse = {json.dumps(details)};var x</script>"

    async def lade(_netz, adresse, **_mehr):
        assert "v=dQw4w9WgXcQ" in str(adresse)
        return seite.encode(), "utf-8"

    monkeypatch.setattr(quelle, "lade", lade)
    monkeypatch.setattr(quelle, "_untertitel", lambda _k: "Jetzt alles verrühren. " * 5)
    for link in (
        "https://youtu.be/dQw4w9WgXcQ?si=1",
        "https://www.youtube.com/watch?app=m&v=dQw4w9WgXcQ",
        "https://youtube.com/shorts/dQw4w9WgXcQ",
    ):
        text = asyncio.run(quelle.lies_link(link)).text
        assert "250 g Mehl; {Milch}" in text and "verrühren" in text


@pytest.mark.parametrize(
    "link", ["http://192.168.1.5/", "http://localhost/", "http://[::1]/", "file:///etc/passwd"]
)
def test_kein_zugriff_aufs_heimnetz(link):
    with pytest.raises(TM7Fehler):
        asyncio.run(quelle.lies_link(link))


def test_kleine_helfer():
    assert finde_link("Schau mal: https://e.de/a?b=1. Lecker") == "https://e.de/a?b=1"
    assert finde_link("kein Link") is None
    assert oeffentlich("1.1.1.1") and not oeffentlich("172.30.32.2")
    assert zahlen("1 1/2 Tassen, ½ TL, 1½ EL, 2,5 kg, 250 g") == {1.5, 0.5, 2.5, 250}


def test_fremde_mengen_fallen_auf():
    rezept = Normalrezept.model_validate(REZEPT)
    assert pruefe_uebernahme(rezept, "250 g Mehl, ½ l Milch, 2 Portionen") == []
    assert "0.5 l Milch" in pruefe_uebernahme(rezept, "250 g Mehl, Milch")[0]
    assert "Bild" in pruefe_uebernahme(rezept, None)[0]


def test_ki_korrigiert_und_erkennt_fehlendes_rezept():
    antworten = ["Hallo", json.dumps(REZEPT | {"zutaten": []}), f"```{json.dumps(REZEPT)}```"]
    fragen = []

    async def frage(nachrichten):
        fragen.append(list(nachrichten))
        return antworten.pop(0)

    bild = "data:image/jpeg;base64,xx"
    assert asyncio.run(lies_rezept(frage, None, [bild])).name == "Pfannkuchen"
    assert fragen[0][1]["content"][1]["image_url"]["url"] == bild
    assert len(fragen) == 3
    antworten.append('{"kein_rezept": true}')
    with pytest.raises(TM7Fehler, match="kein Rezept"):
        asyncio.run(lies_rezept(frage, "Hallo Leute", []))


def test_tm7_schritt_zaehlt_nicht_zum_original():
    schritt = {"name": TM7_SCHRITT, "order": 9, "instruction": "5 Sek.", "ingredients": []}
    daten = TANDOOR | {"steps": [*TANDOOR["steps"], schritt]}
    assert lese_rezept(daten).schritte == lese_rezept(TANDOOR).schritte


async def fertig(client, kennung):
    for _ in range(100):
        d = await (await client.get(f"/api/eingang/{kennung}")).json()
        if not d["laeuft"]:
            return d
        await asyncio.sleep(0.02)
    raise AssertionError("Lesen endet nicht")


def test_link_einmal_lesen_und_verwerfen(tmp_path, monkeypatch):
    ordner = tmp_path / "rezepte"
    ordner.mkdir()
    gelesen = []

    async def lies(link):
        gelesen.append(link)
        if len(gelesen) == 1:
            raise TM7Fehler("Seite nicht erreichbar")
        return Fund("250 g Mehl, 0,5 l Milch")

    monkeypatch.setattr(tm7_web, "lies_link", lies)

    async def ablauf(client):
        async def schicke():
            daten = {"text": "Schau: https://e.de/a"}
            r = await client.post("/api/eingang", json=daten, headers=KOPF)
            return (await r.json())["id"]

        kennung = await schicke()
        assert (await fertig(client, kennung))["fehler"] == "Seite nicht erreichbar"
        assert await schicke() == kennung  # neuer Versuch
        d = await fertig(client, kennung)
        assert (d["fehler"], d["warnungen"], d["rezept"]["name"]) == (None, [], "Pfannkuchen")
        assert await schicke() == kennung
        assert len(gelesen) == 2
        liste = await (await client.get("/api/eingang")).json()
        assert liste == [{"id": kennung, "name": "Pfannkuchen", "stand": "bereit"}]
        await client.post(f"/api/eingang/{kennung}/loeschen", json={}, headers=KOPF)
        assert await (await client.get("/api/eingang")).json() == []

    starte(ablauf, ordner, monkeypatch, antwort=REZEPT)


def test_geteilte_links_kommen_an(monkeypatch):
    async def ha(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_json({"type": "auth_required"})
        assert (await ws.receive_json())["access_token"] == "geheim"
        await ws.send_json({"type": "auth_ok"})
        assert (await ws.receive_json())["event_type"] == "mobile_app.share"
        await ws.send_json({"id": 1, "type": "result", "success": True})
        for daten in ({"text": "ohne"}, {"url": "https://e.de/1"}, {"text": "x https://e.de/2"}):
            await ws.send_json({"id": 1, "type": "event", "event": {"data": daten}})
        async for nachricht in ws:
            assert nachricht.type is WSMsgType.TEXT
        return ws

    async def los():
        import aiohttp

        app = web.Application()
        app.router.add_get("/ws", ha)
        links = []
        da = asyncio.Event()

        async def annehmen(link):
            links.append(link)
            if len(links) == 2:
                da.set()

        async with TestServer(app) as server, aiohttp.ClientSession() as session:
            monkeypatch.setenv("SUPERVISOR_TOKEN", "geheim")
            monkeypatch.setenv("HA_WS_URL", str(server.make_url("/ws")))
            ohr = asyncio.create_task(teilen.horche(session, annehmen))
            await asyncio.wait_for(da.wait(), 5)
            ohr.cancel()
        return links

    assert asyncio.run(los()) == ["https://e.de/1", "https://e.de/2"]
