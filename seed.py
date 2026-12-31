"""
Developer & Test Environment Convenience Entrypoint.
Delegates to backend/scripts/seed_demo_data.py to seed the local database.
"""

import sys
import os

# Add backend and backend/scripts to sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "backend")))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "backend", "scripts")))

from seed_demo_data import seed_demo_data

# Alias for backwards compatibility with existing test runners
seed_database = seed_demo_data

if __name__ == "__main__":
    import os
    from app.config import settings
    if settings.ENVIRONMENT not in ("development", "test"):
        raise RuntimeError("CRITICAL SECURITY GUARD: seed.py may only run when ENVIRONMENT is 'development' or 'test'.")
    if os.getenv("EDUFEEDIA_ALLOW_SEED_DROP", "").lower() not in ("1", "true", "yes") and "--confirm-wipe" not in sys.argv:
        raise RuntimeError("Pass --confirm-wipe or set EDUFEEDIA_ALLOW_SEED_DROP=1 to run destructive seed.")
    seed_demo_data()
