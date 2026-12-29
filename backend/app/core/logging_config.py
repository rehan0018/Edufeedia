import contextvars
import datetime
import json
import logging
import os
import re

request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")

# Redact credentials, bearer tokens, OTPs, PINs, and API keys from structured log output
_SENSITIVE_PATTERNS = [
    (re.compile(r"(?i)(authorization\s*[:=]\s*bearer\s+)[A-Za-z0-9._\-]+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+"), r"\1[REDACTED]"),
    (
        re.compile(
            r"(?i)(['\"]?(?:password|new_password|secret|secret_key|token|access_token|"
            r"refresh_token|api_key|otp|otp_code|pin|parent_pin|smtp_password)['\"]?\s*[:=]\s*['\"]?)([^'\",\s&}]+)"
        ),
        r"\1[REDACTED]",
    ),
]


def redact_sensitive_text(text: str) -> str:
    if not text:
        return text
    cleaned = text
    for pattern, repl in _SENSITIVE_PATTERNS:
        cleaned = pattern.sub(repl, cleaned)
    return cleaned


class RequestIDFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get("-")
        return True


class SensitiveDataRedactionFilter(logging.Filter):
    """Scrubs secrets and credentials from log messages and args before formatting."""
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
            redacted = redact_sensitive_text(rendered)
            if redacted != rendered:
                record.msg = redacted
                record.args = ()
        except Exception:
            pass
        return True


class JSONFormatter(logging.Formatter):
    """Structured JSON formatter for production log aggregation."""
    def format(self, record: logging.LogRecord) -> str:
        log_obj = {
            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "request_id": getattr(record, "request_id", request_id_var.get("-")),
            "message": redact_sensitive_text(record.getMessage()),
        }
        if record.exc_info:
            log_obj["exception"] = redact_sensitive_text(self.formatException(record.exc_info))
        return json.dumps(log_obj)


def _build_handler() -> logging.Handler:
    handler = logging.StreamHandler()
    handler.addFilter(RequestIDFilter())
    handler.addFilter(SensitiveDataRedactionFilter())
    if os.getenv("LOG_FORMAT", "").lower() == "json" or os.getenv("ENVIRONMENT") == "production":
        handler.setFormatter(JSONFormatter())
    else:
        handler.setFormatter(
            logging.Formatter("[%(asctime)s] [%(levelname)s] [%(name)s] [req=%(request_id)s] %(message)s")
        )
    return handler


def configure_logging() -> None:
    """Attaches request-id correlation, redaction, and JSON formatting across app loggers."""
    log_level = os.getenv("LOG_LEVEL", "INFO").upper()
    level = getattr(logging, log_level, logging.INFO)

    root = logging.getLogger()
    if not any(getattr(h, "_edufeedia_managed", False) for h in root.handlers):
        handler = _build_handler()
        handler._edufeedia_managed = True  # type: ignore[attr-defined]
        root.addHandler(handler)
    root.setLevel(level)

    app_logger = logging.getLogger("edufeedia")
    app_logger.setLevel(level)
    app_logger.propagate = True


logger = logging.getLogger("edufeedia")
configure_logging()
