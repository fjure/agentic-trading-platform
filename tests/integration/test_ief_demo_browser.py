"""Mandatory IEF J1/J2 browser acceptance inside the isolated database runner."""

from tests.integration.demo_browser_support import host


def test_ief09_demo_j1_j2_browser():
    host(ief=True)
