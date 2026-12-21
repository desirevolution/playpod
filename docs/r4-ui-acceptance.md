# R4 – UI/UX-Abnahme

R4 verändert ausschließlich die Weboberfläche. Keine Migration und keine
neuen Laufzeitabhängigkeiten notwendig. Vorhandene Browser- und MPD-Queues
bleiben separat.

## Automatisierte Prüfung

```sh
cd frontend
npm ci
npm test
npm run build
```

Die neuen Tests prüfen die Zustandsableitung für Player und Timer, die
primäre Episodenaktion, Drag-and-drop-Reihenfolge und die Abfrageidentität
samt Korrektur einer leeren letzten Seite.

## Manueller Browser-/Gerätetest

Empfohlene Viewports: 1440 × 900, 1024 × 768, 390 × 844 und 320 × 700.
Deutsch und Englisch prüfen, einschließlich langer Episodentitel.

| Bereich | Szenario | Erwartung |
|---|---|---|
| Player | MPD/Browser umschalten | Genau das aktive Ziel ist hervorgehoben; getrennte Queues bleiben erhalten. |
| Player | Pause mit aktivem Timer | Restzeit bleibt sichtbar und eingefroren; +5 Min. bleibt nutzbar. |
| Player | Titel-/Modusansage, Download-Wartezeit | Status ist unterscheidbar; Timerzustand ist sichtbar. |
| Player | Coverfehler, dann Wechsel zu einer Episode mit gültigem Cover | Fallback bleibt sichtbar, neues Cover lädt normal. |
| Mini-Player | Bibliothek öffnen bei pausierter Wiedergabe/aktivem Timer | Timer bleibt sichtbar; Play, Nächste und Rückkehr zum Player funktionieren. |
| Warteschlange | A, B, C: A auf B ziehen; C nach oben ziehen | B, A, C; anschließend C, B, A. Auf Touch funktionieren weiterhin Pfeiltasten. |
| Bibliothek | Schnelle Suche nach A, dann B bei langsamer Verbindung | Keine alten Episoden als Treffer der neuen Suche; nur B wird übernommen. |
| Bibliothek | API-Fehler, anschließend erneut versuchen | Fehler mit Wiederholungsaktion; kein irreführender leerer Katalog. |
| Bibliothek | Filter/Suche zurücksetzen | Alle Sammlungen/Episoden, Seite 1. |
| Bibliothek | >50 Ergebnisse, Seitenwechsel, letzte Episode auf letzter Seite löschen | Fokus am Listenanfang; nach Löschung letzte gültige Seite. |
| Bibliothek | YouTube-Import ohne lokale Kopie | Primäraktion Herunterladen; laufender Download kann nicht erneut gestartet werden. |
| Bibliothek | Episode bereits in Queue oder angespielt | Angehängt bzw. Fortsetzen; Queue-Ziel erkennbar. |
| Mobil | Sammlungen auswählen und alle aktualisieren | Beide Aktionen auch ohne Desktop-Sidebar erreichbar. |
| Mobil | Menü bei schmalem/kleinem Display | Menü scrollt, kein horizontaler Überlauf, Navigation und Mini-Player nutzbar. |

Automatisierte Unit-Tests ersetzen diese visuellen und gerätespezifischen
Abnahmen nicht.
