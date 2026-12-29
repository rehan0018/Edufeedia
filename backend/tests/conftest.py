"""
Pytest configuration for Edufeedia backend test suite.
Ensures tests execute deterministically in ENVIRONMENT=test with no accidental
production side effects and explicit per-process test signing key.
"""
import os
import sys

# Ensure backend and repo root are importable regardless of working directory
BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
REPO_DIR = os.path.abspath(os.path.join(BACKEND_DIR, ".."))
for p in (BACKEND_DIR, REPO_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("SECRET_KEY", "pytest_only_local_signing_key_do_not_use_in_production_2026")
os.environ.setdefault("EDUFEEDIA_ALLOW_SEED_DROP", "1")
