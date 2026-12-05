# IEF-06 · AI Task Center

Ausgangsstand `35bcf5af0bcf66deeeb5be2571b6b8d40a74a645`. Issue-Branch `codex/ptv-112-ief-ai-task-center`.

Die Aufgabenliste liest gespeicherte Research-Läufe und lokal berechnete Portfolioanalysen über getrennte, an die lokale Sitzung gebundene Quellkontexte. Der Cursor bindet Akteur, Sitzung, Kontext und Seitengröße. Die Detailansicht zeigt die Statusversion und die belegbare Absichtsrevision separat. Ein älterer Lauf ohne belegbare Dialogrevision verliert den gebundenen Dialogübergang. Die gespeicherte Analyse behält ihre eigene ID, Snapshotbindung, Methode und Prüfreferenz.

Der Research-Dialog nutzt die vorhandene Klärung und die bestehenden typisierten Freigaben. Der Einstieg prüft den verknüpften Lauf und die exakten Dialog- oder Freigaberevisionen. Ein neuer Stand erfordert eine erneute Auswahl. Der Abbruch nutzt den vorhandenen versionsgebundenen Endpunkt. Ein unklarer Ausgang hält Schlüssel und Nutzdaten für eine ausdrückliche Wiederholung derselben Operation fest. Der Abschluss eines Laufs und die Verfügbarkeit eines Ergebnisses werden getrennt angezeigt. Unbekannte Kosten behalten den ausgewiesenen Vorbehalt und die bekannte Reserve.

Markt- und Newsbeobachtung erscheint als nicht verfügbare Rolle mit einem Einstieg zu Portfolio und Research. Die Aufgabenlinks aktivieren keinen Provider, erhöhen kein Budget und starten keinen Quant-Lauf. Die Rechte für Paper und LIVE ändern sich nicht.

## Prüfszenarien

| Szenario | Geprüfte Grenze |
| --- | --- |
| IEF-T-A01 | Quell-ID beibehalten, lokale Analyse einzeln und paginiert lesen. Behandlung von Wiederholung und abweichendem Idempotenzinhalt über den bestehenden IEF-04-Pfad. |
| IEF-T-A02 und A03 | Rollenverfügbarkeit, echte Laufzustände, gesperrter unbekannter Zustand, sichtbarer Provider- und Budgetgrund. |
| IEF-T-A04 und A05 | Gebundene bestehende Klärung, unverwechselbare Dialog- und Freigabeversionen sowie versionsgebundener Bericht. |
| IEF-T-A06 | Explizite Abbruchbestätigung, unveränderter Versuch bei unklarem Ausgang, erneutes Lesen des bestätigten Zustands. |

Die Migration ergänzt zwei Leser mit eng begrenzten Rollenrechten für lokale Analyselisten und Research-Freigabereferenzen. Vorhandene Tabellenrechte bleiben erhalten. Bei einem Wiederanlauf wird die Liste mit neuem Cursor gelesen. Der Anwendungsrollback darf den zusätzlichen Schema-Stand belassen. Die menschliche Abnahme gehört zu IEF-09.

## Lokale Nachweise

Die Vertragsprüfung ergab keinen Breaking Change. Die Diff-Warnung betrifft den additiven Quellkontext `RESEARCH` für die Task-Liste. Zwei Generierungen ergaben dieselben 549 Angular-Dateien. Die Typprüfungen kompilierten. Der unabhängige Vertragsreview bestätigte die Schema-Spiegel, die getrennten Versionen und die exakte Routenparität.

Die lokale vollständige Contract-Suite lieferte 2.521 Erfolge und einen Fehler im bestehenden zeitkritischen Heartbeat-Test. Der gezielte Folgelauf auf dem finalen Vertrag lieferte 99 Erfolge, einschließlich dieses Heartbeat-Tests, der neuen Task-Routen und des APF-Schemaspiegels. Der Run-Vertrag bewahrt die bestehende öffentliche Agentenfamilie und weist die konkrete Provider-Variante als gespeicherte Registry-Bindung aus.

Die vollständige Chromium-Suite im lokalen Fixture-Modus bestand mit 82 Tests. 23 Laufzeitfälle sind in dieser lokalen Konfiguration separat aktiviert. Die Suite prüfte die geschlossene mobile Navigation nach `Escape`, die Fortsetzung mit exakten Dialog- und Freigabeversionen sowie die Wiederholung eines mehrdeutig beantworteten Abbruchs. Der Angular-Produktionsbuild meldete die bestehende CSS-Budgetwarnung des Supervisors.

Nach der abschließenden Transportänderung bestanden der gepinnte Angular-Produktionsbuild und alle sieben fokussierten Chromium-Tests für Aufgaben, gebundene Fortsetzungen und Barrierefreiheit erneut.

Zwei isolierte Docker/PostgreSQL-Tests bestanden. Sie prüften die persistierte Trace-ID, actor- und kontextgebundene Paginierung, den Übergang von der historischen Freigabemigration zu 0064 und die exakten Intent-, Approval- und Batch-Bindungen. Der SQL-Leser für Freigabereferenzen wurde unter der vorgesehenen Research-Rolle geprüft. SHA-256 des JUnit-Nachweises `53014c0d32fe684f8a0b2ab21525c1b6efe496e85da6fb1ae61455e94fc694a0`.

Ein erster lokaler Durchlauf der vollständigen Datenbanksuite endete mit 20 Erfolgen und einem Fehler beim Start des vorhandenen ressourcenbegrenzten Quant-Workers. Die gezielten PostgreSQL-Prüfungen belegen die betroffenen IEF-06-Pfade. Das vollständige Research-Gate läuft auf dem Issue-Commit separat.

## GitHub-Integration

[Contracts](https://github.com/fjure/agentic-trading-platform/actions/runs/47514941516) und [Research integration](https://github.com/fjure/agentic-trading-platform/actions/runs/47514941545) bestanden auf `885d41a0f54f4c3c64de1b12e760d6547fac369e`. Der Merge `8e5d03d34679bf8d1a191044fed33cc4e13b521a` übernahm denselben geprüften Git-Baum nach main.
