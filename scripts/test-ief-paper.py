"""Build disposable Paper test-clock images and run the offline IEF Paper checks."""

import argparse
import hashlib
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.request import urlopen
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests.integration.paper_clock.runtime import COMMIT, SOURCE_SHA256  # noqa: E402


def build(prefix, source, directory):
    base = f"{prefix}-app:local"
    subprocess.run([
        "docker", "build", "--platform", "linux/amd64", "--tag", base,
        "--build-arg", f"SOURCE_REVISION={source}", "--file", "infra/containers/Dockerfile", ".",
    ], check=True, cwd=ROOT, timeout=600)
    archive = directory / f"libfaketime-{COMMIT}.tar.gz"
    with urlopen(f"https://codeload.github.com/wolfcw/libfaketime/tar.gz/{COMMIT}",
                 timeout=60) as response:
        body = response.read(2 * 1024 * 1024 + 1)
    if hashlib.sha256(body).hexdigest() != SOURCE_SHA256:
        raise ValueError("Pinned test-clock source differs")
    archive.write_bytes(body)
    dockerfile = ROOT / "tests/integration/paper_clock/Dockerfile"
    env = {}
    for service in ("postgres", "python"):
        tag = f"{prefix}-{service}:local"
        subprocess.run([
            "docker", "build", "--platform", "linux/amd64", "--file", str(dockerfile),
            "--build-arg", f"PYTHON_BASE={base}", "--target", f"{service}-clock",
            "--tag", tag, str(directory),
        ], check=True, cwd=ROOT, timeout=780)
        identity = subprocess.check_output(
            ["docker", "image", "inspect", tag, "--format", "{{.Id}}"], text=True, timeout=20,
        ).strip()
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", identity):
            raise ValueError("Invalid local test image identity")
        env[f"PAPER_TEST_CLOCK_{service.upper()}_IMAGE"] = identity
    return env


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if any((output / name).exists() for name in ("paper.xml", "paper-browser.xml")):
        parser.error("Use a fresh output directory for the Paper reports")
    prefix = "atl-ief-paper-" + uuid4().hex[:12]
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    try:
        with tempfile.TemporaryDirectory(prefix=prefix) as temporary:
            overrides = build(prefix, revision, Path(temporary))
            env = os.environ | overrides | {"PAPER_INTEGRATION_TEST_CLOCK": "1"}
            sql = subprocess.run([
                sys.executable, "-m", "pytest", "-q", "--show-capture=no",
                "tests/integration/test_paper_test_clock.py",
                "tests/integration/test_paper_lifecycle.py::test_paper_lifecycle_postgres",
                "tests/integration/test_paper_human_orders.py::test_paper_guided_http_sql_fill_chain",
                "tests/integration/test_paper_human_orders.py::"
                "test_paper_guided_unknown_activity_recovery",
                "--junitxml", str(output / "paper.xml"),
            ], cwd=ROOT, env=env, check=False, timeout=600)
            chromium = subprocess.run([
                sys.executable, "-m", "tests.integration.paper_browser_support", "host",
            ], cwd=ROOT, env=env | {
                "PAPER_BROWSER_EXPERIENCE": "1",
                "PAPER_BROWSER_JUNIT": str(output / "paper-browser.xml"),
            }, check=False, timeout=600)
            return int(sql.returncode != 0 or chromium.returncode != 0)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"Isolated IEF Paper runner failed ({type(error).__name__}).", file=sys.stderr)
        return 2
    finally:
        for service in ("python", "postgres", "app"):
            subprocess.run(
                ["docker", "image", "rm", f"{prefix}-{service}:local"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False, timeout=30,
            )


if __name__ == "__main__":
    sys.exit(main())
