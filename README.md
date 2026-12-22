# TM7-Umwandler

Liest ein Rezept aus Tandoor, lässt es von einer KI in geführte Schritte für den Thermomix TM7
umwandeln, prüft das Ergebnis mit festen Regeln und legt es nach eurer Freigabe in Cookidoo unter
„Meine Kreationen“ an.

Das ist Etappe 1 des Projekts: ein Skript zum Ausprobieren. Oberfläche und Home-Assistant-App
bauen später auf demselben Code auf.

> Inoffiziell. Cookidoo hat keine öffentliche Schnittstelle, der Zugriff kann jederzeit ausfallen.
> Nur für den privaten Gebrauch mit dem eigenen Konto. Die Prüfregeln ersetzen nicht euren Blick
> auf das Rezept, bevor ihr kocht.

## Einrichten

Auf einer Maschine mit Docker, die Tandoor erreicht:

```bash
git clone -b claude/project-thread-0a70bg https://github.com/MepLab/MepLab.git tm7
cd tm7
cp .env.example .env      # ausfüllen
chmod 600 .env
mkdir -p rezepte
docker build -t tm7 .
alias tm7='docker run --rm -it --user "$(id -u):$(id -g)" -v "$PWD:/daten" tm7'
```

Den Alias im Ordner `tm7` benutzen. Ohne Docker geht es mit [uv](https://docs.astral.sh/uv/):
`uv run tm7 ...`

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
```
