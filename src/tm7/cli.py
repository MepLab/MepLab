"""Befehle: liste, umwandeln, pruefen, hochladen, anmeldung."""

import argparse
import asyncio
import sys
from pathlib import Path

import aiohttp
from pydantic import ValidationError

from . import config
from .anzeige import vorschau
from .cookidoo import lege_an, teste_anmeldung
from .fehler import TM7Fehler
from .ki import ki_verbindung, wandle_um
from .modell import Rezeptdatei
from .regeln import pruefe
from .tandoor import Tandoor

ORDNER = Path("rezepte")


def speichere(datei: Rezeptdatei, pfad: Path) -> tuple[list[str], list[str]]:
    """Schreibt JSON und Vorschau nebeneinander und liefert das Prüfergebnis."""
    fehler, warnungen = pruefe(datei.original, datei.vorschlag)
    pfad.parent.mkdir(parents=True, exist_ok=True)
    pfad.write_text(datei.model_dump_json(indent=2) + "\n", encoding="utf-8")
    pfad.with_suffix(".md").write_text(vorschau(datei, fehler, warnungen), encoding="utf-8")
    return fehler, warnungen


def lade(pfad: Path) -> Rezeptdatei:
    try:
        return Rezeptdatei.model_validate_json(pfad.read_text(encoding="utf-8"))
    except OSError as e:
        raise TM7Fehler(f"{pfad} lässt sich nicht lesen.") from e
    except ValidationError as e:
        raise TM7Fehler(f"{pfad} ist keine gültige Rezeptdatei:\n{e}") from e


def cookidoo_zugang() -> tuple[str, str, str, str]:
    return (
        config.pflicht("COOKIDOO_EMAIL"),
        config.pflicht("COOKIDOO_PASSWORT"),
        config.optional("COOKIDOO_LAND", "de"),
        config.optional("COOKIDOO_SPRACHE", "de-DE"),
    )


def tandoor(session: aiohttp.ClientSession) -> Tandoor:
    return Tandoor(session, config.pflicht("TANDOOR_URL"), config.pflicht("TANDOOR_TOKEN"))


async def liste(args: argparse.Namespace) -> int:
    async with aiohttp.ClientSession() as session:
        treffer = await tandoor(session).suche(args.suche)
    for nr, name in treffer:
        print(f"{nr:>6}  {name}")
    if not treffer:
        print("Keine Rezepte gefunden.")
    return 0


async def umwandeln(args: argparse.Namespace) -> int:
    pfad = ORDNER / f"{args.id}.json"
    if pfad.exists() and not args.neu:
        raise TM7Fehler(f"{pfad} gibt es schon. Mit --neu wird die Datei ersetzt.")
    async with aiohttp.ClientSession() as session:
        frage = ki_verbindung(
            session,
            config.pflicht("KI_URL"),
            config.pflicht("KI_MODELL"),
            config.optional("KI_SCHLUESSEL"),
        )
        original = await tandoor(session).rezept(args.id)
        print(f"Wandle „{original.name}“ um ...", file=sys.stderr)
        vorschlag = await wandle_um(original, frage)
    # Eine schon vergebene Cookidoo-ID bleibt erhalten, sonst entstünde ein Duplikat.
    alte_id = lade(pfad).cookidoo_id if pfad.exists() else None
    datei = Rezeptdatei(original=original, vorschlag=vorschlag, cookidoo_id=alte_id)
    fehler, warnungen = speichere(datei, pfad)
    print(vorschau(datei, fehler, warnungen))
    print(f"Gespeichert: {pfad} und {pfad.with_suffix('.md')}")
    return 1 if fehler else 0


async def pruefen(args: argparse.Namespace) -> int:
    datei = lade(args.datei)
    fehler, warnungen = speichere(datei, args.datei)
    print(vorschau(datei, fehler, warnungen))
    return 1 if fehler else 0


async def hochladen(args: argparse.Namespace) -> int:
    datei = lade(args.datei)
    fehler, warnungen = pruefe(datei.original, datei.vorschlag)
    print(vorschau(datei, fehler, warnungen))
    if fehler:
        raise TM7Fehler("Das Rezept hat noch Fehler und wird nicht hochgeladen.")
    if datei.cookidoo_id and not args.nochmal:
        raise TM7Fehler(
            f"Das Rezept liegt schon in Cookidoo ({datei.cookidoo_id}). "
            "Mit --nochmal wird ein zweites angelegt."
        )
    zugang = cookidoo_zugang()
    if input("In Cookidoo anlegen? (ja/nein) ").strip().lower() != "ja":
        print("Abgebrochen, nichts wurde hochgeladen.")
        return 1
    datei.cookidoo_id = await lege_an(datei, *zugang)
    speichere(datei, args.datei)
    print(f"Angelegt: „{datei.original.name}“ steht in Cookidoo unter „Meine Kreationen“.")
    return 0


async def anmeldung(_args: argparse.Namespace) -> int:
    await teste_anmeldung(*cookidoo_zugang())
    print("Die Anmeldung bei Cookidoo funktioniert.")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(prog="tm7", description="Tandoor-Rezepte für den TM7")
    befehle = parser.add_subparsers(required=True)

    p = befehle.add_parser("liste", help="Rezepte in Tandoor suchen")
    p.add_argument("suche", nargs="?", default="")
    p.set_defaults(func=liste)
    p = befehle.add_parser("umwandeln", help="Rezept umwandeln und als Datei speichern")
    p.add_argument("id", type=int, help="Nummer aus „tm7 liste“")
    p.add_argument("--neu", action="store_true", help="vorhandene Datei ersetzen")
    p.set_defaults(func=umwandeln)
    p = befehle.add_parser("pruefen", help="geänderte Datei erneut prüfen")
    p.add_argument("datei", type=Path)
    p.set_defaults(func=pruefen)
    p = befehle.add_parser("anmeldung", help="Cookidoo-Anmeldung testen, ändert nichts")
    p.set_defaults(func=anmeldung)
    p = befehle.add_parser("hochladen", help="geprüftes Rezept in Cookidoo anlegen")
    p.add_argument("datei", type=Path)
    p.add_argument("--nochmal", action="store_true", help="trotz früherem Hochladen neu anlegen")
    p.set_defaults(func=hochladen)

    args = parser.parse_args()
    config.lade_env()
    try:
        sys.exit(asyncio.run(args.func(args)))
    except TM7Fehler as e:
        sys.exit(f"Fehler: {e}")
