# IEF-08 — Personal Cockpit und Activity Timeline

Ausgangsstand `ebd5b31400f5bfc84dd1ac94aefd240e6149b8a8`. Issue-Branch `codex/ptv-114-ief-personal-cockpit`.

Der Überblick unter `/home` lädt Portfolio, Präferenzen, Aufträge, Aktivität und Paper-Status aus den vorhandenen lesenden Schnittstellen. Karten zeigen bestätigte Datenstände und melden fehlende Quellen einzeln. Der gespeicherte Demolauf übernimmt seine eigene Laufkennung. Die zehn frühen Prototypansichten bleiben unter `/prototype` für die formative Abnahme erreichbar. Die bestehende Steuerung bleibt über `/operations` erreichbar.

Die Timeline unter `/activity` trennt FAKE, gespeicherte Demo, Research und das belegte Paper-Konto. Die Research-Spur verwendet gespeicherte Run- und Berichtsversionen sowie Belege für Experiment- und Verarbeitungsfreigaben. Die Paper-Spur trennt Anforderung, Order, Fill, Abgleich und Betriebskontrolle. Eine offene Paper-Ausführungsfrage führt zur vorhandenen Operation. Für ältere lokale Paper-Analysen fehlt in der Analyse die belegbare Kontogeneration. Die Timeline meldet diese Quelle als nicht verfügbar. Ob und wann eine Präferenz gespeichert wurde, erscheint mit der belegten Version und ohne Präferenzinhalte oder Idempotenzdaten.

UTC-Grenzen, Ereignisart, Kontext, Betreiber, Sitzung und Seitengröße binden den Cursor. Gleichzeitige Ereignisse werden nach stabiler Quellkennung sortiert. Ein geänderter Quellstand innerhalb des ausgewählten Zeitraums, ein Paper-Kontowechsel oder ein abgelaufener Cursor verlangen einen frischen Snapshot. Die Aktivitätsansicht erklärt den Neustart und ersetzt die bisherige Liste. Die Migration 0066 ergänzt ausschließlich schmale Lesefunktionen für die vorhandenen Rollen. Die Lesepfade lösen keine Geschäftswirkung und keinen Provider- oder Brokeraufruf aus.

## Prüfszenarien

| Szenario | Nachweis |
| --- | --- |
| IEF-T-C01 bis C03 | Bestätigte Cockpit-Karten, getrennte Kontextwechsel, unerreichbare und veraltete Quellen, sichere Ziele bei unklarem Paper-Status. |
| IEF-T-C04 | UTC-Zeitfenster und Filter, Bindung des Cursors, Wiederanlauf nach Konflikt, stabile Ereignisidentitäten und Kontorotation. |
| IEF-T-C07 | Zehn Prototypansichten, mobile Navigation, Tastatur, progressive Details, 200 Prozent Zoom und sicherer Rückweg bei fehlender Quelle. |
| IEF-T-C06, IEF-T-O05, IEF-T-C08 | Die drei menschlichen Runden gehören zu IEF-09. Status `HUMAN_UX_VALIDATION_PENDING`. |

Der kanonische Validator prüft 45 Experience-Fixtures und 65 Ablehnungsfälle. Die zweifache Angular-Clientgenerierung ergab dieselben 552 Dateien. Der semantische Diff gegen den Ausgangsstand meldete keine Breaking Changes und zwei erwartete Warnungen zum zusätzlichen Research-Kontext. Redocly meldete die bestehende Warnung für `nativeAmount`.

Der Produktionsbuild und die Chromium-Fixtures bestanden mit 91 Tests. 23 Laufzeitfälle waren im lokalen Fixture-Lauf deaktiviert. Die Browserprüfung deckte unter anderem Kontextmanipulation, rückwärts und vorwärts wiederhergestellte Filter, Cursorablauf, getrennte Karten sowie die vorhandenen Guided-Paper-Übergänge ab.

Die gezielte Contract- und Relay-Suite bestand mit 35 Tests. Der isolierte PostgreSQL-Lauf auf Migration 0066 bestätigte die Präferenzhistorie und die Research-Freigaben einschließlich Identität, Akteur, Version und Cursorablauf nach späterem Eingang. Nach einem Fehler beim Erstellen des Docker-Testnetzes bestand die getrennte Wiederholung der Paper-Chronik und des Guided-Paper-SQL-Falls mit zwei Tests in 47 Sekunden. Der unabhängige Review prüfte die geschlossenen Quellen und die sichere Detailnavigation.

Die integrierte Abnahme aller sechs Nutzerreisen, technische Remote-Evidenz und menschliche Prüfungen haben jeweils eigene Nachweise. Das Cockpit erteilt keine Freigabe für Paper, LIVE oder die Nutzung externer Provider.

## GitHub-Integration

[Contracts](https://github.com/fjure/agentic-trading-platform/actions/runs/47680082171) und [Research integration](https://github.com/fjure/agentic-trading-platform/actions/runs/47680082144) bestanden auf `ef6fc2f639ef39f878aa6c5fb1fa9d52931d95d2`. Der Merge `1ba3193baa0434c272615cd7ea36a3154dcf9dfd` übernahm denselben geprüften Git-Baum nach main.
