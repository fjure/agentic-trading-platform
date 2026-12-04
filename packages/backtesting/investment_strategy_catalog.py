"""Read-only presentation of the installed, pinned research register."""

from packages.backtesting.strategies import (
    CATALOG_VERSION,
    QUANT_REGISTRY,
    StrategyVersionUnavailable,
    resolve_strategy,
)

_PRESENTATION = {
    "flat-v1": (
        "Cash-Referenz (Flat)",
        "Diese Referenz hält keine Position. Sie zeigt eine Vergleichsbasis ohne Marktexposition.",
    ),
    "buy-hold-v1": (
        "Kaufen und halten",
        "Die Referenz hält im Test durchgehend eine Long-Position. Sie dient als Vergleichsbasis.",
    ),
    "sma-cross-v1": (
        "SMA-Kreuzung",
        "Ein kurzer und ein langer gleichgewichteter Durchschnitt werden verglichen. "
        "Ein höherer kurzer Durchschnitt ergibt im Test Long, sonst bleibt die Position leer.",
    ),
    "ema-cross-v1": (
        "EMA-Kreuzung",
        "Zwei exponentielle Durchschnitte vergleichen kürzere und längere Bewegungen. "
        "Neuere Schlusskurse erhalten mehr Gewicht.",
    ),
    "rsi-mean-reversion-v1": (
        "RSI-Rückkehr zum Mittelwert",
        "Der RSI vergleicht jüngere Auf- und Abwärtsbewegungen. Getrennte Einstieg- und "
        "Ausstiegsschwellen verhindern einen sofortigen Wechsel an derselben Schwelle.",
    ),
}
_LIMITATIONS = {
    "PRICE_ONLY": "Das Verfahren bewertet ausschließlich Preise.",
    "DIVIDENDS_EXCLUDED": "Dividenden sind nicht enthalten.",
    "IEX_PARTIAL_MARKET": "Der IEX-Feed deckt einen Teil des Marktes ab.",
    "SURVIVORSHIP_BIAS": "Die Auswahl kann Überlebensverzerrung enthalten.",
    "NO_TRADING_AUTHORIZATION": "Research-Evidenz erteilt keine Handelsfreigabe.",
    "FINITE_COMMON_SEED": "Die Indikatorberechnung beginnt mit einer begrenzten Historie.",
}


class StrategyCatalog:
    """Expose installed versions without granting eligibility or inferring evidence."""

    @staticmethod
    def _view(definition, observed_at):
        reasons = []
        try:
            resolve_strategy(definition.strategy_id, definition.version, require_execution=True)
        except (StrategyVersionUnavailable, ValueError):
            reasons.append("CAPABILITY_UNAVAILABLE")
        title, explanation = _PRESENTATION.get(
            definition.strategy_id, (definition.display_name, definition.description)
        )
        version = int(definition.version)
        strategy_ref = {"kind": "STRATEGY", "id": definition.strategy_id, "version": version}
        assumptions = [
            "Long oder ohne Position auf Basis abgeschlossener Kursintervalle.",
            *[
                f"{parameter.name}: {parameter.minimum} bis {parameter.maximum}."
                for parameter in definition.parameter_definitions
            ],
        ]
        return {
            "schemaVersion": "1",
            "strategyId": definition.strategy_id,
            "version": version,
            "title": title,
            "explanation": explanation,
            "assumptions": assumptions,
            "limitations": [_LIMITATIONS.get(code, code) for code in definition.limitations],
            "instrumentReferences": list(definition.symbols),
            "dataRequirements": [
                f"Schlusskurse · {definition.interval} · {definition.feed} · "
                f"{definition.currency} · {definition.adjustment}",
                *definition.research_modes,
            ],
            "resultReferences": [],
            "paperEligibility": None,
            "reasonCodes": reasons,
            "allowedActions": [
                {"kind": "OPEN_RESEARCH", "resource": strategy_ref, "reasonCodes": []}
            ]
            if not reasons
            else [],
            "observedAt": observed_at,
            "registryRevision": CATALOG_VERSION,
            "researchStatus": "BLOCKED" if reasons else "AVAILABLE",
        }

    def list(self, observed_at):
        return [self._view(item, observed_at) for item in QUANT_REGISTRY]

    def read(self, strategy_id, version, observed_at):
        for item in QUANT_REGISTRY:
            if (item.strategy_id, int(item.version)) == (strategy_id, version):
                return self._view(item, observed_at)
        raise StrategyVersionUnavailable("VERSION_UNAVAILABLE")
