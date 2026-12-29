"""Regression tests for Batch B (UX-1, UX-2, UX-4, PERF-3)."""

import pathlib


def test_batch_b_responsive_a11y_empty_state_and_font_cleanup():
    navbar = pathlib.Path("frontend/src/components/Navbar.jsx").read_text(encoding="utf-8")
    assert "app-header" in navbar
    assert "flexWrap: 'wrap'" in navbar
    assert "e.key === 'Escape'" in navbar
    assert "nav.flashcards" in navbar

    css = pathlib.Path("frontend/src/styles/globals.css").read_text(encoding="utf-8")
    assert "@media (max-width: 1280px)" in css
    assert "prefers-reduced-motion: reduce" in css
    assert ".header-xp-pills" in css

    kids = pathlib.Path("frontend/src/components/KidsDashboard.jsx").read_text(encoding="utf-8")
    assert "displayedItems.length === 0" in kids
    assert "Show All Adventures" in kids

    app = pathlib.Path("frontend/src/App.jsx").read_text(encoding="utf-8")
    assert "document.title =" in app
    assert 'aria-live="polite"' in app
    assert "mainContentRef.current?.focus" in app

    html = pathlib.Path("frontend/index.html").read_text(encoding="utf-8")
    assert "font-awesome" not in html.lower()
    assert "cdnjs.cloudflare.com" not in html.lower()

    for ng in ("frontend/nginx.conf", "frontend/nginx.brotli.conf"):
        assert "cdnjs.cloudflare.com" not in pathlib.Path(ng).read_text(encoding="utf-8")
