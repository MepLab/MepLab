import asyncio
import json

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from beispiele import TANDOOR, ki_antwort
from cookidoo_api import Cookidoo

from tm7 import cli
from tm7.anzeige import einstellung_text
from tm7.cookidoo import cookidoo_rezept
from tm7.fehler import TM7Fehler
from tm7.ki import lese_antwort, wandle_um
from tm7.modell import Einstellung, Rezeptdatei, Vorschlag
from tm7.regeln import pruefe, pruefe_einstellung
from tm7.tandoor import lese_rezept

ORIGINAL = lese_rezept(TANDOOR)


def fehler_bei(aendern) -> list[str]:
    daten = ki_antwort()
    aendern(daten)
    return pruefe(ORIGINAL, Vorschlag.model_validate(daten))[0]


def test_tandoor_rezept_lesen():
    assert ORIGINAL.zutaten == ["600 g Hokkaido, in Stücken", "1 Zwiebel", "0,5 l Brühe", "Salz"]
    assert ORIGINAL.schritte[1] == "Fertigstellen: Mit Brühe pürieren, salzen."


def test_leeres_rezept_wird_abgelehnt():
    with pytest.raises(TM7Fehler):
        lese_rezept({"id": 1, "name": "Leer", "servings": 1, "steps": []})


def test_gutes_beispiel_ohne_beanstandung():
    assert pruefe(ORIGINAL, Vorschlag.model_validate(ki_antwort())) == ([], [])


@pytest.mark.parametrize(
    "einstellung",
    [
        {"modus": "manuell", "sekunden": 60, "stufe": "6.5", "temperatur": 100},
        {"modus": "manuell", "sekunden": 60, "stufe": "2", "temperatur": 101},
        {"modus": "manuell", "sekunden": 60, "stufe": "2", "temperatur": 140},
        {"modus": "manuell", "sekunden": 60, "stufe": "11"},
        {"modus": "manuell", "sekunden": 60},
        {"modus": "manuell", "sekunden": 6000, "stufe": "1"},
        {"modus": "manuell", "sekunden": 0, "stufe": "1"},
        {"modus": "anbraten", "sekunden": 300, "temperatur": 120, "leistung": "sanft"},
        {"modus": "anbraten", "sekunden": 1860, "temperatur": 150, "leistung": "sanft"},
        {"modus": "dampfgaren", "sekunden": 60, "stufe": "6", "zubehoer": "varoma"},
        {"modus": "turbo", "sekunden": 3, "impulse": 2},
        {"modus": "turbo", "sekunden": 1, "impulse": 11},
        {"modus": "kneten", "sekunden": 60, "stufe": "3"},
    ],
)
def test_unzulaessige_einstellungen(einstellung):
    assert pruefe_einstellung(Einstellung(**einstellung))


def test_fehlende_zutat():
    fehler = fehler_bei(lambda d: d["schritte"][2]["zutaten"].clear())
    assert fehler == ["Zutat Nr. 4 (Salz) kommt in keinem Schritt vor."]


def test_unbekannte_zutat_und_wortteil():
    def aendern(d):
        d["schritte"][0]["zutaten"] = [{"wort": "Zwieb", "nr": 2}, {"wort": "Mixtopf", "nr": 9}]

    fehler = fehler_bei(aendern)
    assert any("Zwieb" in f for f in fehler) and any("Nr. 9" in f for f in fehler)


def test_platzhalter_fehlt():
    def aendern(d):
        d["schritte"][0]["text"] = "Zwiebel zerkleinern."

    assert any("genau einmal" in f for f in fehler_bei(aendern))


def test_abweichende_menge_warnt():
    daten = ki_antwort()
    daten["schritte"][1]["text"] = "Hokkaido und 700 ml Brühe zugeben, {einstellung} garen."
    fehler, warnungen = pruefe(ORIGINAL, Vorschlag.model_validate(daten))
    assert not fehler and "700 ml" in warnungen[0]
    daten["schritte"][1]["text"] = "Hokkaido und 500 ml Brühe zugeben, {einstellung} garen."
    assert pruefe(ORIGINAL, Vorschlag.model_validate(daten)) == ([], [])


def test_beschriftung():
    e = Einstellung(modus="manuell", sekunden=210, temperatur=95, stufe="1.5", linkslauf=True)
    assert einstellung_text(e) == "3 Min. 30 Sek./95°C/Linkslauf/Stufe 1,5"
    assert (
        einstellung_text(Einstellung(modus="turbo", sekunden=0.5, impulse=3))
        == "Turbo/0,5 Sek./3 Mal"
    )


def test_antwort_mit_text_drumherum():
    assert lese_antwort(f"Gern!\n```json\n{json.dumps(ki_antwort())}\n```").gesamtzeit_min == 35


def cookidoo_schritte(vorschlag: dict) -> list[dict]:
    datei = Rezeptdatei(original=ORIGINAL, vorschlag=Vorschlag.model_validate(vorschlag))
    rezept = cookidoo_rezept(datei)
    return Cookidoo._process_recipe_steps(rezept.instructions, rezept.ingredients)


def test_daten_fuer_cookidoo():
    schritte = cookidoo_schritte(ki_antwort())
    for schritt in schritte:
        roh = schritt["text"].encode("utf-16-le")
        for m in schritt["annotations"]:
            p = m["position"]
            wort = roh[p["offset"] * 2 : (p["offset"] + p["length"]) * 2].decode("utf-16-le")
            assert wort in schritt["text"] and wort.strip() == wort
    garen = schritte[1]["annotations"][-1]
    assert garen["type"] == "TTS"
    assert garen["data"] == {
        "time": 1200,
        "temperature": {"value": "100", "unit": "C"},
        "speed": "soft",
        "direction": "CCW",
    }
    assert schritte[0]["annotations"][0]["data"] == {"description": "1 Zwiebel"}
    assert schritte[2]["annotations"][-1]["name"] == "blend"


@pytest.mark.parametrize(
    ("einstellung", "name", "daten"),
    [
        ({"modus": "kneten", "sekunden": 120}, "dough", {"time": 120}),
        (
            {"modus": "anbraten", "sekunden": 300, "temperatur": 160, "leistung": "intensiv"},
            "browning",
            {"time": 300, "temperature": {"value": "160", "unit": "C"}, "power": "Intense"},
        ),
        (
            {"modus": "dampfgaren", "sekunden": 900, "stufe": "1", "zubehoer": "varoma"},
            "steaming",
            {"time": 900, "speed": "1", "direction": "CW", "accessory": "Varoma"},
        ),
        (
            {"modus": "turbo", "sekunden": 0.5, "impulse": 3},
            "turbo",
            {"time": 0.5, "pulseCount": 3},
        ),
        (
            {"modus": "erwaermen", "temperatur": 65, "stufe": "2"},
            "warm_up",
            {"temperature": {"value": "65", "unit": "C"}, "speed": "2"},
        ),
        ({"modus": "reis"}, "rice_cooker", {}),
    ],
)
def test_alle_modi(einstellung, name, daten):
    vorschlag = ki_antwort()
    vorschlag["schritte"] = [{"text": "Jetzt {einstellung} starten.", "einstellung": einstellung}]
    assert not pruefe_einstellung(Einstellung(**einstellung))
    [markierung] = cookidoo_schritte(vorschlag)[0]["annotations"]
    assert (markierung["type"], markierung["name"], markierung["data"]) == ("MODE", name, daten)


def test_ki_korrigiert_sich():
    schlecht = ki_antwort()
    schlecht["schritte"][1]["einstellung"]["stufe"] = "9"
    antworten = ["kein JSON", json.dumps(schlecht), json.dumps(ki_antwort())]
    verlauf = []

    async def frage(nachrichten):
        verlauf.append(nachrichten[-1]["content"])
        return antworten.pop(0)

    vorschlag = asyncio.run(wandle_um(ORIGINAL, frage))
    assert vorschlag.schritte[1].einstellung.stufe == "sanft"
    assert "höchstens Stufe 6" in verlauf[2]


def test_ablauf_mit_nachgebauten_diensten(tmp_path, monkeypatch, capsys):
    """Tandoor und KI sind lokale Testserver, nur das Anlegen in Cookidoo ist ersetzt."""
    monkeypatch.chdir(tmp_path)
    angelegt = []

    async def tandoor(request):
        assert request.headers["Authorization"] == "Bearer tda_test"
        return web.json_response(TANDOOR)

    async def ki(request):
        assert (await request.json())["model"] == "testmodell"
        inhalt = json.dumps(ki_antwort())
        return web.json_response({"choices": [{"message": {"content": inhalt}}]})

    async def anlegen(datei, *zugang):
        angelegt.append((cookidoo_rezept(datei).name, zugang))
        return "neu-1"

    for name, wert in {
        "TANDOOR_TOKEN": "tda_test",
        "KI_MODELL": "testmodell",
        "COOKIDOO_EMAIL": "a@example.com",
        "COOKIDOO_PASSWORT": "geheim",
    }.items():
        monkeypatch.setenv(name, wert)
    monkeypatch.setattr(cli, "lege_an", anlegen)

    async def starte(func, **werte):
        app = web.Application()
        app.router.add_get("/api/recipe/42/", tandoor)
        app.router.add_post("/v1/chat/completions", ki)
        async with TestServer(app) as server:
            url = str(server.make_url("")).rstrip("/")
            monkeypatch.setenv("TANDOOR_URL", url)
            monkeypatch.setenv("KI_URL", f"{url}/v1")
            return await func(cli.argparse.Namespace(**werte))

    assert asyncio.run(starte(cli.umwandeln, id=42, neu=False)) == 0
    datei = tmp_path / "rezepte" / "42.json"
    assert "20 Min./100°C/Linkslauf/Sanftrührstufe" in datei.with_suffix(".md").read_text()

    monkeypatch.setattr("builtins.input", lambda _: "nein")
    assert asyncio.run(starte(cli.hochladen, datei=datei, nochmal=False)) == 1
    assert angelegt == []

    monkeypatch.setattr("builtins.input", lambda _: "ja")
    assert asyncio.run(starte(cli.hochladen, datei=datei, nochmal=False)) == 0
    assert angelegt == [("Kürbissuppe", ("a@example.com", "geheim", "de", "de-DE"))]
    with pytest.raises(TM7Fehler, match="liegt schon"):
        asyncio.run(starte(cli.hochladen, datei=datei, nochmal=False))
    asyncio.run(starte(cli.umwandeln, id=42, neu=True))
    assert cli.lade(datei).cookidoo_id == "neu-1"
    assert "geheim" not in capsys.readouterr().out
