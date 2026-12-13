# Investment Experience abnehmen

## Technischer Nachweis

Der GitHub-Workflow **Investment Experience acceptance** baut das Dashboard am ausgecheckten SHA. Seine vier Suiten prüfen Demo und Portfolio, Research und Quant, Paper sowie Sicherheits- und Wiederaufnahmefälle. Die Suiten verwenden eigene isolierte Docker-Ressourcen. Das Releasegate verlangt alle Einträge im Pflichtmanifest und eine eindeutige Bindung an Build, Lockfile und Quell-SHA.

Öffne am zu prüfenden Commit den Workflowlauf und lade das Artefakt `ief-sealed-evidence` herunter. `result.json` enthält pro Pflichtfall den technischen Status. `bundle.json` enthält die Hashes für Buildidentität, Lockfile und die vier redigierten Reports. Der gleiche Prüfer bestätigt das Archiv lokal. Führe ihn im Checkout des getesteten Commits aus.

```powershell
python scripts/check-ief-experience-evidence.py `
  --expected-sha (git rev-parse HEAD) `
  --root .tooling/output/ief-sealed-evidence `
  --evidence .tooling/output/ief-sealed-evidence/bundle.json
```

Ein fehlender Pflichtfall oder ein abweichender Hash blockiert die technische Abnahme. Starte den betroffenen Lauf mit demselben Quellstand neu und prüfe das vollständige Artefakt. Bei Korrekturen gilt der neue Quell-SHA. Testdaten bleiben innerhalb der temporären Umgebung. Bei einem ungeklärten Paper-Ergebnis führt die [Paper-Anleitung](paper-workflow.md) durch denselben Vorgang und den Abgleich.

## Abnahme mit Personen

1. Halte den überprüften Build-SHA, die Prototypfassung, die vorbereiteten synthetischen Ausgangszustände und passende Geräte fest.
2. Prüfe getrennt die formative Referenzfassung unter `/prototype/onboarding`, die funktionale Einführung unter `/onboarding` und die sechs integrierten Wege. Nutze das [Abnahmeprotokoll](../evidence/ief-human-ux-protocol.md) für Aufgaben, Zeiten und Fehlerbeobachtung.
3. Plane je Runde mindestens fünf fachfremde Teilnehmende ein. Je Runde finden mindestens zwei Sitzungen auf Mobile und zwei auf Desktop statt. Setze für die integrierte Abnahme frische Teilnehmende ein.
4. Stelle Aufgaben in Alltagssprache und ohne Hinweise zum Navigationsweg. Erfasse für jede Person die Aufgabenergebnisse und die Antworten auf die Begriffsfragen. Vor der Paper-Bestätigung muss jede Person Simulationskonto und Übermittlungswirkung richtig benennen. Bei einer veralteten Freigabe und bei `UNKNOWN` muss jede Person den sicheren Folgeweg wählen.
5. Dokumentiere aggregierte Ergebnisse und redigierte Befunde. Wenn ein Kernweg scheitert, eine kritische Fehlbedienung auftritt oder eine Schwelle verfehlt wird, dokumentiere Korrektur und erneuten menschlichen Test anhand desselben Protokolls.

Die drei bestätigten Runden und der technische Pflichtnachweis werden am geprüften Stand im [Paketnachweis](../evidence/ief-09.md) verknüpft. Echte Providerfreigaben und betriebliche Freigaben werden separat belegt.
