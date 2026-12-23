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

## Neue Rezepte

Unter **Rezepte > Hinzufügen** Link, Rezepttext oder Screenshots einfügen, das gelesene Rezept mit dem Original vergleichen und in
Tandoor speichern. Dort steht es so, dass ihr es ohne Thermomix kochen könnt. Die TM7-Fassung prüft
ihr danach und sendet sie an Cookidoo. In Tandoor kommt sie als eigener letzter Schritt dazu.

Am Handy geht es auch über **Teilen > Home Assistant**. Das Rezept steht dann oben unter **Rezepte**.

| Quelle | Was die App lesen kann |
| --- | --- |
| Rezeptseiten | Meist alles. Einzelne Seiten sperren automatische Zugriffe. |
| YouTube | Beschreibung und Untertitel, nicht das Bild. |
| TikTok | Nur den Beschreibungstext. |
| Instagram, Facebook | Nur, wenn der Text ohne Anmeldung sichtbar ist, also oft nichts. |

Klappt ein Link nicht: Text kopieren oder Screenshot hochladen. Für Screenshots muss das KI-Modell
Bilder verstehen.

### Rezepte aus KptnCook

Ohne Konto: Rezept in KptnCook teilen und den Link unter **Rezepte > Hinzufügen > KptnCook** einfügen,
gern mehrere auf einmal. Rezepte ankreuzen und nach Tandoor holen. Danach lassen sie sich wie jedes
andere für den TM7 umwandeln.

Alle Favoriten auf einmal: In der **Konfiguration** der App **KptnCook-E-Mail** und
**KptnCook-Passwort** eintragen, speichern und die App neu starten. Meldet ihr euch bei KptnCook über
Apple oder Google an, setzt dort zuerst unter **Profil > Einstellungen > Mein Konto** ein eigenes
Passwort und tragt die E-Mail ein, die dort steht. Euer Apple- oder Google-Passwort gehört nicht hierher.

Die App merkt sich, was sie schon geholt hat. Neue holt ihr später auf demselben Weg dazu.
KptnCook bietet dafür nichts Offizielles an, es kann also ausfallen, wenn sich dort etwas ändert. Die
Rezepte sind nur für euch gedacht, nicht zum Weiterveröffentlichen. Grundlage ist das freie Werkzeug
[kptncook](https://github.com/ephes/kptncook) (MIT-Lizenz).

### Rezepte aus Cookidoo

**Rezepte > Hinzufügen > Cookidoo-Merkliste** zeigt eure gemerkten Originale zum Ankreuzen. Die App holt
sie nach Tandoor, ohne Doppelte. Mengen und Zutaten kommen direkt aus Cookidoo, die KI schreibt nur die
Schritte für Herd und Ofen um. Bitte vor dem ersten Kochen kurz gegenlesen. Die Schritte mit den
Geräte-Einstellungen stehen in Tandoor getrennt als letzter Schritt „TM7-Fassung“. Für den TM7 öffnet ihr
weiter das Original in Cookidoo.

Ein einzelnes Rezept geht auch über seinen Cookidoo-Link oder über **Nach Tandoor holen** auf seiner
Seite. Dann seht ihr das Ergebnis vor dem Speichern. Die Rezepte sind Abo-Inhalte und nur für euch
gedacht.

## Rezepte ansehen

Ein Tipp auf ein Rezept zeigt Bild, Zutaten und Zubereitung. Bei Rezepten aus Tandoor wechselt ihr oben
zwischen **Rezept** und **Thermomix**. Dort erstellt, prüft und sendet ihr die TM7-Fassung.

## Schlagwörter

**Rezepte > Schlagwörter vergeben** lässt die KI eure Rezepte in Tandoor einordnen, zum Beispiel als
Kuchen, Brot oder Grillen. Welche Wörter sie verwenden darf, legt ihr dort selbst fest. Ihr seht die
Vorschläge durch, tippt an, was passt, und tragt sie ein. Vorhandene Schlagwörter bleiben immer
erhalten. Neue Rezepte bekommen ihre Schlagwörter beim Speichern in Tandoor von selbst. Soll das nicht
passieren, leert die Liste.

## Wochenplan

1. Unter **Woche** auf **Neuer Plan** tippen und eintragen, was im Kühlschrank ist, was ihr euch wünscht
   und wer mitisst. Ein Kleinkind zählt als halbe Portion. Die Angaben merkt sich die App.
2. Auswählen, woher die Gerichte kommen: alle Rezepte aus Tandoor oder nur ein Schlagwort, dazu die
   Cookidoo-Merkliste, eine eigene Cookidoo-Liste oder nichts aus Cookidoo.
3. Der Plan lässt sich jederzeit ändern. Tippt einen Tag an:
   - **Anderes Rezept wählen** oder **KI etwas vorschlagen lassen**, für alle Tage des Gerichts oder nur
     für diesen einen.
   - **Tage ändern** legt fest, an welchen Tagen ihr es esst, oder tauscht es mit dem Nachbargericht.
   - **Frei lassen**, wenn ihr nicht kocht. Die Portionen passen sich immer an.
4. Unter **Rezepte** lässt sich jedes Rezept über **Einplanen** auf einen Tag setzen.

Gebt den Familiengerichten in Tandoor ein Schlagwort wie „Familie“, dann wählt die App es von selbst
vor. Rezepte aus Tandoor rechnet sie auf eure Portionen um. Originale aus Cookidoo haben feste Mengen,
dort steht dabei, wie oft ihr sie kochen müsst.

Für eine Karte im Dashboard gibt es den Sensor `sensor.tm7_wochenplan`: Der Zustand ist das heutige
Gericht, das Attribut `tage` enthält je Tag `datum`, `gericht` und `kochen`.

Ob ein Gericht zum Kleinkind passt und wie voll der Mixtopf wird, schätzt die KI. Prüft beides selbst.

## Einkaufsliste

1. **Einkauf** übernimmt die Gerichte aus dem Wochenplan. Weitere Rezepte und die Portionen stehen unter
   **Rezepte und Portionen**.
2. Abhaken, was schon da ist. Was in Tandoor als vorrätig markiert ist oder im **Grundvorrat**
   steht, ist schon abgehakt.
3. Liste wählen und den Rest senden. Die App merkt sich, was sie eingetragen hat. Von Hand geänderte
   Einträge überschreibt sie nicht, sondern ergänzt sie.
4. Ändert ihr den Plan danach, tippt auf **Liste anpassen** und sendet neu. Die App ändert dann die Mengen
   auf der Liste und nennt, was nicht mehr nötig ist.

Für Bring richtet ihr einmal die Integration **Bring!** ein: **Einstellungen > Geräte & Dienste >
Integration hinzufügen**. Wer sich bei Bring mit Apple, Google oder Facebook anmeldet, legt vorher in
der Bring-App ein Passwort fest. Andere To-do-Listen in Home Assistant gehen auch.

## Was die App darf und was nicht

- In Tandoor legt sie neue Rezepte an, wenn ihr auf den Knopf drückt. An vorhandenen Rezepten ergänzt
  oder erneuert sie nur den Schritt „TM7-Fassung“ und ergänzt Schlagwörter.
- Geteilte Links öffnet sie im Internet, aber nie Adressen im Heimnetz.
- In Cookidoo legt sie nur etwas an oder ändert es, wenn ihr auf den Knopf drückt. Löschen
  kann sie dort nur ein leeres Rezept, das sie selbst gerade angelegt hat und nicht füllen konnte.
- Für den Wochenplan liest sie in Cookidoo die gewählte Liste und deren Rezepte. Dabei ändert sie
  dort nichts.
- In Home Assistant liest sie die vorhandenen Listen und deren offene Einträge. Sie ergänzt, ändert
  oder entfernt Zutaten nur, wenn ihr auf den Knopf drückt. Dazu legt sie den Sensor für den Wochenplan an. Technisch bekommt sie dafür Zugriff auf die Schnittstelle von Home Assistant.
- Rezepttexte, Screenshots und die Angaben zum Wochenplan gehen an den eingetragenen KI-Anbieter.
- Alle angemeldeten Nutzer eures Home Assistant können die App öffnen.
- Zugangsdaten liegen in den Einstellungen der App und damit auch in Home-Assistant-Backups.

Die Prüfregeln erkennen unzulässige Einstellungen und vergessene Zutaten, aber keine falschen
Garzeiten. Lest jedes Rezept vor dem Kochen.

Cookidoo hat keine öffentliche Schnittstelle. Der Zugriff ist inoffiziell und kann ausfallen.
