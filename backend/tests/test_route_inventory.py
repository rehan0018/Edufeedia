"""
Route Inventory Security Gate (P0-12 / I.2).
Walks every registered route on the FastAPI app and fails if ANY endpoint lacks
an authentication/authorization dependency unless it is explicitly listed in the
minimal PUBLIC_ROUTES allowlist.
"""

from fastapi.routing import APIRoute
from app.main import app

# Explicit minimal allowlist of intentionally public / pre-auth endpoints.
PUBLIC_ROUTES = {
    ("GET", "/"),
    ("GET", "/live"),
    ("GET", "/health"),
    ("GET", "/api/health"),
    ("GET", "/api/v1/health"),
    ("GET", "/ready"),
    ("GET", "/api/ready"),
    ("GET", "/api/v1/ready"),
    # Prometheus/admin metrics endpoints check X-Metrics-Token or Bearer token internally
    ("GET", "/metrics"),
    ("GET", "/metrics/prometheus"),
    # Pre-auth authentication lifecycle endpoints
    ("POST", "/api/v1/auth/register"),
    ("POST", "/api/v1/auth/register-parent"),
    ("POST", "/api/v1/auth/login"),
    ("POST", "/api/v1/auth/refresh"),
    ("POST", "/api/v1/auth/activate-invite"),
    ("POST", "/api/v1/auth/forgot-password"),
    ("POST", "/api/v1/auth/reset-password"),
    ("POST", "/api/v1/auth/google"),
    # Intentionally public discovery catalog / policy metadata (read-only)
    ("GET", "/api/v1/discovery/search"),
    ("GET", "/api/v1/discovery/sources"),
    ("GET", "/api/v1/discovery/scoring-policy"),
    ("GET", "/api/v1/discovery/transcript/{video_id}"),
}

AUTH_DEPENDENCY_NAMES = {
    "get_current_user",
    "get_current_user_optional",
    "get_kids_context",
    "get_device_context",
    "require_parent_pin_verified",
    "require_learning_access",
    "require_ai_access",
    "require_staff_access",
    "require_student",
    "require_teacher",
    "require_school_admin",
    "require_parent",
    "oauth2_scheme",
    "RoleChecker",
}


def _has_auth_dependency(dependant) -> bool:
    call = getattr(dependant, "call", None)
    if call is not None:
        name = getattr(call, "__name__", None) or type(call).__name__
        if name in AUTH_DEPENDENCY_NAMES or isinstance(call, object) and type(call).__name__ == "RoleChecker":
            return True
    for sub in getattr(dependant, "dependencies", []) or []:
        if _has_auth_dependency(sub):
            return True
    return False


def test_every_route_is_authenticated_or_explicitly_public():
    unguarded = []
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
            key = (method, route.path)
            if key in PUBLIC_ROUTES:
                continue
            if not _has_auth_dependency(route.dependant):
                unguarded.append(f"{method} {route.path} ({route.name})")

    assert not unguarded, (
        "Unguarded routes detected without auth dependency or PUBLIC_ROUTES allowlist:\n  "
        + "\n  ".join(unguarded)
    )
