# IEF-07 · Guided Paper Order

Ausgangsstand `4bb60fa7277c8c039245ee73d292dad65eeee927`. Issue-Branch `codex/ptv-113-ief-guided-paper-order`.

Der Paper-Einstieg liest die gespeicherte Basis für das gewählte Instrument. Vorschau und Bestätigung prüfen Revisionen von Konto, Credentials, Ledger, Policy, Profil und Budget sowie Quote, Aktivierung und Eignung. Die Strategievariante bindet den genauen Research-Bericht und die aktuelle Paper-Eignung. Die Portfolio-Variante benötigt ihren eigenen expliziten Einstieg. Der vorhandene Paper-Auftragsendpunkt bleibt für seine bisherigen Anfragen erreichbar.

Die Vorschau übernimmt die exakten LIMIT-, DAY- und REGULAR-Terme, prüft sie deterministisch mit dem vorhandenen Human-LIMIT-Assessor und bindet den kürzesten Ablauf. BUY zeigt eine Bruttonotionalobergrenze und SELL eine Bruttonotionaluntergrenze. Unbekannte Gebühren, Nettoeffekte und Gewichte bleiben als unverfügbar ausgewiesen. Lesen und Vorschau erzeugen keine Reservierung und führen keinen Provider- oder Brokeraufruf aus.

Nur eine aktuelle, unverbindlich bestandene Vorschau kann durch eine bewusste Bestätigung verbraucht werden. Die Datenbank bindet die Autorität des Akteurs, den aktuellen Kontokontext, die vollständige Vorschau und deren Verbrauch atomar an den vorhandenen menschlichen Auftragsweg. Der bestehende Worker prüft Risk, Reservierung und Ausführung erneut. Derselbe Schlüssel kann nach Antwortverlust den ursprünglichen Vorgang erneut lesen. Die Browser-Wiederaufnahme speichert ausschließlich die opaken Referenzen und dieselbe Bestätigung im aktuellen Tab. Wiedereinstieg prüft die Kontogeneration erneut. `UNKNOWN` führt zum gespeicherten Vorgang und zur Abstimmung.

## Prüfszenarien

| Szenario | Nachweis |
| --- | --- |
| IEF-T-G01 bis G03 | Exakte Dezimalwerte, nicht prüfbare oder blockierte Risikobasis, einmalige Bestätigung, Sperre nach Pause oder Rotation. |
| IEF-T-G06 und G07 | Fremde oder geänderte Strategie-, Berichts- und Eignungsreferenzen sperren. Die positive Prüfung verwendet eine ausdrücklich kompatible synthetische Konfiguration. |
| IEF-T-G08 | Der vorhandene Zustands-, Fill- und Auditpfad verwendet denselben Vorgang. Ein erneuter Versuch mit abweichendem Schlüssel kann die Vorschau nicht weiter verbrauchen. |

Der isolierte Rollentest prüfte die sechs konkreten EXECUTE-Berechtigungen, die transaktionale Konkurrenz, die Kollisionen mit dem Legacy-Auftrag, Wiederholung nach Ablauf und Isolation nach Kontowechsel. Die zusammenhängende J5-Prüfung verwendete den echten HTTP-/SQL-/Risk-/Executionpfad bis zum simulierten Fill und zur Auditspur. Die Provider- und Brokergegenstellen in diesem Lauf waren synthetisch. Der Test bewies null Provideraufrufe und null Credential-Lesezugriffe zwischen Basis, Vorschau, Bestätigung und Replay.

Die Migration 0065 ergänzt ausschließlich getrennte, unveränderliche Vorschau- und Verbrauchsbelege. Der Datenbank-Downgrade bleibt nach Nutzung gesperrt, damit Replay und Verbrauch nach einem Anwendungsfehler erhalten bleiben. Beim Wiederanlauf bleibt das bestehende Order- und Reconciliation-Protokoll für angenommene Anfragen maßgeblich. Die menschliche Abnahme gehört zu IEF-09.

## Lokale Nachweise

OpenAPI und Schemaspiegel wurden validiert. Der semantische Diff meldete keine Breaking Changes. Beide Angular-Generierungen ergaben dieselben 551 Dateien. Der Produktionsbuild und die Chromium-Suite mit 86 bestandenen Tests waren erfolgreich. 23 Laufzeitfälle sind in der lokalen Browserkonfiguration separat aktiviert. Die Browserprüfung deckte unter anderem Antwortverlust mit Reload, gebundenen Replay, ungültige Strategieübergänge und 200 Prozent Textgröße ab.

58 fokussierte Transport-, Vorschau-, Human-LIMIT- und Rollenregressionen bestanden auf dem finalen Stand. Der unabhängige Review prüfte Ablauf, Idempotenz, aktuelle Kontobindung und die Trennung von Vorschau und Ausführung. Ein über dem Budget liegender Entwurf ergibt eine sichtbare Blockade mit unverändertem Bruttonominal.

Der abschließende isolierte Docker-Lauf mit gepinntem Testzeitgeber prüfte die HTTP-zu-Fill-Kette und die bestehende Wiederaufnahme nach einem ACK-Abbruch. Beide Tests bestanden. SHA-256 des JUnit-Nachweises `b884a17930430a990725f26f5737bfe56e8efdcfc643b432aa2a4151702cd006`.

Der erste Remote-Contract-Lauf fand eine fehlende Zuordnung der beiden neuen Prüfbasis-Schemas zum Experience-Spiegel. Die Korrektur benennt diese beiden Schemas ausdrücklich und erhält den gepinnten Fingerabdruck der bestehenden Paper- und Quant-Verträge. Der betroffene Folgelauf bestand mit 468 Tests.

## GitHub-Integration

Die vollständige lokale Contract-Suite des korrigierten Stands bestand mit 2.524 Tests.

[Contracts](https://github.com/fjure/agentic-trading-platform/actions/runs/47554272942) und [Research integration](https://github.com/fjure/agentic-trading-platform/actions/runs/47554272933) bestanden auf `552a07e991ec59bba1dccdb12f287f951eb5cb6c`. Der Merge `3ad9964a0903c4e1d130bd2bc3a9a9fa353d0243` übernahm denselben geprüften Git-Baum nach main.
