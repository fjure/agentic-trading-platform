"""The preview family requires authenticated exact proof and never uses the legacy enqueue relay."""

import json
from pathlib import Path
from unittest.mock import Mock

from fastapi.testclient import TestClient

from services.control_api.app import create_app
from services.control_api.auth import LocalAuth
from services.control_api.paper_guided_dto import (
    BASIS_ROUTE,
    CONFIRM_ROUTE,
    PREVIEW_ROUTE,
    GuidedPaperError,
)
from tests.contracts.test_control_api import ORIGIN, validate, write

_EXAMPLES = Path(__file__).resolve().parents[2] / "contracts/examples/v1"


def example(name):
    return json.loads((_EXAMPLES / (name + ".valid.json")).read_text(encoding="utf-8"))


def test_preview_family_authenticates_validates_and_reuses_only_typed_ports():
    paper = Mock(
        spec=["read_guided_basis", "preview_guided_limit", "confirm_guided_limit", "enqueue"]
    )
    request = example("ief-paperLimitPreviewRequestV1")
    paper.read_guided_basis.return_value = example("ief-paperLimitPreviewBasisV1") | {
        "symbol": "SPY"
    }
    paper.preview_guided_limit.return_value = example("ief-paperLimitPreviewV1") | request
    paper.confirm_guided_limit.return_value = example("paper-operation") | {
        "operationType": "PLACE_LIMIT_ORDER",
        "idempotencyKey": "action-key-00001",
    }
    auth = LocalAuth()
    client = TestClient(
        create_app(auth=auth, paper=paper), base_url=ORIGIN, client=("127.0.0.1", 44000)
    )
    command = example("ief-paperGuidedLimitOrderRequestV1")
    unauthorized = client.get(BASIS_ROUTE + "/SPY")
    assert unauthorized.status_code == 401
    validate("InvestmentProblemV1", unauthorized.json())
    assert not paper.mock_calls

    activated = write(client, "/api/v1/session", {"activationCode": auth.issue_activation_code()})
    assert activated.status_code == 204
    bad_origin = write(client, PREVIEW_ROUTE, request, Origin="https://elsewhere.invalid")
    assert bad_origin.status_code == 403
    validate("InvestmentProblemV1", bad_origin.json())
    bad_basis = client.get(BASIS_ROUTE + "/SPY", params={"ignored": "not-allowed"})
    assert bad_basis.status_code == 422
    validate("InvestmentProblemV1", bad_basis.json())
    bad_preview = write(client, PREVIEW_ROUTE, request | {"provenance": {"origin": "STRATEGY"}})
    assert bad_preview.status_code == 422
    validate("InvestmentProblemV1", bad_preview.json())
    assert not paper.mock_calls

    read = client.get(BASIS_ROUTE + "/SPY")
    assert read.status_code == 200 and read.headers["cache-control"] == "no-store"
    validate("PaperLimitPreviewBasisV1", read.json())
    assert paper.read_guided_basis.call_args.args[:2] == ("SPY", "local-operator")
    preview = write(client, PREVIEW_ROUTE, request)
    assert preview.status_code == 201 and preview.headers["cache-control"] == "no-store"
    validate("PaperLimitPreviewV1", preview.json())
    assert paper.preview_guided_limit.call_args.args[:3] == (
        request,
        "local-operator",
        "action-key-00001",
    )
    paper.confirm_guided_limit.side_effect = GuidedPaperError(409, "PREVIEW_CONSUMED")
    replay = write(client, CONFIRM_ROUTE, command)
    assert replay.status_code == 409 and replay.json()["code"] == "PREVIEW_CONSUMED"
    validate("InvestmentProblemV1", replay.json())
    paper.confirm_guided_limit.side_effect = None
    submitted = write(client, CONFIRM_ROUTE, command)
    assert submitted.status_code == 202
    validate("PaperOperation", submitted.json())
    assert paper.confirm_guided_limit.call_args.args[:3] == (
        command,
        "local-operator",
        "action-key-00001",
    )
    paper.enqueue.assert_not_called()
