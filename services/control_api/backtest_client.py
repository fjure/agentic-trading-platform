"""Fixed private API relay; bounded sanitized DTOs without ambient credentials."""

import json
import secrets
from time import monotonic

import httpx

from packages.backtesting.jobs import BacktestError
from services.control_api.backtest_dto import RESPONSE_MODELS, BacktestProblem
from services.control_api.backtest_routes import CURRENT_TRACE
from services.control_api.backtest_service import identity, pairs
from services.control_api.investment_strategy_evidence import (
    HISTORY_PATH,
    STRATEGY_ID,
    StrategyEvidencePage,
)
from services.control_api.quant_lab_dto import (
    BASE as QUANT_BASE,
)
from services.control_api.quant_lab_dto import (
    HEX,
    SCOPE_HEADER,
    TRACE,
    UUID,
)
from services.control_api.quant_lab_dto import (
    OPERATIONS as QUANT_OPERATIONS,
)
from services.control_api.quant_lab_dto import (
    validator as quant_validator,
)

_PRIVATE = "http://paper-api:8012"


def _response_json(response):
    if response.headers.get("content-encoding", "identity").lower() != "identity":
        raise ValueError()
    length = response.headers.get("content-length")
    if length and (
        not length.isascii()
        or not length.isdigit()
        or len(length) > 12
        or int(length) > 16 * 1024 * 1024
    ):
        raise ValueError()
    raw, deadline = bytearray(), monotonic() + 8
    for chunk in response.iter_raw():
        if len(raw) + len(chunk) > 16 * 1024 * 1024 or monotonic() >= deadline:
            raise ValueError()
        raw.extend(chunk)
    return json.loads(
        raw,
        object_pairs_hook=pairs,
        parse_constant=lambda _: (_ for _ in ()).throw(ValueError()),
    )


class BacktestClient:
    def __init__(self, *, transport=None):
        if transport is not None and type(transport) is not httpx.MockTransport:
            raise ValueError("exact MockTransport required")
        self._transport = transport

    def _request(self, operation, path, *, params=None, body=None, key=None):
        failure = (503, "UNAVAILABLE")
        creation = operation in {"create_run", "create_assessment"}
        try:
            with httpx.Client(
                transport=self._transport, timeout=5, trust_env=False, follow_redirects=False
            ) as client:
                headers = {"Accept-Encoding": "identity"}
                if key:
                    headers["Idempotency-Key"] = key
                trace = CURRENT_TRACE.get()
                if trace:
                    headers["traceparent"] = "00-" + trace + "-" + secrets.token_hex(8) + "-00"
                with client.stream(
                    "POST" if creation else "GET",
                    _PRIVATE + "/api/v1/research/backtests/" + path,
                    params=params,
                    json=body,
                    headers=headers,
                ) as response:
                    value = _response_json(response)
                    if response.status_code == (202 if creation else 200):
                        return RESPONSE_MODELS[operation].model_validate(value).model_dump()
                    error = BacktestProblem.model_validate(value)
                    if error.status == response.status_code:
                        failure = error.status, error.code
        except Exception:
            failure = 503, "UNAVAILABLE"
        raise BacktestError(*failure)

    def quant_lab(self, operation, params, query, payload, *, actor, key, trace, scope):
        """Relay an authenticated Quant request without cookies or browser headers."""
        if actor != "local-operator" or not isinstance(scope, str) or not HEX.fullmatch(scope):
            raise BacktestError(403, "FORBIDDEN")
        failure = (503, "UNAVAILABLE")
        try:
            if operation not in QUANT_OPERATIONS.values() or any(
                not (HEX if name == "candidateId" else UUID).fullmatch(value)
                for name, value in params.items()
            ):
                raise ValueError()
            path = operation.path.format(**params)
            headers = {"Accept-Encoding": "identity", SCOPE_HEADER: scope}
            if key:
                headers["Idempotency-Key"] = key
            if TRACE.fullmatch(trace):
                headers["traceparent"] = "00-" + trace + "-" + secrets.token_hex(8) + "-00"
            with httpx.Client(
                transport=self._transport, timeout=5, trust_env=False, follow_redirects=False
            ) as client:
                with client.stream(
                    operation.method,
                    _PRIVATE + QUANT_BASE + path,
                    params=query,
                    json=payload,
                    headers=headers,
                ) as response:
                    success = response.status_code == operation.status
                    content_type = response.headers.get("content-type", "").split(";", 1)[0]
                    if content_type.lower() != (
                        "application/json" if success else "application/problem+json"
                    ):
                        raise ValueError()
                    value = _response_json(response)
                    if success:
                        quant_validator(operation.response).validate(value)
                        return value
                    quant_validator("Problem").validate(value)
                    if value["status"] == response.status_code:
                        failure = value["status"], value["code"]
        except Exception:
            failure = 503, "UNAVAILABLE"
        raise BacktestError(*failure)

    def read_strategy_evidence(self, strategy_id, version, *, actor, scope, trace):
        if actor != "local-operator" or not isinstance(scope, str) or not HEX.fullmatch(scope):
            raise BacktestError(403, "FORBIDDEN")
        if (
            not isinstance(strategy_id, str) or not STRATEGY_ID.fullmatch(strategy_id)
            or type(version) is not int or not 1 <= version <= 2**53 - 1
        ):
            raise BacktestError(400, "INVALID_REQUEST")
        headers = {"Accept-Encoding": "identity", SCOPE_HEADER: scope}
        if isinstance(trace, str) and TRACE.fullmatch(trace):
            headers["traceparent"] = "00-" + trace + "-" + secrets.token_hex(8) + "-00"
        try:
            with httpx.Client(
                transport=self._transport, timeout=5, trust_env=False, follow_redirects=False,
            ) as client:
                with client.stream(
                    "GET", _PRIVATE + HISTORY_PATH,
                    params={"strategyId": strategy_id, "version": version}, headers=headers,
                ) as response:
                    if response.status_code != 200 or response.headers.get(
                        "content-type", ""
                    ).split(";", 1)[0].lower() != "application/json":
                        raise ValueError("unexpected evidence response")
                    page = StrategyEvidencePage.model_validate(_response_json(response))
                    return page.model_dump()["results"]
        except (ValueError, httpx.HTTPError, httpx.StreamError):
            raise BacktestError(503, "UNAVAILABLE") from None

    def read_strategies(self):
        return self._request("read_strategies", "strategies")

    def create_run(self, payload, actor, key, trace):
        if actor != "local-operator":
            raise BacktestError(403, "FORBIDDEN")
        return self._request("create_run", "runs", body=payload, key=key)

    def read_runs(self, values):
        return self._request("read_runs", "runs", params=values)

    def read_run(self, run_id):
        identity(run_id)
        return self._request("read_run", "runs/" + run_id)

    def read_results(self, run_id, values):
        identity(run_id)
        return self._request("read_results", "runs/" + run_id + "/results", params=values)

    def create_assessment(self, payload, actor, key, trace):
        if actor != "local-operator":
            raise BacktestError(403, "FORBIDDEN")
        return self._request("create_assessment", "assessments", body=payload, key=key)

    def read_assessment(self, assessment_id):
        identity(assessment_id)
        return self._request("read_assessment", "assessments/" + assessment_id)

    def read_reliability_report(self, report_id, values):
        identity(report_id)
        return self._request(
            "read_reliability_report", "reliability-reports/" + report_id, params=values
        )
