"""Regression test for SEC-4: COOP/CORP headers across API and Nginx configs."""

import pathlib


def test_coop_and_corp_headers_configured():
    for rel in ("backend/app/main.py", "frontend/nginx.conf", "frontend/nginx.brotli.conf"):
        text = pathlib.Path(rel).read_text(encoding="utf-8")
        assert "Cross-Origin-Opener-Policy" in text, f"Missing COOP in {rel}"
        assert "Cross-Origin-Resource-Policy" in text, f"Missing CORP in {rel}"
