"""Bind sanitized JUnit results to the tested Angular build and source revision."""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "apps/dashboard/dist/dashboard"
LOCK = ROOT / "apps/dashboard/package-lock.json"
MANIFEST = ROOT / "scripts/ief-evidence/journeys.json"
FAMILIES = ("demo", "research", "paper", "guards")
LIMIT = 16 * 1024 * 1024


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def revision(expected):
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    if not re.fullmatch(r"[a-f0-9]{40}", expected) or head != expected:
        raise ValueError("Source revision mismatch")
    if subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=normal"],
                               cwd=ROOT, text=True).strip():
        raise ValueError("Working source differs from the evidence revision")
    return head


def verified_build():
    subprocess.run(
        [sys.executable, str(ROOT / "scripts/check-research-browser-build.py"),
         "check", str(BUILD)],
        cwd=ROOT, check=True, timeout=30,
    )
    return BUILD / "research-build.json"


def required_selectors():
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    groups = list(manifest["failureMatrix"].values())
    groups.extend(cases for journey in manifest["journeys"].values() for cases in journey.values())
    return {
        (case["selector"]["classname"], case["selector"]["name"])
        for group in groups for case in group if case["status"] == "READY"
    }


def report_cases(report, suite, selected):
    if not 0 < report.stat().st_size <= LIMIT:
        raise ValueError("Invalid JUnit size")
    raw = report.read_bytes()
    if b"<!" in raw.upper() or b"\0" in raw:
        raise ValueError("Invalid JUnit markup")
    document = ET.fromstring(raw)
    if document.tag not in {"testsuite", "testsuites"}:
        raise ValueError("Invalid JUnit root")
    for aggregate in document.iter():
        if aggregate.tag not in {"testsuites", "testsuite"}:
            continue
        for field in ("errors", "failures"):
            count = aggregate.get(field, "0")
            if not re.fullmatch(r"[0-9]{1,9}", count):
                raise ValueError("Invalid JUnit aggregate")
            if int(count):
                suite.set(field, "1")
    if not list(document.iter("testcase")):
        raise ValueError("JUnit contains no testcases")
    for row in document.iter("testcase"):
        selector = (row.get("classname"), row.get("name"))
        classname, name = selector if selector in selected else ("unselected", str(len(suite)))
        case = ET.SubElement(suite, "testcase", classname=classname, name=name)
        if row.get("status") is not None:
            status = row.get("status")
            case.set("status", status if status in {"run", "passed"} else "unverified")
        for child in row:
            if child.tag in {"failure", "error", "skipped"}:
                ET.SubElement(case, child.tag)


def record(reports, family, source, build_hash, output):
    suite = ET.Element("testsuite", name=family)
    properties = ET.SubElement(suite, "properties")
    ET.SubElement(properties, "property", name="ief.source_sha", value=source)
    ET.SubElement(properties, "property", name="ief.build_sha256", value=build_hash)
    selected = required_selectors()
    for report in reports:
        report_cases(report, suite, selected)
    ET.ElementTree(suite).write(output / f"{family}.xml", encoding="utf-8", xml_declaration=True)


def seal(output, source):
    build = output / "research-build.json"
    lock = output / "package-lock.json"
    build_hash = digest(build)
    evidence = {
        "schemaVersion": 1, "mode": "offline", "sourceSha": source,
        "manifestSha256": digest(MANIFEST),
        "build": {"path": build.name, "sha256": build_hash, "lockfilePath": lock.name,
                  "lockfileSha256": digest(lock)},
        "reports": [
            {"id": family, "path": f"{family}.xml", "sha256": digest(output / f"{family}.xml"),
             "sourceSha": source, "buildSha256": build_hash}
            for family in FAMILIES
        ],
    }
    (output / "bundle.json").write_text(
        json.dumps(evidence, indent=2) + "\n", encoding="utf-8", newline="\n"
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("build", "report", "seal"))
    parser.add_argument("--expected-sha", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--family", choices=FAMILIES)
    parser.add_argument("--junit", type=Path, action="append")
    args = parser.parse_args(argv)
    if (args.command == "report") != (args.family is not None and args.junit is not None):
        parser.error("report requires both --family and --junit")
    try:
        source = revision(args.expected_sha)
        args.output.mkdir(parents=True, exist_ok=True)
        if args.command == "seal":
            seal(args.output, source)
        else:
            build = verified_build()
            if args.command == "build":
                shutil.copyfile(build, args.output / build.name)
                shutil.copyfile(LOCK, args.output / LOCK.name)
            else:
                record(args.junit, args.family, source, digest(build), args.output)
    except (OSError, ValueError, ET.ParseError, subprocess.SubprocessError) as error:
        parser.exit(1, f"IEF-09 evidence recording failed ({type(error).__name__}).\n")


if __name__ == "__main__":
    main()
