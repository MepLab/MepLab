"""Einstellungen aus der Umgebung und einer optionalen .env-Datei."""

import os
from pathlib import Path

from .fehler import TM7Fehler


def lade_env(pfad: Path = Path(".env")) -> None:
    """Übernimmt KEY=WERT-Zeilen. Bereits gesetzte Variablen haben Vorrang."""
    if not pfad.is_file():
        return
    for zeile in pfad.read_text(encoding="utf-8").splitlines():
        zeile = zeile.strip()
        if not zeile or zeile.startswith("#") or "=" not in zeile:
            continue
        name, wert = zeile.split("=", 1)
        wert = wert.strip()
        if len(wert) >= 2 and wert[0] == wert[-1] and wert[0] in "\"'":
            wert = wert[1:-1]
        os.environ.setdefault(name.strip(), wert)


def pflicht(name: str) -> str:
    wert = os.environ.get(name, "").strip()
    if not wert:
        raise TM7Fehler(f"Die Einstellung {name} fehlt. Bitte in der Datei .env eintragen.")
    return wert


def optional(name: str, standard: str = "") -> str:
    return os.environ.get(name, "").strip() or standard
