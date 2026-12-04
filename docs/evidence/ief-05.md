# IEF-05 · Strategy Discovery

Ausgangsstand `ac73d8b0e400866cd6d483b311f4e72252ed1237`. Issue-Branch `codex/ptv-111-ief-strategy-discovery`.

`/strategies` und die expliziten Versionsdetails lesen das gepinnte Quant-Register. Die Karten erklären Regel, Instrumente, Datenanforderungen und Grenzen der tatsächlich installierten Version. Der eingefrorene Beispielablauf bleibt unter `/prototype/strategies` reproduzierbar.

Der Ergebnisleser greift über den vorhandenen privaten Paper-Dienst auf persistierte Quant-Ergebnisse des angemeldeten Betreibers zu. Die Detailansicht zeigt die getrennte Verfügbarkeit dieser Quelle, die Zeitrollen, Kosten, Dataset- und Phasenrevisionen sowie blockierte oder negative Ergebnisse. Zwei vollständige Ergebnisse werden nur mit identischer belegter Vergleichsbasis nebeneinandergestellt. Der Vergleich erzeugt weder eine Rangfolge noch einen neuen Versuch.

Der Research-Entwurf bindet die gewählte Version und das Instrument an den vorhandenen Quant-Builder. Datenmodus, Zeitraum, Ressourcen und Freigaben bleiben im Builder sichtbar. Eine freie Researchfrage führt in die vorhandene Klärung. Navigation hat keine Startwirkung.

## Paper-Eignung

Die ausdrückliche Prüfung liest einen bereits gespeicherten, zum Betreiber, zur Version und zum Instrument passenden Bericht und den aktuellen gespeicherten Paper-Snapshot. Die Ausgabe trennt historische Evidenz von Eignung, Prüfzeit und Gültigkeit. Ein Nachweis bindet den exakten Paper-Strategieeintrag, Ledgerstand, Policy, Konto- und Credential-Generation, Marktevidenz und Verifikation. Der abgeleitete Identifier ist eine Navigationsreferenz. IEF-07 muss die maßgebliche Freigabe und Riskgrundlage erneut prüfen.

Das derzeit installierte Quant-Register hat keine exakte Übereinstimmung mit den verfügbaren Paper-Profilen. Daher ist der real konfigurierte Übergang gesperrt. Der Positivtest benutzt eine ausdrücklich kompatible synthetische Konfiguration. Der echte Übergang validiert den gebundenen Nachweis erneut und reicht nur Strategie-, Instrument-, Evidenz- und Eignungsreferenzen weiter. Die Auftragsvorschau und Bestätigung gehören zu IEF-07.

## Verifikation und Wiederanlauf

| Szenario | Nachweis |
| --- | --- |
| IEF-T-S01, S02 | Authentifizierter API-Vertrag, gepinnte Registerversionen, unbekannte Versions- und Ereignisstrategie, read-only Research-Handoff |
| IEF-T-S03 | Historische Rollen und Kosten, vollständige Vergleiche auf derselben Basis und sichtbarer Ausschluss inkompatibler Ergebnisse |
| IEF-T-S04, S06, S07 | Positivfixture und Negativfälle für Konto, Version, Marktnachweis, Ledgerwechsel, Sicherheitsstatus und Ablauf. Fehlende oder geänderte Referenzen sperren den Übergang. |
| IEF-T-S05 | Der Einstieg zeigt den bestehenden Quant-Entwurf. Die Daten- und Startschritte bleiben separat. |

`scripts/openspec.ps1 validate investment-experience-foundation --strict` und der Ruff-Check der geänderten Python-Dateien bestanden. Die vollständige Contract-Suite lieferte 2.506 bestandene Tests. Der OpenAPI-Kompatibilitätscheck meldete keine Breaking Changes. Zwei Generierungen des Angular-Clients ergaben dieselben 545 Dateien. Die generierten Typen und die vorhandenen Typprüfungen kompilierten.

Die gemeinsame Ergebnisleser-, Transport- und Eignungssuite bestand mit 30 Tests. Der isolierte PostgreSQL-Wiederanlauftest prüfte persistierte Phasen und Kosten, einen vergleichbaren Holdout, die blockierte Auswahl und die gespeicherten Warnungen. SHA-256 des JUnit-Nachweises: `1ba6cbc95b6dbc6477590b2f1e7c5c34282f1b79638c06a6242aba4c20ae005b`.

Der unabhängige Review prüfte die Angular-Navigation ohne implizite Mutation, den rollenbegrenzten Ergebnisleser und die Exact-Match-Bindung des Paper-Übergangs. Insbesondere sperren nicht bestätigte Ressourcen, Versionen oder Ledgerrevisionen. Das Chromium-Szenario für 200 Prozent Textgröße deckt auch die reale Ablehnungsansicht des Paper-Links ab.

Der Angular-Produktionsbuild und die Chromium-Suite bestanden mit 77 Tests. Die lokale Browserkonfiguration übersprang 23 separat konfigurierte Laufzeitfälle. Die acht Strategy- und Barrierefreiheitsfälle bestanden nach der abschließenden Ergänzung der Warntexte erneut. Der Build meldet weiterhin die bestehende CSS-Budgetwarnung des Supervisors.

Es gibt keine neue Migration oder Berechtigung. Der bisherige Anwendungsstand kann ohne Datenrückmigration wieder bereitgestellt werden. Nach einem Neustart oder einer belegten Änderung wird eine neue Registerseite und bei Bedarf eine neue Eignungsprüfung angefordert. Die menschliche Abnahme bleibt Teil von IEF-09.

## GitHub-Integration

Der Docker-Test `scripts/test-research-db.py` bestand lokal mit 21 Tests. Der gesonderte Isolationslauf bestätigte den Ergebniszugriff unter `atl_paper_control_api`, die Abweisung eines fremden Akteurs und die unveränderte Ledger- und Orderhistorie nach Recovery. SHA-256 des JUnit-Nachweises: `a512266a4f70d86ef052599c43d2cc1603f4064736d6b26973ba8d79c08bb0c6`.

[Contracts](https://github.com/fjure/agentic-trading-platform/actions/runs/47336538708) und [Research integration](https://github.com/fjure/agentic-trading-platform/actions/runs/47336539328) bestanden auf `c979305bf56237a5b3c7d2fc1ea4cc3e033d7ef8`. Der Merge `48bd1766abe4a342913dc533c9ff4b7da5db3896` übernahm denselben geprüften Git-Baum nach main.
