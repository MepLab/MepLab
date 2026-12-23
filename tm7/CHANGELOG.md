# 0.12.2

- Gibt es ein Schlagwort in Tandoor schon klein geschrieben, nimmt die App dieses und legt kein zweites an.

# 0.12.1

- Lässt die KI beim Vergeben der Schlagwörter ein Rezept aus, fragt die App nach. Rezepte ohne Vorschlag
  stehen mit in der Liste und lassen sich selbst einordnen.

# 0.12.0

- Die KI vergibt Schlagwörter in Tandoor, zum Beispiel Kuchen, Brot oder Grillen: für vorhandene Rezepte
  unter **Rezepte > Schlagwörter vergeben** nach dem Durchsehen, für neue gleich beim Speichern. Die
  Liste der Schlagwörter ist änderbar, vorhandene bleiben erhalten.
- Nach Tandoor geholte Cookidoo-Rezepte stehen in der Rezeptliste nur noch einmal. Das Original bleibt
  über „Thermomix“ erreichbar.
- Die Rezeptliste zeigt alle Rezepte aus Tandoor, nicht nur die ersten 50.

# 0.11.1

- Ein Tipp auf ein Rezept zeigt jetzt das ganze Rezept mit Bild, Zutaten und Zubereitung.
- Rezepte von der Cookidoo-Merkliste lassen sich nach Tandoor holen. Die KI schreibt die Schritte so um,
  dass sie ohne Thermomix gelingen, das Original bleibt in Cookidoo.

# 0.10.1

- Rezepte aus KptnCook lassen sich unter **Rezepte > Hinzufügen** nach Tandoor holen, mit Bild und ohne
  Doppelte: über geteilte Links ohne Konto, oder alle Favoriten mit den zwei neuen Feldern für das
  KptnCook-Konto in der Konfiguration.

# 0.9.1

- Kein doppelter Abstand mehr unter den Reitern in der Home-Assistant-App auf dem iPhone.

# 0.9.0

- Neuer Aufbau mit den Reitern Woche, Rezepte und Einkauf. Die App startet mit der Woche.
- Ein Tipp auf einen Tag öffnet alles zum Gericht: ersetzen, Tage ändern, frei lassen, in Cookidoo öffnen.
- Alle Rezepte aus Tandoor und Cookidoo mit Bildern, Suche und Filter. Von dort lassen sie sich einplanen.
- Der Einkauf übernimmt den Wochenplan von selbst und trennt, was fehlt, was auf der Liste steht und was
  da ist.

# 0.8.0

- Rezeptbilder aus Tandoor und Cookidoo in der Rezeptwahl, in der Suche und im Wochenplan.
- Das Fenster zur Rezeptwahl schließt beim Klick daneben. „Schließen“ und die Suche bleiben beim Scrollen
  sichtbar.

# 0.7.0

- Zweimal Senden trägt nichts mehr doppelt ein. Die App ändert ihre eigenen Mengen auf der Liste und
  lässt Einträge anderer stehen.
- Nach einer Änderung am Wochenplan zeigt die Einkaufsliste, was dazukommt und was nicht mehr nötig ist.
- Die zuletzt benutzte Liste ist vorausgewählt. Bei mehreren Bring-Listen fragt die App beim ersten Mal.

# 0.6.0

- Der Wochenplan zeigt oben eine Übersicht nach Tagen. Je Tag lässt sich das Gericht ändern, frei
  lassen, selbst wählen oder von der KI vorschlagen. Die Portionen rechnet die App neu.
- Gerichte früher oder später kochen, sie tauschen dann die Tage.
- Die Einkaufsliste meldet, wenn sich der Plan geändert hat, und lässt sich anpassen.
- Startseite und der Sensor „sensor.tm7_wochenplan“ zeigen, was es heute gibt.

# 0.5.1

- Der Wochenplan übernimmt bei Cookidoo-Originalen die Portionen aus dem Rezept.

# 0.5.0

- Wochenplan: Die KI wählt Hauptgerichte aus Tandoor und aus der Cookidoo-Merkliste oder einer eigenen
  Cookidoo-Liste. Sie berücksichtigt, was da ist, eure Wünsche und mitessende Kleinkinder.
- Die App rechnet die Mengen für mehrere Tage und warnt, wenn der Mixtopf zu klein ist.
- Einzelne Gerichte tauschen und die Zutaten direkt in die Einkaufsliste übernehmen.
- Rezepte lassen sich für eine andere Zahl von Portionen umwandeln.

# 0.4.0

- Neue Rezepte per Link, eingefügtem Text oder Screenshot. Die App schätzt ein, ob sich der TM7 dafür
  eignet, und speichert das normale Rezept in Tandoor.
- Links vom Handy über „Teilen > Home Assistant“.
- Beim Senden an Cookidoo kommt in Tandoor ein eigener Schritt „TM7-Fassung“ dazu.
- „Zugänge testen“ prüft auch Tandoor. Der Tandoor-Token braucht jetzt Schreibrechte.

# 0.3.1

- Der Grundvorrat erkennt auch Zusätze wie „Wasser zum Kochen“.
- Das Protokoll sagt, ob das Bild übertragen wurde.

# 0.3.0

- Überträgt das Rezeptbild aus Tandoor nach Cookidoo.
- Einkaufsliste: Zutaten mehrerer Rezepte zusammenfassen, Vorhandenes abhaken, den Rest an Bring
  oder eine andere Liste in Home Assistant senden.

# 0.2.3

- Überträgt Rezepte abschnittsweise. Cookidoo nimmt sie seit dem 16.12.2026 nicht mehr am Stück an.

# 0.2.2

- Wartet nach dem Anlegen, bis Cookidoo bereit ist, und versucht es bei Bedarf erneut.
- Zeigt die Begründung, wenn Cookidoo ein Rezept ablehnt, und räumt das leere Rezept weg.

# 0.2.1

- Alle Zugangsdaten sind im Reiter „Konfiguration“ sofort sichtbar.

# 0.2.0

- Erste Fassung als Home-Assistant-App mit Oberfläche.
