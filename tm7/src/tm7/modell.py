"""Datenmodell für Originalrezept, Vorschlag der KI und gespeicherte Datei."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

PLATZHALTER = "{einstellung}"


class Streng(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Original(Streng):
    """Rezept aus Tandoor. Die Zutatenzeilen gehen unverändert nach Cookidoo."""

    tandoor_id: int | str  # Cookidoo-Originale haben Kennungen wie "r123"
    name: str
    portionen: float
    zutaten: list[str]
    schritte: list[str]
    warnungen: list[str] = Field(default_factory=list)


class Einstellung(Streng):
    modus: Literal[
        "manuell",
        "kneten",
        "anbraten",
        "dampfgaren",
        "turbo",
        "puerieren",
        "erwaermen",
        "reis",
    ]
    sekunden: float | None = None
    temperatur: int | None = None
    stufe: str | None = None
    linkslauf: bool = False
    leistung: Literal["sanft", "intensiv"] | None = None
    zubehoer: Literal["varoma", "gareinsatz", "varoma_und_gareinsatz"] | None = None
    impulse: int | None = None


class ZutatVerweis(Streng):
    """Verbindet Wörter im Schritt mit einer Zeile der Zutatenliste (ab 1 gezählt)."""

    wort: str
    nr: int


class Schritt(Streng):
    text: str
    einstellung: Einstellung | None = None
    zutaten: list[ZutatVerweis] = Field(default_factory=list)


class Vorschlag(Streng):
    """Antwort der KI. Zutatenmengen fehlen bewusst, sie kommen aus dem Original."""

    arbeitszeit_min: int
    gesamtzeit_min: int
    schritte: list[Schritt]
    hinweise: list[str] = Field(default_factory=list)


class Rezeptdatei(Streng):
    original: Original
    vorschlag: Vorschlag
    cookidoo_id: str | None = None
    bild: str | None = None  # Prüfsumme des zuletzt übertragenen Tandoor-Bilds
