"""Rezepttexte aus dem Netz holen: Rezeptseiten, YouTube, TikTok und andere."""

import asyncio
import html
import ipaddress
import json
import re
import socket
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any

import aiohttp
from aiohttp.abc import AbstractResolver
from aiohttp.resolver import DefaultResolver
from yarl import URL
from youtube_transcript_api import YouTubeTranscriptApi

from .fehler import TM7Fehler

MAX_BYTES = 8_000_000
MAX_TEXT = 40_000
KOPF = {
    "User-Agent": "Mozilla/5.0 (compatible; TM7-Rezepte)",
    "Accept-Language": "de-DE,de;q=0.9,en;q=0.5",
}
AUSWEG = "Kopier stattdessen den Rezepttext hierher oder lade einen Screenshot hoch."
SOZIAL = ("instagram.com", "facebook.com", "fb.watch", "threads.net", "threads.com", "x.com")
YOUTUBE = re.compile(
    r"^https?://(?:www\.|m\.)?(?:youtu\.be/|youtube\.com/(?:shorts/|live/|embed/|watch\?(?:.*&)?v=))"
    r"([\w-]{11})"
)
LINK = re.compile(r"https?://[^\s<>\"']+")
FELDER = (
    "name",
    "description",
    "recipeYield",
    "prepTime",
    "cookTime",
    "totalTime",
    "recipeIngredient",
    "recipeInstructions",
)


@dataclass
class Fund:
    text: str
    bild: str | None = None


class NurOeffentlich(AbstractResolver):
    """Ein geteilter Link darf nicht auf Geräte im Heimnetz zeigen."""

    def __init__(self) -> None:
        self._innen = DefaultResolver()

    async def resolve(self, host: str, port: int = 0, family: Any = socket.AF_INET) -> list:
        ziele = await self._innen.resolve(host, port, family)
        if not all(oeffentlich(z["host"]) for z in ziele):
            raise OSError("Adresse liegt im Heimnetz")
        return ziele

    async def close(self) -> None:
        await self._innen.close()


def oeffentlich(adresse: str) -> bool:
    return ipaddress.ip_address(adresse.split("%")[0]).is_global


def finde_link(text: str) -> str | None:
    treffer = LINK.search(text or "")
    return treffer[0].rstrip(").,;!") if treffer else None


def sitzung() -> aiohttp.ClientSession:
    return aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(resolver=NurOeffentlich()),
        timeout=aiohttp.ClientTimeout(total=30),
        headers=KOPF,
    )


async def lade(netz: aiohttp.ClientSession, adresse: str | URL, **mehr: Any) -> tuple[bytes, str]:
    """Liefert Inhalt und Zeichensatz. Prüft jede Weiterleitung."""
    ziel = URL(adresse)
    try:
        for _ in range(6):
            if ziel.scheme not in ("http", "https") or not ziel.host:
                raise TM7Fehler("Das ist kein gültiger Link.")
            if re.fullmatch(r"[\d.]+|.*:.*", ziel.host) and not oeffentlich(ziel.host):
                raise TM7Fehler("Links ins Heimnetz öffnet die App nicht.")
            async with netz.get(ziel, allow_redirects=False, **mehr) as r:
                if r.status in (301, 302, 303, 307, 308) and "Location" in r.headers:
                    ziel = ziel.join(URL(r.headers["Location"]))
                    continue
                if r.status >= 400:
                    raise TM7Fehler(
                        f"Die Seite {ziel.host} lässt sich nicht lesen (Fehler {r.status}). {AUSWEG}"
                    )
                inhalt = bytearray()
                async for stueck in r.content.iter_chunked(65536):
                    inhalt += stueck
                    if len(inhalt) > MAX_BYTES:
                        raise TM7Fehler("Die Seite ist zu groß.")
                return bytes(inhalt), r.charset or "utf-8"
    except (aiohttp.ClientError, TimeoutError, ValueError) as e:
        raise TM7Fehler(f"Der Link lässt sich nicht öffnen: {e or 'Zeitüberschreitung'}") from e
    raise TM7Fehler("Der Link leitet zu oft weiter.")


STUMM = {"script", "style", "noscript", "svg", "template", "nav", "footer", "select"}


class _Leser(HTMLParser):
    """Sammelt sichtbaren Text, og:-Angaben und eingebettete Rezeptdaten."""

    def __init__(self) -> None:
        super().__init__()
        self.text: list[str] = []
        self.meta: dict[str, str] = {}
        self.daten: list[str] = []
        self.titel = ""
        self._stumm: list[str] = []
        self._ziel = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "meta":
            self.meta.setdefault(a.get("property") or a.get("name", ""), a.get("content", ""))
        elif tag == "title" and not self._stumm:
            self._ziel = "titel"
        elif tag in STUMM:
            self._stumm.append(tag)
            if tag == "script" and "ld+json" in a.get("type", ""):
                self._ziel = "daten"
                self.daten.append("")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._stumm:
            while self._stumm.pop() != tag:
                pass
            self._ziel = ""
        elif tag == "title":
            self._ziel = ""

    def handle_data(self, data: str) -> None:
        if self._ziel == "daten":
            self.daten[-1] += data
        elif self._ziel == "titel":
            self.titel += data
        elif not self._stumm and data.strip():
            self.text.append(" ".join(data.split()))


def _rezepte(daten: Any) -> list[dict[str, Any]]:
    if isinstance(daten, list):
        return [r for d in daten for r in _rezepte(d)]
    if not isinstance(daten, dict):
        return []
    art = daten.get("@type")
    if "Recipe" in (art if isinstance(art, list) else [art]):
        return [daten]
    return _rezepte(daten.get("@graph")) + _rezepte(daten.get("mainEntity"))


def _bildadresse(wert: Any) -> str | None:
    if isinstance(wert, list):
        return _bildadresse(wert[0]) if wert else None
    if isinstance(wert, dict):
        return _bildadresse(wert.get("url") or wert.get("contentUrl"))
    return wert if isinstance(wert, str) and wert else None


def lies_html(quelltext: str, adresse: str) -> Fund:
    leser = _Leser()
    leser.feed(quelltext)
    bild = leser.meta.get("og:image") or None
    for block in leser.daten:
        try:
            # Manche Seiten setzen Zeilenumbrüche mitten in Texte, streng wäre das kein JSON.
            gefunden = _rezepte(json.loads(block, strict=False))
        except ValueError:
            continue
        for rezept in gefunden:
            if rezept.get("recipeIngredient") and rezept.get("recipeInstructions"):
                angaben = {f: rezept[f] for f in FELDER if rezept.get(f)}
                text = html.unescape(json.dumps(angaben, ensure_ascii=False, indent=1))
                bild = _bildadresse(rezept.get("image")) or bild
                return Fund(text[:MAX_TEXT], _voll(bild, adresse))
    kopf = [
        leser.titel.strip(),
        leser.meta.get("og:title", ""),
        leser.meta.get("og:description", ""),
    ]
    if (URL(adresse).host or "").endswith(SOZIAL):
        text = "\n".join(dict.fromkeys(t for t in kopf if t))
        if len(leser.meta.get("og:description", "")) < 150:
            raise TM7Fehler(
                f"Dieser Beitrag gibt seinen Text nicht ohne Anmeldung heraus. {AUSWEG}"
            )
    else:
        text = "\n".join([*dict.fromkeys(t for t in kopf if t), *leser.text])
    return Fund(text[:MAX_TEXT], _voll(bild, adresse))


def _voll(bild: str | None, adresse: str) -> str | None:
    try:
        return str(URL(adresse).join(URL(bild))) if bild else None
    except ValueError:
        return None


def _untertitel(kennung: str) -> str:
    api = YouTubeTranscriptApi()
    for spur in api.list(kennung):  # Die Bibliothek nennt handgeschriebene Untertitel zuerst.
        return " ".join(s.text for s in spur.fetch())
    return ""


async def lies_youtube(netz: aiohttp.ClientSession, kennung: str) -> Fund:
    """Titel, Beschreibung und Untertitel. Was nur im Bild zu sehen ist, fehlt."""
    inhalt, _ = await lade(
        netz, f"https://www.youtube.com/watch?v={kennung}", cookies={"SOCS": "CAI"}
    )
    seite = inhalt.decode("utf-8", "replace")
    teile = []
    start = re.search(r"ytInitialPlayerResponse\s*=\s*(?=\{)", seite)
    if start:
        try:
            daten = json.JSONDecoder().raw_decode(seite, start.end())[0].get("videoDetails", {})
            teile += [daten.get("title", ""), daten.get("shortDescription", "")]
        except ValueError:
            pass
    try:
        gesprochen = await asyncio.to_thread(_untertitel, kennung)
    except Exception:  # noqa: BLE001 - viele eigene Fehlerarten, die Beschreibung reicht oft
        gesprochen = ""
    if gesprochen:
        teile += ["Gesprochener Text (Untertitel):", gesprochen]
    text = "\n".join(t for t in teile if t)
    if len(text) < 100:
        raise TM7Fehler(f"YouTube liefert zu diesem Video keinen Text. {AUSWEG}")
    return Fund(text[:MAX_TEXT], f"https://i.ytimg.com/vi/{kennung}/hqdefault.jpg")


async def lies_tiktok(netz: aiohttp.ClientSession, link: str) -> Fund:
    ziel = URL("https://www.tiktok.com/oembed").with_query(url=link)
    try:
        daten = json.loads((await lade(netz, ziel))[0])
        text, bild = str(daten["title"]), daten.get("thumbnail_url")
    except (ValueError, KeyError, TypeError) as e:
        raise TM7Fehler(f"TikTok liefert zu diesem Video keinen Text. {AUSWEG}") from e
    return Fund(text[:MAX_TEXT], bild)


async def lies_link(link: str) -> Fund:
    async with sitzung() as netz:
        if treffer := YOUTUBE.match(link):
            return await lies_youtube(netz, treffer[1])
        try:
            anbieter = URL(link).host or ""
        except ValueError as e:
            raise TM7Fehler("Das ist kein gültiger Link.") from e
        if anbieter.endswith("tiktok.com"):
            return await lies_tiktok(netz, link)
        inhalt, zeichensatz = await lade(netz, link)
        try:
            quelltext = inhalt.decode(zeichensatz, "replace")
        except LookupError:
            quelltext = inhalt.decode("utf-8", "replace")
        return lies_html(quelltext, link)


async def lade_bild(adresse: str) -> bytes:
    async with sitzung() as netz:
        return (await lade(netz, adresse))[0]
