"""Prüft ausschließlich SHA-gebundene Offline-Evidenz, niemals menschliche Freigaben."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from xml.etree import ElementTree as ET

JOURNEYS = tuple(f"J{number}" for number in range(1, 7))
FAILURE_GROUPS = (
    "AUTH_CONTEXT", "DATA_QUALITY", "SEPARATE_AUTHORIZATIONS", "PROVIDER_BUDGET",
    "RECOVERY_IDEMPOTENCY", "SAFETY_ISOLATION", "ACCESSIBILITY_NAVIGATION",
)
REPORTS = frozenset({"demo", "research", "paper", "guards"})
SHA = re.compile(r"[0-9a-f]{40}\Z")
HASH = re.compile(r"[0-9a-f]{64}\Z")
CASE = re.compile(r"IEF-[A-Z0-9]+(?:-[A-Z0-9]+)*\Z")
SAFE_PATH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,255}\Z")
DEFAULT_MANIFEST = Path(__file__).resolve().parent / "ief-evidence/journeys.json"


class EvidenceError(ValueError):
    """Nur feste Fehlercodes verlassen den Parser, keine Pfade oder Reporttexte."""


def require(condition, code):
    if not condition:
        raise EvidenceError(code)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "DUPLICATE_JSON_FIELD")
        result[key] = value
    return result


def read_json(path):
    raw = path.read_bytes()
    require(len(raw) <= 2 * 1024 * 1024, "OVERSIZE_JSON")
    return json.loads(raw, object_pairs_hook=_unique), hashlib.sha256(raw).hexdigest()


def fields(value, expected, code):
    require(isinstance(value, dict) and set(value) == set(expected), code)


def exact_text(value):
    return isinstance(value, str) and 0 < len(value) <= 1024 and all(
        ord(char) >= 32 and ord(char) != 127 for char in value
    )


def manifest_cases(manifest):
    fields(manifest, {"schemaVersion", "packageId", "mode", "journeys", "failureMatrix"},
           "INVALID_MANIFEST")
    require(type(manifest["schemaVersion"]) is int and manifest["schemaVersion"] == 1
            and manifest["packageId"] == "IEF-09" and manifest["mode"] == "offline",
            "INVALID_MANIFEST")
    fields(manifest["journeys"], JOURNEYS, "INCOMPLETE_JOURNEYS")
    fields(manifest["failureMatrix"], FAILURE_GROUPS, "INCOMPLETE_FAILURE_MATRIX")
    groups = []
    for journey in JOURNEYS:
        entry = manifest["journeys"][journey]
        fields(entry, {"positive", "negative"}, "INCOMPLETE_JOURNEY_CASES")
        groups.extend(entry.values())
    groups.extend(manifest["failureMatrix"].values())
    cases = []
    identifiers = set()
    for group in groups:
        require(isinstance(group, list) and bool(group), "EMPTY_REQUIRED_GROUP")
        for case in group:
            fields(case, {"id", "status", "selector"}, "INVALID_MANIFEST_CASE")
            identifier, status, selector = (case[key] for key in ("id", "status", "selector"))
            require(isinstance(identifier, str) and CASE.fullmatch(identifier)
                    and identifier not in identifiers, "DUPLICATE_OR_INVALID_CASE_ID")
            identifiers.add(identifier)
            require(status in {"READY", "PENDING"}, "INVALID_CASE_STATUS")
            if status == "PENDING":
                require(selector is None, "PENDING_SELECTOR_MUST_BE_NULL")
            else:
                fields(selector, {"report", "classname", "name"}, "INVALID_SELECTOR")
                require(selector["report"] in REPORTS and exact_text(selector["classname"])
                        and exact_text(selector["name"]), "INVALID_SELECTOR")
            cases.append(case)
    return cases


def artifact(root, path, digest, *, max_bytes=None):
    require(isinstance(path, str) and SAFE_PATH.fullmatch(path)
            and all(part not in {"", ".", ".."} for part in path.split("/")),
            "INVALID_ARTIFACT_PATH")
    require(isinstance(digest, str) and HASH.fullmatch(digest), "INVALID_ARTIFACT_HASH")
    target = (root / path).resolve(strict=True)
    require(target.is_relative_to(root) and target.is_file(), "ARTIFACT_OUTSIDE_ROOT")
    size = target.stat().st_size
    require(size > 0 and (max_bytes is None or size <= max_bytes), "INVALID_ARTIFACT_SIZE")
    check = hashlib.sha256()
    with target.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            check.update(block)
    require(check.hexdigest() == digest, "ARTIFACT_HASH_MISMATCH")
    return target


def parse_junit(raw, source_sha, build_sha):
    require(len(raw) <= 16 * 1024 * 1024 and b"<!" not in raw.upper() and b"\x00" not in raw,
            "UNSAFE_JUNIT")
    without_header = re.sub(rb"^\s*<\?xml[^?]*\?>", b"", raw, count=1)
    require(b"<?" not in without_header, "UNSAFE_JUNIT")
    document = ET.fromstring(raw)
    require(document.tag in {"testsuite", "testsuites"}, "INVALID_JUNIT_ROOT")
    expected = {"ief.source_sha": source_sha, "ief.build_sha256": build_sha}
    found = set()
    for properties in document.iter("properties"):
        seen = set()
        for prop in properties:
            require(prop.tag == "property" and prop.get("name") not in seen,
                    "INVALID_JUNIT_PROPERTIES")
            name = prop.get("name")
            seen.add(name)
            if name in expected:
                require(prop.get("value") == expected[name], "JUNIT_PROVENANCE_MISMATCH")
                found.add(name)
    require(found == set(expected), "MISSING_JUNIT_PROVENANCE")
    for suite in document.iter():
        if suite.tag in {"testsuite", "testsuites"}:
            for name in ("failures", "errors"):
                value = suite.get(name, "0")
                require(value.isascii() and value.isdigit() and int(value) == 0,
                        "FAILED_JUNIT_SUITE")
    results = {}
    for case in document.iter("testcase"):
        selector = case.get("classname"), case.get("name")
        require(all(exact_text(part) for part in selector), "INVALID_JUNIT_SELECTOR")
        require(selector not in results, "DUPLICATE_JUNIT_CASE")
        children = [child.tag for child in case]
        require(all(tag in {"failure", "error", "skipped", "properties", "system-out",
                            "system-err"} for tag in children), "INVALID_JUNIT_CASE")
        terminal = [tag for tag in children if tag in {"failure", "error", "skipped"}]
        require(len(terminal) <= 1, "INVALID_JUNIT_CASE")
        require(case.get("status") in {None, "run", "passed"}, "NONEXECUTED_JUNIT_CASE")
        status = "passed" if not terminal else "skipped" if terminal == ["skipped"] else "failed"
        require(status != "failed", "FAILED_JUNIT_CASE")
        results[selector] = status
    require(bool(results), "EMPTY_JUNIT")
    return results


def validate_evidence(manifest, manifest_sha, evidence, root, source_sha):
    cases = manifest_cases(manifest)
    fields(evidence, {"schemaVersion", "mode", "sourceSha", "manifestSha256", "build", "reports"},
           "INVALID_EVIDENCE")
    require(type(evidence["schemaVersion"]) is int and evidence["schemaVersion"] == 1
            and evidence["mode"] == "offline", "INVALID_EVIDENCE")
    require(isinstance(source_sha, str) and SHA.fullmatch(source_sha)
            and evidence["sourceSha"] == source_sha, "SOURCE_SHA_MISMATCH")
    require(evidence["manifestSha256"] == manifest_sha, "MANIFEST_HASH_MISMATCH")
    build = evidence["build"]
    fields(build, {"path", "sha256", "lockfilePath", "lockfileSha256"}, "INVALID_BUILD")
    build_path = artifact(root, build["path"], build["sha256"], max_bytes=2 * 1024 * 1024)
    build_document, build_document_sha = read_json(build_path)
    require(build_document_sha == build["sha256"], "ARTIFACT_HASH_MISMATCH")
    fields(build_document, {"sourceSha", "lockSha256", "files"}, "INVALID_BUILD_DOCUMENT")
    require(build_document["sourceSha"] == source_sha
            and build_document["lockSha256"] == build["lockfileSha256"],
            "BUILD_PROVENANCE_MISMATCH")
    files = build_document["files"]
    require(isinstance(files, dict) and 1 <= len(files) <= 10000
            and "browser/index.html" in files, "INVALID_BUILD_FILES")
    for name, value in files.items():
        require(isinstance(name, str) and SAFE_PATH.fullmatch(name)
                and name.startswith("browser/")
                and all(part not in {"", ".", ".."} for part in name.split("/"))
                and isinstance(value, str) and HASH.fullmatch(value), "INVALID_BUILD_FILES")
    require(build["path"] != build["lockfilePath"], "DUPLICATE_ARTIFACT_PATH")
    artifact(root, build["lockfilePath"], build["lockfileSha256"], max_bytes=16 * 1024 * 1024)
    reports = evidence["reports"]
    require(isinstance(reports, list) and len(reports) == len(REPORTS), "MISSING_REPORTS")
    observed, paths = {}, {build["path"], build["lockfilePath"]}
    for report in reports:
        fields(report, {"id", "path", "sha256", "sourceSha", "buildSha256"}, "INVALID_REPORT")
        identity = report["id"]
        require(isinstance(identity, str) and identity in REPORTS and identity not in observed,
                "DUPLICATE_OR_INVALID_REPORT")
        require(report["sourceSha"] == source_sha and report["buildSha256"] == build["sha256"],
                "REPORT_PROVENANCE_MISMATCH")
        require(report["path"] not in paths, "DUPLICATE_ARTIFACT_PATH")
        paths.add(report["path"])
        path = artifact(root, report["path"], report["sha256"], max_bytes=16 * 1024 * 1024)
        raw = path.read_bytes()
        require(hashlib.sha256(raw).hexdigest() == report["sha256"], "ARTIFACT_HASH_MISMATCH")
        observed[identity] = parse_junit(raw, source_sha, build["sha256"])
    states = {}
    for case in cases:
        if case["status"] == "PENDING":
            states[case["id"]] = "pending_selector"
            continue
        selector = case["selector"]
        target = selector["classname"], selector["name"]
        matches = [report for report, values in observed.items() if target in values]
        if matches != [selector["report"]]:
            states[case["id"]] = "duplicate" if len(matches) > 1 else "missing"
        else:
            states[case["id"]] = observed[selector["report"]][target]
    return {
        "schemaVersion": 1, "mode": "offline", "sourceSha": source_sha,
        "manifestSha256": manifest_sha, "buildSha256": build["sha256"],
        "lockfileSha256": build["lockfileSha256"],
        "status": "passed" if all(state == "passed" for state in states.values()) else "blocked",
        "caseStatus": states,
        "humanValidation": "NOT_VERIFIED", "realProviderValidation": "NOT_VERIFIED",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--expected-sha", required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        manifest, manifest_sha = read_json(args.manifest)
        manifest_cases(manifest)
        evidence, _ = read_json(args.evidence)
        result = validate_evidence(
            manifest, manifest_sha, evidence, args.root.resolve(strict=True), args.expected_sha,
        )
    except (EvidenceError, ValueError, TypeError, KeyError, OSError, UnicodeError,
            RecursionError, ET.ParseError):
        # Do not echo malformed source paths, selector names or exception/provider text.
        result = {"schemaVersion": 1, "mode": "offline", "status": "blocked",
                  "reason": "INVALID_OR_MISSING_EVIDENCE", "humanValidation": "NOT_VERIFIED",
                  "realProviderValidation": "NOT_VERIFIED"}
    output = json.dumps(result, sort_keys=True, indent=2) + "\n"
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output, encoding="utf-8")
    print(output, end="")
    return int(result["status"] != "passed")


if __name__ == "__main__":
    raise SystemExit(main())
