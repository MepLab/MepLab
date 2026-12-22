# TM7-Umwandler

Liest ein Rezept aus Tandoor, lässt es von einer KI in geführte Schritte für den Thermomix TM7
umwandeln, prüft das Ergebnis mit festen Regeln und legt es nach eurer Freigabe in Cookidoo unter
„Meine Kreationen“ an.

Der übliche Weg ist die Home-Assistant-App, siehe [DOCS.md](DOCS.md). Hier steht, wie man denselben
Code auf der Kommandozeile benutzt und weiterentwickelt.

> Inoffiziell. Cookidoo hat keine öffentliche Schnittstelle, der Zugriff kann jederzeit ausfallen.
> Nur für den privaten Gebrauch mit dem eigenen Konto. Die Prüfregeln ersetzen nicht euren Blick
> auf das Rezept, bevor ihr kocht.

## Einrichten

Mit [uv](https://docs.astral.sh/uv/) in diesem Ordner:

```bash
cp .env.example .env      # ausfüllen
chmod 600 .env
alias tm7='uv run tm7'
```

In `.env` stehen:

| Einstellung | Bedeutung |
| --- | --- |
| `TANDOOR_URL`, `TANDOOR_TOKEN` | Adresse und API-Token von Tandoor |
| `KI_URL`, `KI_MODELL`, `KI_SCHLUESSEL` | Anbieter mit OpenAI-kompatibler Schnittstelle, auch lokal |
| `COOKIDOO_EMAIL`, `COOKIDOO_PASSWORT` | Euer Cookidoo-Konto |

## Benutzen

```bash
tm7 anmeldung                     # Cookidoo-Zugang testen, ändert nichts
tm7 liste Curry                   # Rezepte in Tandoor suchen
tm7 umwandeln 42                  # Vorschlag erstellen: rezepte/42.json und rezepte/42.md
tm7 pruefen rezepte/42.json       # nach eigenen Änderungen erneut prüfen
tm7 hochladen rezepte/42.json     # zeigt das Rezept, fragt nach und legt es an
```

`umwandeln` ändert nichts in Tandoor oder Cookidoo. Solange unter „Muss korrigiert werden“ etwas
steht, verweigert `hochladen` den Dienst.

## Was geprüft wird

- Die Zutatenliste kommt unverändert aus Tandoor, die KI kann keine Mengen darin ändern.
- Jede Zutat kommt in mindestens einem Schritt vor.
- Zeit, Temperatur und Stufe liegen in den Grenzen des Cookidoo-Editors, mit Hitze höchstens
  Stufe 6.
- Warnungen gibt es bei abweichenden Mengen im Text und bei mehr als 2,2 kg Zutaten.

Nicht erkannt werden zum Beispiel falsche Garzeiten. Das bleibt eure Kontrolle.

## Entwickeln

```bash
uv sync
uv run pytest
uv run ruff check .
uv export --no-dev --no-emit-project --no-hashes -o requirements.txt   # nach Änderungen an Paketen
```
