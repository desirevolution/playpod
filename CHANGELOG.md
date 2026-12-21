# Changelog

## Unreleased
- R4: explizite MPD-/Browser-Zielwahl, Wiedergabe- und Timerzustände auch bei Pause, Download-Wartezeit und Ansagen sichtbar; Mini-Player bleibt bei aktiver Warteschlange bzw. Timer zugänglich.
- R4: Bibliothek mit Lade-/Fehlerzustand und Wiederholung, veraltete Treffer werden bei Such-, Filter-, Seiten- und Sprachwechsel ausgeblendet. Filter zurücksetzen, letzte gültige Seite nach Löschungen, Fokus am Listenanfang nach Seitenwechsel.
- R4: YouTube-Download als sichtbare Aktion, Fortsetzen und bereits angehängte Episoden eindeutig beschriftet; mobile Aktualisierung aller Sammlungen, überarbeitete kleine Bedienelemente, korrigiertes Ziehen der Warteschlange in beide Richtungen. Keine Änderung an REST, Schema oder Wiedergabelogik.
- R3: Player in Zustands-/Timerlogik, Warteschlangenspeicher und Ansage-/TTS-Verarbeitung aufgeteilt. Gemeinsame Zufallsauswahl für MPD und Browser; MPD-Wechsel bleiben im Player serialisiert.
- R3: Typisierte Wiedergabebefehle statt virtueller REST-Pfade im Browser, separater MPD-REST-Adapter, HTTP-Client und Bibliotheksabfragen. Vereinheitlichte Migrationssicherungen, ungenutztes altes Lockfile entfernt; API und Schema 9 bleiben unverändert.
- R1: konsistentes Python-Lockfile, gruppierte Dependabot-Updates und zusätzlicher `pip check` in CI; Lockfile kann mit `scripts/update-python-lock.sh` neu erzeugt werden.
- R1: Schema 9 verhindert die automatische Wiedervergabe gelöschter Feed-/Episoden-IDs. Backup, bisherige IDs, Fortschritt, Warteschlange, Download- und Aktivitätsreferenzen bleiben erhalten.
- R1: verspätete Browser-Antworten überschreiben keine neuere Wiedergabe; Fortschrittsmeldungen prüfen die Episode atomar. Download-Worker toleriert Aufräumfehler und erholt sich von unerwarteten Fehlern.
- R2: unabhängige Statusabfragen mit adaptiven Intervallen, lokal begrenzte Aktualisierung von Timer/Fortschritt und indexierter Download-Zugriff im Frontend.
- R2: gebündelte Download-Dateiprüfung, begrenzte Zufallsauswahl, zusätzliche SQLite-Indizes und periodische Aufräumarbeiten (90 Tage, letzte 20 Jobs und Scheduler-Referenzen bleiben erhalten).
- TTS-Handoff stabilisiert: Titel- und Modus-Generierung gibt die reentrante Player-Sperre während HTTP frei; spätere PlayPod-Steuerbefehle oder externe MPD-Quellenwechsel haben Vorrang. Tatsächliche Podcastposition vor dem Quellenwechsel erneut gesichert.
- MPD-TTS-Start erkennt nicht abspielbare/0-Sekunden-Titel (2 Sekunden Anlaufzeit) und startet die Episode stattdessen direkt; fehlgeschlagene freie Ansagen werden als `failed` erfasst und die vorherige Wiedergabe wiederhergestellt.
- TTS-Wiedergabezeitlimit berücksichtigt bei langen Texten eine Schätzung und die von MPD erkannte Audiodauer. HTTP-Timeout, Statuscodes, Transportfehler und ungültige Antworten werden ohne Textinhalte oder Audio-URLs protokolliert.
- Regressionstests für Übergang, konkurrierende Befehle, 0-Sekunden-Audio, lange Ansagen und Diagnose; keine Änderung am Node-RED-HTTP-Vertrag oder am Datenbankschema.
- Einzelne Episoden lassen sich in der Bibliothek und bei neuen Episoden in den Aktivitäten mit einem Sperrsymbol von der Zufallswiedergabe in Browser und MPD ausschließen. Das Upgrade auf Schema 8 legt eine Sicherung an.
- Der Browser versucht zuerst die Warteschlange. Der RSS-Abruf priorisiert GUID-Treffer bei kollidierenden Audio-URLs und behält eigene Podcast-Anzeigenamen bei. Das Upgrade auf Datenbankschema 7 legt eine Sicherung an.
- Bibliothek und Suche verwenden bereits geladene YouTube-Metadaten der gewählten App-Sprache. Die Liste aktualisiert sich nach dem Laden der Details sowie bei Sprachwechseln; der gemeinsame Katalog und API-Aufrufe ohne Sprachparameter bleiben unverändert. Listenabrufe lösen keine YouTube-Netzwerkzugriffe aus.
- Detailsdialog: Schließen-Button bleibt bei langen Titeln rechts oben; Cover wird angezeigt. YouTube-Titel/Beschreibung/Cover werden ohne Audiodownload in der aktuellen App-Sprache nachgeladen und getrennt für Deutsch/Englisch zwischengespeichert. Ladezustand, Wiederholung bei Fehlern und Schutz vor verspäteten Antworten nach Schließen/Sprachwechsel.
- Abgeschlossene YouTube-Livestream-Aufzeichnungen (was_live/post_live) werden importiert und heruntergeladen; nur Shorts sowie laufende/geplante Streams bleiben ausgeschlossen. Doppelte Auswahlaktion im leeren Player entfernt, Zugang über Warteschlange bleibt. Aussagekräftigere Wiedergabe-Endzustände ohne zusätzlichen Stop-Button.

- YouTube-Abgleich: Leere Altimporte lassen sich durch erneutes Aktualisieren reparieren; entdeckte IDs sind nicht länger pauschal vom späteren Import ausgeschlossen. Absichtlich ausgelassene Videos der Erstimportgrenze werden getrennt gespeichert. Diagnose für leere Sammlungen und konkrete YouTube-Abruffehler.

- Wiedergabestatus und Browserziel in Player-Kachel integriert; neuer leerer Zustand ohne Buchstaben-Cover. Zufallsschalter neben Timer-Auswahl mit Start aus leerem Player.
- „Nächste“ erhält Timer-Restzeit und Verlängerungen und friert diese bei Titelansagen ein. Ein explizites API-timer:default wählt weiterhin die volle Vorgabe.

- YouTube-Einzelimporte, Playlist- und Kanalabonnements mit Covern und Importgrenze/Alle; regelmäßiger Metadatenabgleich ohne Audiodownload, Shorts/Livestreams ausgeschlossen.
- Downloads beim Anhängen/Merken, vorbereitende Wiedergabe mit eingefrorenem Timer, Ausblenden/Wiederherstellen und Entfernen von Einzelimporten bzw. Sammlungen samt Dateien. Schema 6 mit automatischer Sicherung.
- RSS-Wiederanlauf erkennt auch den tatsächlichen Status „interrupted“ nach einem Prozessneustart.

- Automatische RSS-Aktualisierung berücksichtigt den gespeicherten letzten Gesamtlauf statt nach jedem Neustart erneut das ganze Intervall abzuwarten. Überfällige Läufe werden beim Start nachgeholt; temporäre Schedulerfehler werden protokolliert und erneut versucht. Nächster Termin und Schedulerstatus in den Einstellungen.

- Allgemeine Layoutprüfung: kompakte Einstellungsfelder, umbrechende Abschnittsköpfe und Hilfstexte mit Lesebreite; stabile Scrollleistenbreite gegen seitliches Springen.

- Mini-Player: im Inhaltsbereich zentriert, maximal 1080px breit, kompakte Covergröße, Titel-Tooltip und dezente Fortschrittslinie.

- Große Bildschirme: zentrierte Inhaltsbreite (Player/Bibliothek 1440px, Aktivität 1120px, Einstellungen 1040px) und feste Cover-Spalte im Desktop-Player.

- Bibliothek: „Alle Podcasts“ als Auswahl, mobile Podcast-Liste mit Cover und Namen statt Dropdown; Tastaturhilfe auf Mobilgeräten ausgeblendet.


- Redesign with warm neutral surfaces, restrained accents, horizontal desktop player, compact inactive sleep mode, Library navigation, mobile action sheets and reduced help text.
- Move download actions to episode/podcast scope and storage maintenance to Settings; protect MPD and recently active browser copies during cleanup.

- Scale desktop player artwork and title with the card, show app-install help only in the mobile layout and stack link-import form fields/actions to prevent overlap.

- Use full width across all views, split desktop playback columns 60:40, place playback status above the target switch and hide inactive timer readouts.

- Fire-and-forget text announcement API with persistent FIFO processing, shared TTS integration and uninterrupted return to MPD after the complete batch.
- Activity timeline with 90-day retention, initial-import summaries, playback completions, episode links and per-browser unseen badges.
- Full-width desktop player and GitHub logo link.
- Publish Alpine only, for amd64 and arm64.

## 1.0.0

First stable PlayPod release.

- RSS library, bookmarks, playback progress, editable queues and optional MPD.
- Separate browser playback, configurable sleep mode and random continuation.
- Integrated downloads, yt-dlp audio imports and read-only local media.
- German/English interface, local language preference and PWA entry points.
- Alpine default image with QuickJS-NG; optional Debian image.
- GHCR workflow for tested amd64/arm64 images, triggered by GitHub Releases.
- Existing SQLite data and API v1/Node-RED playback behavior are preserved.
