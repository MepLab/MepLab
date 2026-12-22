"""Gemeinsames für Kommandozeile und Oberfläche: Verbindungen und Rezeptdateien."""

from pathlib import Path

import aiohttp
from pydantic import ValidationError

from . import config
from .anzeige import vorschau
from .fehler import TM7Fehler
from .ki import Frage, ki_verbindung
from .modell import Rezeptdatei
from .regeln import pruefe
from .tandoor import Tandoor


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


def ki(session: aiohttp.ClientSession) -> Frage:
    return ki_verbindung(
        session,
        config.pflicht("KI_URL"),
        config.pflicht("KI_MODELL"),
        config.optional("KI_SCHLUESSEL"),
    )
