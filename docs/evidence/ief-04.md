# IEF-04 · Portfolio Insights und begrenzte Erklärung

Ausgangsstand `2e7636caf5b07f22576c9f720532d1d744e5794c`. Issue-Branch `codex/ptv-110-ief-portfolio-insights`.

Die lokale Ansicht berechnet Befunde aus dem gewählten Portfolio-Snapshot. Eine gespeicherte Analyse bindet Kontext, Snapshot, Eingabereferenzen und Methodenrevision. Der Speicher schreibt den unveränderlichen Befund gemeinsam mit einem betreibergebundenen Idempotenzbeleg. Alte Links zur synthetischen Teststrecke bleiben unter `/prototype/portfolio/insights` verfügbar.

| Szenario | Nachweis |
| --- | --- |
| IEF-T-P05 Konzentration | Unit- und HTTP-Prüfungen unterscheiden vollständige, zeitgleiche USD-Bewertungen derselben Revision von fehlendem oder inkonsistentem Nenner. Renditen, Gewichte und Fonds-Durchschau erscheinen nur bei vorhandener Grundlage. |
| IEF-T-P06 ETF-Überschneidung | Unit- und Browserprüfungen zeigen die offene Forschungsfrage bei fehlenden Holdings. Es entsteht keine Überschneidungszahl. |
| IEF-T-P07 Lokale Analyse | Die HTTP-Prüfung lässt jeden Zugriff auf die Research-Schnittstelle fehlschlagen, falls der lokale Pfad sie aufruft. Replays lesen den gespeicherten Befund auch nach einem Snapshotwechsel. PostgreSQL prüft Parallelität, Revision und Betreibertrennung. Chromium prüft Bestätigung, Wiederaufnahme und erneutes Laden. |
| IEF-T-P08 Modellgrenze | Der gebundene Gateway- und Supervisor-Test verwirft freie Aussagen, fremde Befundreferenzen und falsche Vorlagen. Der PostgreSQL-Worker akzeptiert genau einen synthetischen erlaubten Befund und testet falsche Kostenentscheidung, Widerruf während des Versands und geänderte Policy. |

## Freigabe und Wiederanlauf

Der authentifizierte Control-to-Research-Relay bindet die gewählte Analyse an die Bedienersitzung. Für die Modellvorschau verlässt ausschließlich eine begrenzte Auswahl deterministischer Befundcodes und opaker Referenzen den lokalen Analysedienst. Rohpositionen, Beträge, Kontoreferenzen und Präferenzen werden nicht übernommen. Die Browseransicht zeigt die freizugebenden Daten und die Kostenobergrenze getrennt. Preview, Bestätigung, Dispatch und Annahme prüfen jeweils die passende Bindung. Die Erklärung erhält einen eigenen Zweck, eine eigene Rolle mit null ausführbaren Werkzeugen und eine begrenzte Laufzeit im vorhandenen Supervisor.

Die bestätigte Projektion wird flüchtig gehalten. Nach einem Neustart benötigt ein unbestätigter Vorgang eine neue Vorschau. Die persistierte Entscheidung und der Versuchsnachweis bleiben verfügbar. Widerruf sperrt neue Versuche und die Veröffentlichung laufender Ergebnisse. Der Ergebnisread liefert ausschließlich feste Vorlagen, deren Referenzen zur akzeptierten Analyse gehören. Die lokale Analyse wird dadurch nicht verändert.

Die Migrationen 0062 und 0063 erhalten bestehende Paper-Rollenrechte. Der Erklärungszweck braucht eine gesondert aktivierte, gebundene Provider-Konfiguration mit Modell-, Tarif-, Evidenz- und Budgetnachweis. Die Tests verwenden synthetische Antworten und keine echten Provideranfragen. Das Zurücksetzen der Anwendung kann die neue Oberfläche entfernen. Die Migrationen schützen persistierte Analysen und Zustimmungsbelege vor einer löschenden Rückmigration.

## Prüfstände

- OpenSpec strikt validiert. Der semantische OpenAPI-Vergleich meldet keine Breaking Changes. Der gepinnte Generator erzeugt 543 übereinstimmende Dateien. Drift-Prüfung und TypeScript-Fixtures einschließlich Ergebnisbeispiel bestanden.
- Der Angular-Produktionsbuild und 71 lokale Chromium-Fälle bestanden, darunter fünf neue Insights-Prüfungen. Der lokale Browsertreiber überspringt 23 Fälle, die einen integrierten Dienst benötigen. Die bekannte CSS-Budgetwarnung des Supervisors bleibt sichtbar.
- Der PostgreSQL-Worker-Test legte offen, dass der gemeinsame Claim-Lock auf Dialogläufe begrenzt war. Der Lock bindet jetzt den Lauf-Typ an den bestätigten Zweck. Die fokussierte Nachprüfung bestand mit allen vier Worker-Szenarien.
- Die vollständige lokale Contract-Suite bestand mit 2.503 Fällen. Sieben kombinierte Docker/PostgreSQL-Tests bestanden in 112,08 Sekunden. JUnit-SHA256: `05d4873b4b92cb60d0f519c3b74b916270296fee198362c80db5ae26fe76d942`.
- Der unabhängige Review identifizierte zusätzlich, dass die generische Providerliste ausschließlich Dialogbereitschaft meldet. Der Erklärungsstatus liefert jetzt den eigenen Profilhinweis. Der produktionsnahe PostgreSQL-Nachtest bestand mit diesem Hinweis, und alle fünf fokussierten Chromium-Prüfungen waren grün. JUnit-SHA256: `f4f5713a7a4927f98954421d169ae174ad01b3ddea3c6885babb300db47bd936`.

## GitHub-Integration

[Contracts](https://github.com/fjure/agentic-trading-platform/actions/runs/47197586881) und [Research integration](https://github.com/fjure/agentic-trading-platform/actions/runs/47197586892) bestanden auf `e7b64c5950565da05b61000fe19feee82b6ce141`. Der Merge `b61d9fee3afa8fbd6e16a04ea6f88e701282c5fa` übernahm denselben geprüften Git-Baum nach main.
