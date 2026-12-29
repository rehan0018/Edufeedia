import asyncio
import hmac
import os
import re
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app.config import settings
from app.core.circuit_breaker import get_all_circuit_breaker_states
from app.core.logging_config import configure_logging, logger, request_id_var
from app.core.metrics import metrics_registry
from app.core.redis_client import redis_client
from app.core.security import _decode_jwt, is_token_revoked, normalize_email
from app.core.telemetry import init_telemetry
from app.database import Base, engine
from app.routers import (
    admin,
    auth,
    challenges,
    content,
    curriculum,
    device_protection,
    discovery,
    flashcard,
    ingestion,
    kids,
    moderation,
    parent,
    privacy,
    quiz,
    recommendations,
    student,
    teacher,
    tutor,
    vision_solver,
)

configure_logging()

_SAFE_REQ_ID_RE = re.compile(r"^[A-Za-z0-9._\-]{1,64}$")
_LONG_TIMEOUT_PREFIXES = (
    "/api/v1/tutor/",
    "/api/v1/content/ingestion/",
    "/api/v1/curriculum/sync",
    "/api/v1/discovery/search",
    "/api/v1/students/discovery/search",
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Conditional table automigration on boot (development & test only)
    if settings.ENVIRONMENT in ("development", "test"):
        try:
            import app.models.models  # noqa: F401
            Base.metadata.create_all(bind=engine)
        except Exception as e:
            logger.error(f"[SCHEMA INITIALIZATION WARNING]: {e}", exc_info=True)
    init_telemetry(app, service_name="edufeedia-api")
    yield


app = FastAPI(
    title=settings.PROJECT_NAME,
    description="A safe, personalized learning platform for students under 18.",
    version="1.0.0",
    docs_url="/docs" if settings.DOCS_ENABLED else None,
    redoc_url="/redoc" if settings.DOCS_ENABLED else None,
    openapi_url="/openapi.json" if settings.DOCS_ENABLED else None,
    lifespan=lifespan,
)

# Configure CORS with strict explicit origins, methods, and headers
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=settings.CORS_ALLOW_METHODS,
    allow_headers=settings.CORS_ALLOW_HEADERS,
)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    req_id = request_id_var.get("-")
    logger.error(f"[UNHANDLED ERROR] path={request.url.path} req={req_id}: {exc}", exc_info=True)
    return JSONResponse(
        status_code=500,
        content={
            "detail": "An internal server error occurred.",
            "error": {
                "code": "INTERNAL_SERVER_ERROR",
                "message": "An internal server error occurred.",
                "request_id": req_id,
            },
        },
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    req_id = request_id_var.get("-")
    safe_errors = [
        {"loc": err.get("loc"), "msg": err.get("msg"), "type": err.get("type")}
        for err in exc.errors()
    ]
    return JSONResponse(
        status_code=422,
        content={
            "detail": safe_errors,
            "error": {
                "code": "VALIDATION_ERROR",
                "message": "Request validation failed.",
                "request_id": req_id,
            },
        },
    )


# Include core routers under v1 API prefix
app.include_router(auth.router, prefix="/api/v1")
app.include_router(student.router, prefix="/api/v1")
app.include_router(content.router, prefix="/api/v1")
app.include_router(quiz.router, prefix="/api/v1")
app.include_router(parent.router, prefix="/api/v1")
app.include_router(kids.router, prefix="/api/v1")
app.include_router(teacher.router, prefix="/api/v1")
app.include_router(flashcard.router, prefix="/api/v1")
app.include_router(recommendations.router, prefix="/api/v1")
app.include_router(tutor.router, prefix="/api/v1")
app.include_router(vision_solver.router, prefix="/api/v1")
app.include_router(moderation.router, prefix="/api/v1")
app.include_router(device_protection.router, prefix="/api/v1")
app.include_router(curriculum.router, prefix="/api/v1")
app.include_router(admin.router, prefix="/api/v1")
app.include_router(ingestion.router, prefix="/api/v1")
app.include_router(privacy.router, prefix="/api/v1")
app.include_router(challenges.router, prefix="/api/v1")
app.include_router(discovery.router, prefix="/api/v1")
app.include_router(discovery.student_router, prefix="/api/v1")

# Request tracking telemetry start time
METRICS_START_TIME = time.time()


def _resolve_route_template(request: Request) -> str:
    route = request.scope.get("route")
    path_tpl = getattr(route, "path", None)
    if path_tpl:
        return str(path_tpl)
    return "unmatched"


def _is_metrics_authorized(request: Request) -> bool:
    metrics_token = os.getenv("METRICS_TOKEN")
    req_token = request.headers.get("X-Metrics-Token") or ""
    if metrics_token and req_token and hmac.compare_digest(req_token, metrics_token):
        return True
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header.split(" ", 1)[1]
        try:
            if not is_token_revoked(token):
                payload = _decode_jwt(token)
                if payload.get("scope", "access") == "access":
                    email = normalize_email(payload.get("sub", ""))
                    from app.database import SessionLocal
                    from app.models.models import User
                    with SessionLocal() as db_session:
                        user = db_session.query(User).filter(User.email == email).first()
                        if (
                            user
                            and user.account_status == "ACTIVE"
                            and int(payload.get("token_version", 0)) >= (user.token_version or 1)
                            and user.role in ("admin", "super_admin", "school_admin")
                        ):
                            return True
        except Exception:
            return False
    return False


@app.middleware("http")
async def correlation_timeout_and_security_headers_middleware(request: Request, call_next):
    raw_req_id = (request.headers.get("X-Request-ID") or "").strip()
    request_id = raw_req_id if _SAFE_REQ_ID_RE.match(raw_req_id) else str(uuid.uuid4())
    ctx_token = request_id_var.set(request_id)
    start_time = time.time()
    path = request.url.path
    deadline = (
        settings.AI_REQUEST_TIMEOUT_SECONDS
        if path.startswith(_LONG_TIMEOUT_PREFIXES)
        else settings.REQUEST_TIMEOUT_SECONDS
    )
    status_code = 500
    try:
        try:
            response: Response = await asyncio.wait_for(call_next(request), timeout=deadline)
            status_code = response.status_code
        except asyncio.TimeoutError:
            status_code = 504
            logger.error("[REQUEST TIMEOUT] method=%s path=%s deadline=%.1fs req=%s", request.method, path, deadline, request_id)
            response = JSONResponse(
                status_code=504,
                content={
                    "detail": "The request exceeded its time budget. Please try again.",
                    "error": {
                        "code": "REQUEST_TIMEOUT",
                        "message": "The request exceeded its time budget.",
                        "request_id": request_id,
                    },
                },
            )
    except Exception:
        status_code = 500
        duration_ms = round((time.time() - start_time) * 1000, 2)
        metrics_registry.record_request(request.method, _resolve_route_template(request), status_code, duration_ms)
        raise
    finally:
        request_id_var.reset(ctx_token)

    duration_ms = round((time.time() - start_time) * 1000, 2)
    metrics_registry.record_request(request.method, _resolve_route_template(request), status_code, duration_ms)
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Response-Time-MS"] = str(duration_ms)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    if settings.ENVIRONMENT == "production":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


@app.get("/", tags=["system"])
def root():
    return {
        "service": settings.PROJECT_NAME,
        "version": "1.0.0",
        "status": "online",
        "message": "Welcome to the Edufeedia API.",
        "documentation": "/docs" if settings.DOCS_ENABLED else None,
        "health": "/health",
        "ready": "/ready",
        "api_v1": "/api/v1",
    }


@app.get("/live", tags=["system"])
def process_liveness():
    """Basic process liveness check for orchestrators."""
    return {"status": "alive", "live": True}


@app.get("/health", tags=["system"])
@app.get("/api/health", tags=["system"])
@app.get("/api/v1/health", tags=["system"])
def health_check():
    """Health probe verifying database and Redis connectivity without leaking internals."""
    db_status = "unknown"
    redis_status = "unknown"
    errors = []

    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        db_status = "connected"
    except Exception as e:
        db_status = "disconnected"
        logger.error(f"[HEALTH CHECK] Database connection failed: {e}", exc_info=True)
        errors.append("Database service unavailable")

    try:
        redis_client.setex("health_probe", 10, "1")
        redis_status = "connected" if redis_client.get("health_probe") == "1" else "degraded"
    except Exception as e:
        redis_status = "disconnected"
        logger.error(f"[HEALTH CHECK] Redis connection failed: {e}", exc_info=True)
        errors.append("Redis cache unavailable")

    is_healthy = (db_status == "connected") and (redis_status in ("connected", "degraded"))
    return JSONResponse(
        status_code=200 if is_healthy else 503,
        content={
            "status": "healthy" if is_healthy else "unhealthy",
            "live": True,
            "database": db_status,
            "redis": redis_status,
            "service": settings.PROJECT_NAME,
            "environment": settings.ENVIRONMENT,
            "errors": errors if errors else None,
        },
    )


@app.get("/ready", tags=["system"])
@app.get("/api/ready", tags=["system"])
@app.get("/api/v1/ready", tags=["system"])
def readiness_check():
    """Readiness probe verifying database, pgvector (in prod), and Redis connectivity."""
    db_status = "unknown"
    redis_status = "unknown"
    pgvector_status = "skipped"
    errors = []

    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            db_status = "connected"
            if settings.ENVIRONMENT == "production" and "postgresql" in settings.DATABASE_URL:
                res = conn.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")).first()
                pgvector_status = "enabled" if res else "missing"
                if not res:
                    errors.append("pgvector extension missing")
    except Exception as e:
        db_status = "disconnected"
        logger.error(f"[READINESS CHECK] Database connection failed: {e}", exc_info=True)
        errors.append("Database service unavailable")

    try:
        redis_client.setex("readiness_heartbeat", 10, "1")
        redis_status = "connected" if redis_client.get("readiness_heartbeat") == "1" else "disconnected"
        if redis_status != "connected":
            errors.append("Redis heartbeat failed")
    except Exception as e:
        redis_status = "disconnected"
        logger.error(f"[READINESS CHECK] Redis connection failed: {e}", exc_info=True)
        errors.append("Redis cache unavailable")

    migration_status = "skipped"
    if db_status == "connected" and settings.ENVIRONMENT == "production":
        try:
            from pathlib import Path
            from alembic.config import Config
            from alembic.script import ScriptDirectory
            repo_root = Path(__file__).resolve().parent.parent.parent
            alembic_cfg = Config(str(repo_root / "alembic.ini"))
            script_dir = ScriptDirectory.from_config(alembic_cfg)
            expected_head = script_dir.get_current_head()
            with engine.connect() as conn:
                current_rev = conn.execute(text("SELECT version_num FROM alembic_version LIMIT 1")).scalar()
            if expected_head and current_rev == expected_head:
                migration_status = "head"
            else:
                migration_status = "outdated"
                errors.append("Database migration head mismatch")
        except Exception as e:
            migration_status = "unknown"
            logger.error(f"[READINESS CHECK] Alembic version probe failed: {e}", exc_info=True)
            errors.append("Database migration check failed")

    is_ready = (
        db_status == "connected"
        and redis_status == "connected"
        and pgvector_status != "missing"
        and migration_status not in ("outdated", "unknown")
    )
    return JSONResponse(
        status_code=200 if is_ready else 503,
        content={
            "status": "ready" if is_ready else "unhealthy",
            "ready": is_ready,
            "database": db_status,
            "redis": redis_status,
            "pgvector": pgvector_status,
            "migrations": migration_status,
            "service": settings.PROJECT_NAME,
            "errors": errors if errors else None,
        },
    )


@app.get("/metrics", tags=["system"])
def get_system_metrics(request: Request):
    """Operational telemetry endpoint with p50/p95/p99 latency percentiles. Requires X-Metrics-Token or admin Bearer token."""
    authenticated = _is_metrics_authorized(request)

    if not authenticated and settings.ENVIRONMENT in ("production", "staging"):
        return JSONResponse(
            status_code=401,
            content={"error": {"code": "UNAUTHORIZED", "message": "Authentication required to access system metrics."}},
        )

    uptime_seconds = int(time.time() - METRICS_START_TIME)

    db_ok = False
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False

    redis_ok = False
    try:
        redis_client.setex("metrics_probe", 5, "ok")
        redis_ok = (redis_client.get("metrics_probe") == "ok")
    except Exception:
        redis_ok = False

    # Compute subsystem flags dynamically from live configuration & modules
    try:
        from app.safety.engine import SafetyEngine
        safety_loaded = callable(getattr(SafetyEngine, "audit_content", None))
    except Exception:
        safety_loaded = False
    try:
        from app.core.tenant_scope import TenantScope
        tenant_loaded = callable(getattr(TenantScope, "apply", None))
    except Exception:
        tenant_loaded = False

    snap = metrics_registry.snapshot()
    return {
        "service": settings.PROJECT_NAME,
        "environment": settings.ENVIRONMENT,
        "uptime_seconds": uptime_seconds,
        "telemetry": snap["telemetry"],
        "latency_ms": snap["latency_ms"],
        "cache": snap["cache"],
        "top_routes_by_p95": snap["top_routes_by_p95"],
        "circuit_breakers": get_all_circuit_breaker_states(),
        "subsystem_health": {
            "database_connected": db_ok,
            "redis_connected": redis_ok,
            "safety_engine_loaded": safety_loaded,
            "tenant_scope_loaded": tenant_loaded,
            "google_oauth_enabled": settings.GOOGLE_OAUTH_ENABLED,
            "visual_solver_enabled": settings.VISUAL_SOLVER_ENABLED,
        },
    }


@app.get("/metrics/prometheus", tags=["system"])
def get_prometheus_metrics(request: Request):
    """Prometheus text exposition endpoint for scraping p95/p99 histograms and SLO alerting."""
    if not _is_metrics_authorized(request) and settings.ENVIRONMENT in ("production", "staging"):
        return JSONResponse(
            status_code=401,
            content={"error": {"code": "UNAUTHORIZED", "message": "Authentication required to access system metrics."}},
        )
    text_body = metrics_registry.render_prometheus(circuit_breakers=get_all_circuit_breaker_states())
    return PlainTextResponse(content=text_body, media_type="text/plain; version=0.0.4; charset=utf-8")


# Mount static frontend directories only if explicitly present
static_path = os.path.join(os.path.dirname(__file__), "static")
if os.path.exists(static_path) and os.listdir(static_path):
    app.mount("/static", StaticFiles(directory=static_path), name="static")
