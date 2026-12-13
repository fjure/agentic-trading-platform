"""Fehlende, veraltete oder widersprüchliche IEF-Evidenz darf nicht grün werden."""

import copy
import hashlib
import importlib.util
import json
import runpy
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "ief_experience_evidence", ROOT / "scripts/check-ief-experience-evidence.py",
)
GATE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(GATE)
SOURCE = "a" * 40


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def encoded(value):
    return json.dumps(value, sort_keys=True).encode()


def fixture(tmp_path):
    manifest = json.loads(GATE.DEFAULT_MANIFEST.read_text("utf-8"))
    cases = GATE.manifest_cases(manifest)
    for index, case in enumerate(cases):
        report = sorted(GATE.REPORTS)[index % len(GATE.REPORTS)]
        case.update(status="READY", selector={
            "report": report, "classname": "synthetic." + report, "name": "required_case",
        })
    manifest_sha = digest(encoded(manifest))
    lock = b'{"lockfileVersion":3}'
    (tmp_path / "package-lock.json").write_bytes(lock)
    build = encoded({"sourceSha": SOURCE, "lockSha256": digest(lock),
                     "files": {"browser/index.html": "b" * 64}})
    (tmp_path / "research-build.json").write_bytes(build)
    evidence = {"schemaVersion": 1, "mode": "offline", "sourceSha": SOURCE,
                "manifestSha256": manifest_sha,
                "build": {"path": "research-build.json", "sha256": digest(build),
                          "lockfilePath": "package-lock.json", "lockfileSha256": digest(lock)},
                "reports": []}
    for report in sorted(GATE.REPORTS):
        root = ET.Element("testsuite", tests="1", errors="0", failures="0")
        properties = ET.SubElement(root, "properties")
        for name, value in (("ief.source_sha", SOURCE), ("ief.build_sha256", digest(build))):
            ET.SubElement(properties, "property", name=name, value=value)
        ET.SubElement(root, "testcase", classname="synthetic." + report, name="required_case")
        xml = ET.tostring(root, encoding="utf-8")
        (tmp_path / (report + ".xml")).write_bytes(xml)
        evidence["reports"].append({"id": report, "path": report + ".xml", "sha256": digest(xml),
                                    "sourceSha": SOURCE, "buildSha256": digest(build)})
    return manifest, manifest_sha, evidence


def check(tmp_path, values):
    return GATE.validate_evidence(*values, tmp_path.resolve(), SOURCE)


def change_report(tmp_path, evidence, edit):
    report = evidence["reports"][0]
    path = tmp_path / report["path"]
    root = ET.fromstring(path.read_bytes())
    edit(root)
    raw = ET.tostring(root)
    path.write_bytes(raw)
    report["sha256"] = digest(raw)


def test_shared_compound_selector_covers_groups_without_duplicate_execution(tmp_path):
    values = fixture(tmp_path)
    manifest, *_ = values
    result = check(tmp_path, values)
    assert result["status"] == "passed"
    assert set(result["caseStatus"]) == {case["id"] for case in GATE.manifest_cases(manifest)}
    assert result["humanValidation"] == result["realProviderValidation"] == "NOT_VERIFIED"
    assert "synthetic." not in json.dumps(result)


@pytest.mark.parametrize("terminal", ["skipped", "failure", "error"])
def test_required_nonpass_is_rejected(tmp_path, terminal):
    manifest, sha, evidence = fixture(tmp_path)
    change_report(tmp_path, evidence, lambda root: ET.SubElement(root.find("testcase"), terminal))
    if terminal == "skipped":
        assert check(tmp_path, (manifest, sha, evidence))["status"] == "blocked"
    else:
        with pytest.raises(GATE.EvidenceError, match="FAILED_JUNIT_CASE"):
            check(tmp_path, (manifest, sha, evidence))


def test_missing_required_row_blocks(tmp_path):
    manifest, sha, evidence = fixture(tmp_path)
    change_report(tmp_path, evidence, lambda root: root.find("testcase").set("name", "other_case"))
    assert check(tmp_path, (manifest, sha, evidence))["status"] == "blocked"


def test_duplicate_row_in_xml_rejected_even_when_passed(tmp_path):
    manifest, sha, evidence = fixture(tmp_path)
    change_report(
        tmp_path, evidence, lambda root: root.append(copy.deepcopy(root.find("testcase"))),
    )
    with pytest.raises(GATE.EvidenceError, match="DUPLICATE_JUNIT_CASE"):
        check(tmp_path, (manifest, sha, evidence))


def test_required_selector_repeated_in_another_report_blocks(tmp_path):
    manifest, sha, evidence = fixture(tmp_path)
    report_path = tmp_path / evidence["reports"][1]["path"]
    target = ET.fromstring(report_path.read_bytes()).find("testcase")
    change_report(tmp_path, evidence, lambda root: root.append(target))
    assert check(tmp_path, (manifest, sha, evidence))["status"] == "blocked"


@pytest.mark.parametrize("defect", ["source", "build", "property_missing"])
def test_junit_provenance_is_required(tmp_path, defect):
    manifest, sha, evidence = fixture(tmp_path)
    def edit(root):
        properties = root.find("properties")
        if defect == "property_missing":
            root.remove(properties)
        else:
            properties[0 if defect == "source" else 1].set("value", "c" * 64)
    change_report(tmp_path, evidence, edit)
    with pytest.raises(GATE.EvidenceError, match="JUNIT_PROVENANCE"):
        check(tmp_path, (manifest, sha, evidence))


@pytest.mark.parametrize("defect", ["artifact_hash", "missing_file", "old_sha", "old_manifest",
                                  "missing_report", "duplicate_report", "traversal"])
def test_bundle_identity_and_artifacts_fail_closed(tmp_path, defect):
    manifest, sha, evidence = fixture(tmp_path)
    if defect == "artifact_hash":
        (tmp_path / "research-build.json").write_bytes(b"changed")
    elif defect == "missing_file":
        (tmp_path / "demo.xml").unlink()
    elif defect == "old_sha":
        evidence["sourceSha"] = "d" * 40
    elif defect == "old_manifest":
        evidence["manifestSha256"] = "d" * 64
    elif defect == "missing_report":
        evidence["reports"].pop()
    elif defect == "duplicate_report":
        evidence["reports"][-1] = evidence["reports"][0]
    else:
        evidence["build"]["path"] = "../research-build.json"
    with pytest.raises((GATE.EvidenceError, OSError)):
        check(tmp_path, (manifest, sha, evidence))


@pytest.mark.parametrize("defect", ["old_source", "old_lock", "no_index", "escape", "bad_hash"])
def test_canonical_build_document_is_validated(tmp_path, defect):
    manifest, sha, evidence = fixture(tmp_path)
    path = tmp_path / "research-build.json"
    build = json.loads(path.read_bytes())
    if defect == "old_source":
        build["sourceSha"] = "e" * 40
    elif defect == "old_lock":
        build["lockSha256"] = "e" * 64
    elif defect == "no_index":
        build["files"] = {"browser/chunk.js": "f" * 64}
    elif defect == "escape":
        build["files"]["browser/../secret"] = "f" * 64
    else:
        build["files"]["browser/index.html"] = "wrong"
    raw = encoded(build)
    path.write_bytes(raw)
    evidence["build"]["sha256"] = digest(raw)
    with pytest.raises(GATE.EvidenceError, match="BUILD_"):
        check(tmp_path, (manifest, sha, evidence))


def test_pending_selector_never_passes(tmp_path):
    manifest, sha, evidence = fixture(tmp_path)
    first = manifest["journeys"]["J1"]["positive"][0]
    first.update(status="PENDING", selector=None)
    evidence["manifestSha256"] = sha = digest(encoded(manifest))
    result = check(tmp_path, (manifest, sha, evidence))
    assert result["status"] == "blocked"
    assert result["caseStatus"][first["id"]] == "pending_selector"


@pytest.mark.parametrize("defect", ["missing_journey", "missing_failures", "empty", "duplicate_id"])
def test_manifest_structural_requirements_cannot_be_removed(tmp_path, defect):
    manifest, _, _ = fixture(tmp_path)
    if defect == "missing_journey":
        manifest["journeys"].pop("J6")
    elif defect == "missing_failures":
        manifest["failureMatrix"].pop("AUTH_CONTEXT")
    elif defect == "empty":
        manifest["journeys"]["J5"]["negative"] = []
    else:
        manifest["journeys"]["J6"]["positive"] = manifest["journeys"]["J1"]["positive"]
    with pytest.raises(GATE.EvidenceError):
        GATE.manifest_cases(manifest)


def test_cli_redacts_untrusted_failure_payload_and_overwrites_stale_pass(tmp_path, capsys):
    manifest, _, evidence = fixture(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_bytes(encoded(manifest))
    evidence["manifestSha256"] = digest(manifest_path.read_bytes())
    report = evidence["reports"][0]
    path = tmp_path / report["path"]
    raw = b'<!DOCTYPE testsuite [<!ENTITY x "SYNTHETIC_PRIVATE_TEXT">]><testsuite />'
    path.write_bytes(raw)
    report["sha256"] = digest(raw)
    evidence_path = tmp_path / "evidence.json"
    evidence_path.write_bytes(encoded(evidence))
    output = tmp_path / "result.json"
    output.write_text('{"status":"passed"}')
    assert GATE.main(["--manifest", str(manifest_path), "--evidence", str(evidence_path),
                      "--root", str(tmp_path), "--expected-sha", SOURCE,
                      "--output", str(output)]) == 1
    assert json.loads(output.read_text())["status"] == "blocked"
    assert "SYNTHETIC_PRIVATE_TEXT" not in capsys.readouterr().out + output.read_text()


def test_duplicate_json_fields_rejected_without_using_last_value(tmp_path):
    path = tmp_path / "duplicate.json"
    path.write_text('{"schemaVersion":1,"schemaVersion":2}')
    with pytest.raises(GATE.EvidenceError, match="DUPLICATE_JSON_FIELD"):
        GATE.read_json(path)


def test_deeply_nested_invalid_json_cannot_leave_stale_success(tmp_path, capsys):
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text("[" * 5000 + "0" + "]" * 5000)
    output = tmp_path / "result.json"
    output.write_text('{"status":"passed"}')
    assert GATE.main(["--manifest", str(manifest_path), "--evidence", str(tmp_path / "missing"),
                      "--root", str(tmp_path), "--expected-sha", SOURCE,
                      "--output", str(output)]) == 1
    assert json.loads(output.read_text())["status"] == "blocked"
    assert "Traceback" not in capsys.readouterr().out


@pytest.mark.parametrize("aggregate", ["errors", "failures"])
def test_recording_preserves_suite_failure_and_redacts_unselected_rows(tmp_path, aggregate):
    producer = runpy.run_path(str(ROOT / "scripts/record-ief-experience-evidence.py"))
    raw = tmp_path / "raw.xml"
    raw.write_text(
        f'<testsuite {aggregate}="1">'
        '<testcase classname="synthetic" name="required_case"/>'
        '<testcase classname="untrusted" name="SYNTHETIC_PRIVATE_TEXT"/>'
        "</testsuite>",
    )
    sanitized = ET.Element("testsuite")
    producer["report_cases"](raw, sanitized, {("synthetic", "required_case")})
    assert sanitized.get(aggregate) == "1"
    assert sanitized.find('testcase[@classname="synthetic"]') is not None
    assert sanitized.find('testcase[@classname="unselected"]') is not None
    assert "SYNTHETIC_PRIVATE_TEXT" not in ET.tostring(sanitized, encoding="unicode")
