# TM7-Rezepte

Sucht Rezepte in eurem Tandoor, lässt sie von einer KI für den Thermomix TM7 umwandeln, prüft sie
mit festen Regeln und legt sie nach eurer Freigabe in Cookidoo unter „Meine Kreationen“ an.

## Einrichten

1. Unter **Einstellungen > Apps > TM7-Rezepte** den Reiter **Konfiguration** öffnen und die
   Zugänge eintragen.
2. Speichern und die App neu starten.
3. **Benutzeroberfläche öffnen**. Fehlt noch etwas, steht es oben auf der Seite.

Adressen für **KI-Adresse** (OpenAI-kompatible Schnittstelle):

| Anbieter | Adresse |
| --- | --- |
| OpenAI | `https://api.openai.com/v1` |
| Anthropic | `https://api.anthropic.com/v1` |
| Google Gemini | `https://generativelanguage.googleapis.com/v1beta/openai` |
| OpenRouter | `https://openrouter.ai/api/v1` |
| Ollama im Heimnetz | `http://<Adresse>:11434/v1` |

Ein Chat-Abo reicht nicht, ihr braucht einen API-Schlüssel. Abgerechnet wird nach Verbrauch.

## Einkaufsliste

1. **Einkaufsliste erstellen** öffnen, Rezepte und Portionen wählen.
2. Abhaken, was schon da ist. Was in Tandoor als vorrätig markiert ist oder im **Grundvorrat**
   steht, ist schon abgehakt.
3. Liste wählen und den Rest senden.

Für Bring richtet ihr einmal die Integration **Bring!** ein: **Einstellungen > Geräte & Dienste >
Integration hinzufügen**. Wer sich bei Bring mit Apple, Google oder Facebook anmeldet, legt vorher in
der Bring-App ein Passwort fest. Andere To-do-Listen in Home Assistant gehen auch.

## Was die App darf und was nicht

- Tandoor liest sie nur.
- In Cookidoo legt sie nur etwas an oder ändert es, wenn ihr auf den Knopf drückt. Löschen
  kann sie dort nur ein leeres Rezept, das sie selbst gerade angelegt hat und nicht füllen konnte.
- In Home Assistant liest sie die vorhandenen Listen und trägt Zutaten ein, wenn ihr auf den Knopf
  drückt. Technisch bekommt sie dafür Zugriff auf die Schnittstelle von Home Assistant.
- Der Rezepttext geht zur Umwandlung an den eingetragenen KI-Anbieter.
- Alle angemeldeten Nutzer eures Home Assistant können die App öffnen.
- Zugangsdaten liegen in den Einstellungen der App und damit auch in Home-Assistant-Backups.

Die Prüfregeln erkennen unzulässige Einstellungen und vergessene Zutaten, aber keine falschen
Garzeiten. Lest jedes Rezept vor dem Kochen.

Cookidoo hat keine öffentliche Schnittstelle. Der Zugriff ist inoffiziell und kann ausfallen.
