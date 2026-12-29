import os
import secrets
from pathlib import Path
from typing import Optional
from dotenv import load_dotenv

# Absolute path to the project root directory
BASE_DIR = Path(__file__).resolve().parent.parent.parent
env_file = BASE_DIR / ".env"
if env_file.exists():
    load_dotenv(dotenv_path=env_file)
else:
    load_dotenv()

# Known public/placeholder signing keys that must NEVER be accepted outside ENVIRONMENT=test
KNOWN_PUBLIC_SECRET_KEYS = frozenset([
    "edufeedia-dev-only-insecure-test-signing-key-32chars",
    "test_secret_key_for_ci_pipeline_verification_only_64_characters_long",
    "change-in-production",
    "secret_key_2026",
])

_EPHEMERAL_DEV_SECRET = secrets.token_urlsafe(48)
_TEST_ONLY_SECRET = "pytest_only_local_signing_key_do_not_use_in_production_2026"


def _has_sufficient_entropy(secret: str) -> bool:
    """Checks minimum length and character diversity of a signing key."""
    if not secret or len(secret) < 32:
        return False
    if len(set(secret)) < 12:
        return False
    return True


def _is_weak_or_known_secret(secret: Optional[str]) -> bool:
    if not secret:
        return True
    low = secret.lower().strip()
    if secret in KNOWN_PUBLIC_SECRET_KEYS or low in KNOWN_PUBLIC_SECRET_KEYS:
        return True
    forbidden_patterns = (
        "change-in-production",
        "edufeedia_dev",
        "dev-only",
        "secret_key_2026",
        "insecure-test",
        "replace-with",
        "your-secret",
    )
    if any(p in low for p in forbidden_patterns):
        return True
    return not _has_sufficient_entropy(secret)


class Settings:
    PROJECT_NAME: str = os.getenv("PROJECT_NAME", "Edufeedia API")
    ENVIRONMENT: str = os.getenv("ENVIRONMENT", "production").lower()
    ALGORITHM: str = os.getenv("ALGORITHM", "HS256")
    ACCESS_TOKEN_EXPIRE_MINUTES: int = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "15"))
    REFRESH_TOKEN_EXPIRE_DAYS: int = int(os.getenv("REFRESH_TOKEN_EXPIRE_DAYS", "7"))
    KIDS_TOKEN_EXPIRE_MINUTES: int = int(os.getenv("KIDS_TOKEN_EXPIRE_MINUTES", "120"))
    JWT_ISSUER: str = os.getenv("JWT_ISSUER", "edufeedia-api")
    JWT_AUDIENCE: str = os.getenv("JWT_AUDIENCE", "edufeedia-app")

    # Public application URL for emailed links (activation, password reset, blocked page)
    PUBLIC_BASE_URL: str = os.getenv("PUBLIC_BASE_URL", "http://localhost:5173").rstrip("/")

    # Feature flags (fail-closed defaults)
    GOOGLE_OAUTH_ENABLED: bool = os.getenv("GOOGLE_OAUTH_ENABLED", "false").lower() in ("true", "1", "yes")
    GOOGLE_CLIENT_ID: Optional[str] = os.getenv("GOOGLE_CLIENT_ID") or None
    VISUAL_SOLVER_ENABLED: bool = os.getenv("VISUAL_SOLVER_ENABLED", "false").lower() in ("true", "1", "yes")
    DOCS_ENABLED: bool = os.getenv("DOCS_ENABLED", "").lower() in ("true", "1", "yes")

    # Explicit development vs production origins
    DEFAULT_DEV_ORIGINS: str = "http://localhost:3000,http://127.0.0.1:3000,http://localhost:5173,http://127.0.0.1:5173"
    ALLOWED_ORIGINS_RAW: str = os.getenv("ALLOWED_ORIGINS", DEFAULT_DEV_ORIGINS)

    # Restricted CORS methods and headers
    CORS_ALLOW_METHODS: list = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
    CORS_ALLOW_HEADERS: list = [
        "Authorization", "Content-Type", "X-Requested-With",
        "X-Request-ID", "X-Parent-Verified-Token", "X-Metrics-Token",
        "Idempotency-Key", "Accept", "Origin",
    ]
    DEMO_MODE: bool = os.getenv("DEMO_MODE", "false").lower() in ("true", "1", "yes")
    REFRESH_COOKIE_NAME: str = os.getenv("REFRESH_COOKIE_NAME", "edufeedia_refresh")
    COOKIE_SECURE: bool = False
    COOKIE_SAMESITE: str = os.getenv("COOKIE_SAMESITE", "lax").lower()
    REQUEST_TIMEOUT_SECONDS: float = float(os.getenv("REQUEST_TIMEOUT_SECONDS", "30.0"))
    AI_REQUEST_TIMEOUT_SECONDS: float = float(os.getenv("AI_REQUEST_TIMEOUT_SECONDS", "60.0"))

    def __init__(self):
        self.ENVIRONMENT = os.getenv("ENVIRONMENT", "production").lower()
        self.DEMO_MODE = os.getenv("DEMO_MODE", "false").lower() in ("true", "1", "yes")
        self.ALLOWED_ORIGINS_RAW = os.getenv("ALLOWED_ORIGINS", self.DEFAULT_DEV_ORIGINS)
        self.PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "http://localhost:5173").rstrip("/")
        self.ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "15"))
        self.REFRESH_TOKEN_EXPIRE_DAYS = int(os.getenv("REFRESH_TOKEN_EXPIRE_DAYS", "7"))
        self.KIDS_TOKEN_EXPIRE_MINUTES = int(os.getenv("KIDS_TOKEN_EXPIRE_MINUTES", "120"))
        self.JWT_ISSUER = os.getenv("JWT_ISSUER", "edufeedia-api")
        self.JWT_AUDIENCE = os.getenv("JWT_AUDIENCE", "edufeedia-app")
        self.GOOGLE_OAUTH_ENABLED = os.getenv("GOOGLE_OAUTH_ENABLED", "false").lower() in ("true", "1", "yes")
        self.GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID") or None
        self.VISUAL_SOLVER_ENABLED = os.getenv("VISUAL_SOLVER_ENABLED", "false").lower() in ("true", "1", "yes")
        docs_env = os.getenv("DOCS_ENABLED", "").lower()
        self.DOCS_ENABLED = (
            docs_env in ("true", "1", "yes")
            if docs_env
            else (self.ENVIRONMENT != "production")
        )
        cookie_sec_env = os.getenv("COOKIE_SECURE", "").lower()
        self.COOKIE_SECURE = (
            cookie_sec_env in ("true", "1", "yes")
            if cookie_sec_env
            else (self.ENVIRONMENT in ("production", "staging"))
        )
        self.COOKIE_SAMESITE = os.getenv("COOKIE_SAMESITE", "lax").lower()
        self.REQUEST_TIMEOUT_SECONDS = float(os.getenv("REQUEST_TIMEOUT_SECONDS", "30.0"))
        self.AI_REQUEST_TIMEOUT_SECONDS = float(os.getenv("AI_REQUEST_TIMEOUT_SECONDS", "60.0"))

        env_secret = os.getenv("SECRET_KEY")

        if self.ENVIRONMENT == "test":
            self.SECRET_KEY = env_secret or _TEST_ONLY_SECRET
            return

        if self.ENVIRONMENT in ("production", "staging"):
            errors = []
            if self.ENVIRONMENT == "production" and self.DEMO_MODE:
                errors.append("• DEMO_MODE: Demo mode cannot be enabled in production.")
            if _is_weak_or_known_secret(env_secret):
                errors.append(
                    "• SECRET_KEY: Must be a strong, random 32+ character string with sufficient entropy "
                    "(cannot use repository constants or placeholders)."
                )

            if self.ENVIRONMENT == "production":
                raw_origins = os.getenv("ALLOWED_ORIGINS", "").strip()
                if not raw_origins or raw_origins == "*":
                    errors.append(
                        "• ALLOWED_ORIGINS: Wildcard '*' or missing origins disallowed in production. "
                        "Provide explicit comma-separated origins (e.g. 'https://app.edufeedia.com')."
                    )

                db_url = os.getenv("DATABASE_URL", "")
                if not db_url or "sqlite" in db_url.lower():
                    errors.append(
                        "• DATABASE_URL: Production requires a managed PostgreSQL database "
                        "(e.g. Render PostgreSQL or Supabase)."
                    )

                redis_url = os.getenv("REDIS_URL", "")
                if not redis_url:
                    errors.append(
                        "• REDIS_URL: Production requires a Redis instance for token revocation, "
                        "rate limiting, and OTP verification."
                    )

                smtp_host = os.getenv("SMTP_HOST", "")
                smtp_user = os.getenv("SMTP_USER", "")
                smtp_pass = os.getenv("SMTP_PASSWORD", "")
                if not (smtp_host and smtp_user and smtp_pass):
                    errors.append(
                        "• SMTP_HOST, SMTP_USER, SMTP_PASSWORD: Required for verifiable parental consent dispatch."
                    )

                if self.GOOGLE_OAUTH_ENABLED and not self.GOOGLE_CLIENT_ID:
                    errors.append(
                        "• GOOGLE_CLIENT_ID: Required in production when GOOGLE_OAUTH_ENABLED=true."
                    )

            if errors:
                err_msg = (
                    "\n======================================================================\n"
                    f"CRITICAL CONFIG ERROR: Invalid {self.ENVIRONMENT.upper()} Environment Variables\n"
                    "======================================================================\n"
                    + "\n".join(errors) +
                    "\n\nACTION REQUIRED: Provide valid values via environment variables (see .env.example).\n"
                    "For local development, set ENVIRONMENT=development explicitly.\n"
                    "======================================================================"
                )
                raise ValueError(err_msg)

            self.SECRET_KEY = env_secret
        else:
            # Local development: ephemeral per-process secret if unset (no public default constant)
            if env_secret and not _is_weak_or_known_secret(env_secret):
                self.SECRET_KEY = env_secret
            else:
                self.SECRET_KEY = _EPHEMERAL_DEV_SECRET

    @property
    def ALLOWED_ORIGINS(self) -> list:
        raw = os.getenv("ALLOWED_ORIGINS", "").strip()
        if self.ENVIRONMENT == "production":
            if not raw or raw == "*":
                raise ValueError("ALLOWED_ORIGINS cannot be empty or wildcard '*' in production when allow_credentials=True.")
            return [origin.strip() for origin in raw.split(",") if origin.strip() and origin.strip() != "*"]

        # Development / Staging / Testing: fail closed away from wildcard '*' to avoid credential reflection
        if not raw or raw == "*":
            return [origin.strip() for origin in self.DEFAULT_DEV_ORIGINS.split(",") if origin.strip()]
        return [origin.strip() for origin in raw.split(",") if origin.strip() and origin.strip() != "*"]

    @property
    def DATABASE_URL(self) -> str:
        raw_url = os.getenv("DATABASE_URL", "")
        if not raw_url or raw_url in ("sqlite:///./edufeedia.db", "sqlite:///edufeedia.db"):
            db_file = (BASE_DIR / "edufeedia.db").resolve().as_posix()
            return f"sqlite:///{db_file}"
        if raw_url.startswith("postgres://"):
            raw_url = raw_url.replace("postgres://", "postgresql+psycopg2://", 1)
        elif raw_url.startswith("postgresql://") and "+psycopg" not in raw_url:
            raw_url = raw_url.replace("postgresql://", "postgresql+psycopg2://", 1)
        return raw_url


settings = Settings()
