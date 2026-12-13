# IEF-09 — Integrierte Experience-Abnahme

Ausgangsstand `39573b4f06358e6aa956972dc49e78e2d04d569c`. Der Ausgangsstand enthält die acht technisch abgeschlossenen Pakete. Die Arbeiten an der Abnahme liegen auf `codex/ptv-115-ief-integrated-acceptance`. Der [Paketstatus](ief-apply-status.md) weist die offenen Nachweise aus.

## Nachvollziehbare Prüfungen

| Weg | Beobachteter Umfang |
| --- | --- |
| J1 und J2 | Der echte Angular-Browserpfad lief über die lokale Sitzung, eine gespeicherte synthetische Demo, das Cockpit, Portfolio und Insights zur bewusst bestätigten lokalen Analyse. Auftragsdetail und Aktivität öffneten denselben gespeicherten Befund nach Reload. Die API wies den Analyseversuch ohne Sitzung, die fremde Demo-ID und die veraltete Snapshot-Version zurück. |
| J3 und J4 | Der reale Research-Browserpfad erreichte über versionierten Dialog und ausdrückliche Quantfreigabe genau einen gespeicherten Batch, den Holdout-Bericht und die gebundene Aktivitätsnavigation. Im lokalen Zweig blieb die Tech-Erholungsfrage erhalten. Die bestätigte Fassung zeigte eine fachliche Grenze, der Registry-Katalog ließ sich weiterhin öffnen. |
| J5 und J6 | Das Produktionsfrontend führte durch geprüfte Vorschau, ausdrückliche Paper-Bestätigung und einen über die synthetische Gegenstelle verbuchten Fill. Nach Reload öffnete die Timeline denselben Vorgang. Ein eigener HTTP-/SQL-Fall hielt bei `UNKNOWN` die Reserve gebunden und bestätigte Wiederanmeldung, identische Wiederholung, Abgleich und genau eine Übermittlung. |

Der automatische Nachweis ist an Quellrevision, vollständigen Angular-Build, Paketlock und redigierte JUnit-Ergebnisse gebunden. Die Pflichtliste unter `scripts/ief-evidence/journeys.json` behandelt fehlende, fehlgeschlagene, doppelte und übersprungene Prüffälle als offen. Die Resultate gelten für isolierte Testdaten und synthetische Provider- und Brokergegenstellen.

Lokal sind alle 28 Pflichtfälle mit bestandenen Reporteinträgen belegt. Darunter sind 68 gezielte API-, Sicherheits- und Nachweisprüfungen, 15 Browserfälle zu Navigation, sicheren Rückwegen, Kontrast und 200 Prozent Textgröße sowie sechs isolierte Datenbankfälle zu Berechtigungen, Budget, Datenrechten, Quantfreigabe und Wiederaufnahme. Der Research-Browserlauf bestand mit abschließendem SQL-Abgleich. Der portable Paper-Runner bestand mit vier HTTP-/SQL- und Uhrprüfungen sowie einem echten Browserfall. Der zusätzliche Lifecycle-Fall zu Pause, Kill und Abgleich bestand mit derselben gepinnten Testuhr. Der Remote-Nachweis auf dem Issue-Commit wird getrennt geprüft.

GitHub meldete für `main` keine effektiven Regeln und am klassischen Branchschutz-Endpunkt `Branch not protected`. Die neue CI-Prüfung existiert im Issue-Branch. Ein Repository-Administrator muss ihren Pflichtstatus separat einrichten und nachweisen.

Der bestehende Quant-Ausfalltest verlangt einen belegten Kernel-Abbruch unter 256 MiB und prüft danach die gesperrte alte Arbeitsberechtigung, Wiederanlauf und unveränderte Finanzdaten. Unter cgroup v2 verwendet er dafür zusätzlich den tatsächlichen `SIGKILL` des Workloads und die ansteigenden lokalen Zähler `oom` und `oom_kill`. Dadurch steht die Kernel-Evidenz auch zur Verfügung, wenn Docker die OOM-Meldung verspätet oder gar nicht liefert. Der isolierte Wiederholungslauf bestand mit allen drei Abbrüchen und den nachfolgenden SQL-Prüfungen. Der unabhängige Review bestätigte den Kernel-Nachweis und die Containerisolation.

## Menschliche Abnahme

Status `HUMAN_UX_VALIDATION_PENDING`. Die formative Prototypprüfung, die funktionale Onboardingprüfung und die integrierte Abnahme werden gemäß [Testprotokoll](ief-human-ux-protocol.md) separat ausgewertet. Jede Runde benötigt mindestens fünf fachfremde Teilnehmende, darunter mindestens zwei Sitzungen auf Mobile und zwei auf Desktop. Für die integrierte Runde sind frische Teilnehmende erforderlich. Produktfreigabe und Issue #115 bleiben offen.
