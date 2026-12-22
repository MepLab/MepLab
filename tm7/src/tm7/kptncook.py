"""KptnCook-Favoriten lesen und in normale Rezepte übersetzen.

KptnCook bietet dafür keine offizielle Schnittstelle. Adressen, Kopfzeilen, der allgemeine
App-Schlüssel und die Mengenregel stammen aus dem freien Werkzeug kptncook von Jochen Wersdörfer
(MIT-Lizenz, https://github.com/ephes/kptncook).
"""

import json
import re
from pathlib import Path
from typing import Any

import aiohttp
from pydantic import ValidationError
from yarl import URL

from . import config
from .eingang import Normalrezept
from .fehler import TM7Fehler
from .quelle import LINK, sitzung

ADRESSE = "https://mobile.kptncook.com"
# Gilt für alle Nutzer und steht so in der Anleitung des Werkzeugs. Kein persönlicher Zugang.
APP_SCHLUESSEL = "6q7QNKy-oIgk-IMuWisJ-jfN7s6"
KOPF = {
    "Accept": "application/vnd.kptncook.mobile-v8+json",
    "User-Agent": "Platform/Android/12.0.1 App/7.10.1",
    "hasIngredients": "yes",
}
BILDQUELLEN = ("d2am1qai33sroc.cloudfront.net", "images.kptncook.com")
SPRACHEN = ("de", "en", "es", "fr", "pt")
# Mengen gelten bei KptnCook je Portion.
PORTIONEN = 2
JE_ANFRAGE = 50
OID = re.compile(r"[0-9a-fA-F]{24}")
UID = re.compile(r"[0-9a-zA-Z]{7,8}")
UNERWARTET = "KptnCook antwortet anders als erwartet. Vielleicht hat sich dort etwas geändert."


class Abgelehnt(TM7Fehler):
    """Die Anmeldung gilt nicht oder nicht mehr."""


class KptnCook:
    def __init__(self, session: aiohttp.ClientSession, email: str, passwort: str) -> None:
        self._session = session
        self._zugang = {"email": email, "password": passwort}
        self._url = config.optional("KPTNCOOK_URL", ADRESSE)
        self._token = ""

    async def _anfrage(self, art: str, pfad: str, **mehr: Any) -> Any:
        kopf = KOPF | ({"Token": self._token} if self._token else {})
        kopf |= mehr.pop("headers", {})
        try:
            async with self._session.request(
                art,
                f"{self._url}{pfad}",
                headers=kopf,
                timeout=aiohttp.ClientTimeout(total=120),
                **mehr,
            ) as antwort:
                if antwort.status in (401, 403):
                    raise Abgelehnt("KptnCook lehnt den Zugriff ab.")
                if antwort.status >= 400:
                    raise TM7Fehler(f"KptnCook meldet Fehler {antwort.status}.")
                return await antwort.json(content_type=None)
        except ValueError as e:
            raise TM7Fehler(UNERWARTET) from e
        except (aiohttp.ClientError, TimeoutError) as e:
            # Der Fehlertext kann die Adresse samt Schlüssel enthalten.
            raise TM7Fehler("KptnCook ist nicht erreichbar.") from e

    async def melde_an(self) -> None:
        self._token = ""
        try:
            daten = await self._anfrage(
                "POST", "/auth/login", json=self._zugang, headers={"kptnkey": APP_SCHLUESSEL}
            )
        except Abgelehnt as e:
            raise Abgelehnt(
                "KptnCook nimmt E-Mail oder Passwort nicht an. Meldest du dich dort über Apple oder "
                "Google an, setz in KptnCook unter „Mein Konto“ ein eigenes Passwort und nimm die "
                "E-Mail, die dort steht."
            ) from e
        token = daten.get("accessToken") if isinstance(daten, dict) else None
        if not isinstance(token, str) or not re.fullmatch(r"[\x21-\x7e]{1,8192}", token):
            raise TM7Fehler(UNERWARTET)
        self._token = token

    async def favoriten(self) -> list[dict[str, Any]]:
        """Alle Favoriten als vollständige Rezepte, wie KptnCook sie liefert."""
        frage = {"kptnkey": APP_SCHLUESSEL, "lang": "de", "store": "de"}
        neu = not self._token
        if neu:
            await self.melde_an()
        try:
            daten = await self._anfrage("GET", "/accounts/me/favorites", params=frage)
        except Abgelehnt:
            if neu:
                raise
            await self.melde_an()  # Der gemerkte Zugang war abgelaufen.
            daten = await self._anfrage("GET", "/accounts/me/favorites", params=frage)
        kennungen = finde_kennungen(daten)
        rezepte = await self.suche(kennungen)
        if kennungen and not rezepte:
            raise TM7Fehler(UNERWARTET)
        return rezepte

    async def suche(self, kennungen: list[dict[str, str]]) -> list[dict[str, Any]]:
        """Vollständige Rezepte zu Kennungen. Dafür braucht es kein Konto."""
        rezepte: dict[str, dict[str, Any]] = {}
        for i in range(0, len(kennungen), JE_ANFRAGE):
            teil = await self._anfrage(
                "POST",
                "/recipes/search",
                params={"kptnkey": APP_SCHLUESSEL},
                json=kennungen[i : i + JE_ANFRAGE],
            )
            if not isinstance(teil or [], list):
                raise TM7Fehler(UNERWARTET)
            rezepte |= {k: r for r in teil or [] if (k := rezept_kennung(r))}
        return list(rezepte.values())


def _favoritenliste(daten: Any, tiefe: int = 0) -> list[Any] | None:
    if isinstance(daten, list):
        return daten
    if isinstance(daten, dict) and tiefe < 5:
        for name in ("favorites", "items", "recipes", "data", "results"):
            if name in daten:
                return _favoritenliste(daten[name], tiefe + 1)
    return None


def _kennung(wert: Any, tiefe: int = 0) -> dict[str, str] | None:
    if isinstance(wert, str):
        if OID.fullmatch(wert):
            return {"identifier": wert}
        return {"uid": wert} if UID.fullmatch(wert) else None
    if isinstance(wert, dict) and tiefe < 5:
        for name in ("identifier", "uid", "_id", "id", "$oid", "recipeId", "recipe_id", "recipe"):
            if fund := _kennung(wert.get(name), tiefe + 1):
                return fund
    return None


def finde_kennungen(daten: Any) -> list[dict[str, str]]:
    eintraege = _favoritenliste(daten)
    if eintraege is None:
        raise TM7Fehler(UNERWARTET)
    funde = [f for e in eintraege if (f := _kennung(e))]
    if eintraege and not funde:
        raise TM7Fehler(UNERWARTET)
    return [f for i, f in enumerate(funde) if f not in funde[:i]]


def ist_link(adresse: str | None) -> bool:
    try:
        host = URL(adresse or "").host or ""
    except ValueError:
        return False
    return host == "kptncook.com" or host.endswith(".kptncook.com")


def finde_links(text: str) -> list[str]:
    funde = (t.rstrip(").,;!") for t in LINK.findall(text))
    return list(dict.fromkeys(f for f in funde if ist_link(f)))


def _aus_link(ziel: URL) -> dict[str, str] | None:
    """https://share.kptncook.com/abc12345 oder .../recipe/pinterest/Titel/abc12345"""
    teile = [t for t in ziel.path.split("/") if t]
    einzeln = ziel.host in ("share.kptncook.com", "mobile.kptncook.com")
    if einzeln and teile and (len(teile) <= 2 or teile[:2] == ["recipe", "pinterest"]):
        return _kennung(teile[-1])
    return None


async def kennung_zu_link(link: str) -> dict[str, str] | None:
    """Liest die Kennung aus dem Link oder aus der Seite, auf die er weiterleitet."""
    ziel = URL(link)
    async with sitzung() as netz:
        for _ in range(5):
            if fund := _aus_link(ziel):
                return fund
            if not ist_link(str(ziel)):
                return None
            try:
                async with netz.get(ziel, allow_redirects=False) as antwort:
                    weiter = antwort.headers.get("Location")
            except (aiohttp.ClientError, TimeoutError) as e:
                raise TM7Fehler("KptnCook ist nicht erreichbar.") from e
            if not weiter:
                return None
            ziel = ziel.join(URL(weiter))
    return None


def rezept_kennung(rezept: Any) -> str | None:
    kennung = rezept.get("_id") if isinstance(rezept, dict) else None
    if isinstance(kennung, dict):
        kennung = kennung.get("$oid")
    return kennung if isinstance(kennung, str) and OID.fullmatch(kennung) else None


def text(wert: Any) -> str:
    """Texte kommen als Zeichenkette, je Sprache oder dazu noch in Ein- und Mehrzahl."""
    if isinstance(wert, str):
        return wert.strip()
    if isinstance(wert, dict):
        for name in (*SPRACHEN, "singular", "plural", "uncountable"):
            if fund := text(wert.get(name)):
                return fund
    return ""


def name(rezept: dict[str, Any]) -> str:
    return text(rezept.get("localizedTitle") or rezept.get("title")) or "Rezept ohne Namen"


def link(rezept: dict[str, Any]) -> str:
    uid = rezept.get("uid")
    kurz = uid if isinstance(uid, str) and UID.fullmatch(uid) else rezept_kennung(rezept)
    return f"https://share.kptncook.com/{kurz}"


def bildadresse(rezept: dict[str, Any]) -> str | None:
    bilder = [b for b in rezept.get("imageList") or [] if isinstance(b, dict) and b.get("url")]
    bild = next((b for b in bilder if b.get("type") == "cover"), bilder[0] if bilder else None)
    if bild is None:
        return None
    try:
        adresse = URL(bild["url"]).with_scheme("https")
    except (TypeError, ValueError):
        return None
    # Nur KptnCook selbst bekommt den Schlüssel.
    return (
        str(adresse.update_query(kptnkey=APP_SCHLUESSEL)) if adresse.host in BILDQUELLEN else None
    )


def _minuten(uhr: Any) -> str:
    uhr = uhr if isinstance(uhr, dict) else {}
    von, bis = uhr.get("minOrExact"), uhr.get("max")
    if von and bis and von != bis:
        return f"{von} bis {bis} Min."
    if von or bis:
        return f"{von or bis} Min."
    return "einige Min."


def _schritt(schritt: dict[str, Any]) -> str:
    uhren = iter(schritt.get("timers") or [])
    satz = re.sub(r"<timer>\.?", lambda _: _minuten(next(uhren, None)), text(schritt.get("title")))
    return satz.strip()


def _zeit(wert: Any) -> int | None:
    return wert if isinstance(wert, int) and wert >= 0 else None


def uebersetze(rezept: dict[str, Any]) -> Normalrezept:
    """Ohne KI: Mengen und Schritte kommen genau so an, wie KptnCook sie liefert."""
    portionen = rezept.get("fixedPortionCount") or PORTIONEN
    try:
        zutaten = []
        for z in rezept["ingredients"]:
            d = z["ingredient"]
            titel = next(
                (
                    t
                    for f in ("uncountableTitle", "localizedTitle", "numberTitle", "title")
                    if (t := text(d.get(f)))
                ),
                "",
            )
            if titel:
                menge = z.get("quantity")
                zutaten.append(
                    {
                        "menge": round(menge * portionen, 2) if menge else None,
                        "einheit": z.get("measure") or "",
                        "name": titel,
                    }
                )
        return Normalrezept.model_validate(
            {
                "name": name(rezept)[:128],
                "beschreibung": text(rezept.get("authorComment")),
                "portionen": portionen,
                "arbeitszeit_min": _zeit(rezept.get("preparationTime")),
                "wartezeit_min": _zeit(rezept.get("cookingTime")),
                "zutaten": zutaten,
                "schritte": [s for r in rezept["steps"] if (s := _schritt(r))],
                "eignung": "teilweise",
                "eignung_grund": "",  # Prüft erst die Umwandlung,
            }
        )
    except (KeyError, TypeError, AttributeError, ValidationError) as e:
        raise TM7Fehler(
            "Dieses Rezept ist bei KptnCook unvollständig oder anders aufgebaut."
        ) from e


def als_text(rezept: Normalrezept) -> str:
    """Vorlage für die KI, falls jemand das Rezept korrigieren lässt."""
    zutaten = [
        " ".join(t for t in (f"{z.menge:g}" if z.menge else "", z.einheit, z.name) if t)
        for z in rezept.zutaten
    ]
    kopf = [rezept.name, f"Für {rezept.portionen} Portionen"]
    return "\n".join([*kopf, *zutaten, *rezept.schritte])


def lies_merkliste(pfad: Path) -> dict[str, int]:
    """Welches KptnCook-Rezept schon als welches Tandoor-Rezept gespeichert ist."""
    try:
        return json.loads(pfad.read_text(encoding="utf-8")) if pfad.is_file() else {}
    except ValueError:
        return {}
