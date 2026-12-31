"""
Persistent Security & Access Audit Logging Service.
Logs all sensitive access, parent-child record views, authorization checks, and security rejections.
Enforces cryptographic hash chaining to guarantee tamper-evident audit trails.

SCALE-4 / HP21 hardening:
- Writes each audit event inside its own short isolated DB session (never commits or
  rolls back the caller's request session).
- Allocates sequence_number via a single-row audit_chain_head table locked with
  SELECT ... FOR UPDATE on PostgreSQL (keeps SHA-256 hash format unchanged).
"""

import datetime
import hashlib
import logging
import threading
import time
from typing import Any, Callable, Dict, Optional

from fastapi import Request
from sqlalchemy.orm import Session, sessionmaker

from app.models.models import AuditChainHead, AuditEvent, User

logger = logging.getLogger("edufeedia.audit")

GENESIS_HASH = "0" * 64


class AuditLogger:
    """
    Centralized service to record persistent, tamper-evident audit events into the database.
    Each event mathematically commits to the SHA-256 hash of the preceding event.
    """

    @staticmethod
    def _extract_safe_ip(request: Optional[Request]) -> Optional[str]:
        if not request:
            return None
        if request.client and request.client.host:
            return request.client.host
        return None

    @staticmethod
    def _hash_ip(ip_address: Optional[str]) -> Optional[str]:
        if not ip_address:
            return None
        return hashlib.sha256(ip_address.encode("utf-8")).hexdigest()[:16]

    @staticmethod
    def _format_timestamp_utc(dt: Optional[datetime.datetime]) -> str:
        if not dt:
            return ""
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    @classmethod
    def compute_event_hash(
        cls,
        previous_hash: str,
        sequence_number: int,
        actor_id: Optional[str],
        action: str,
        resource_type: str,
        resource_id: Optional[str],
        status: str,
        timestamp_iso: str,
    ) -> str:
        """Computes deterministic SHA-256 digest over sequence number, event payload, and parent hash."""
        payload = (
            f"{previous_hash}|{sequence_number}|{actor_id or ''}|{action}|"
            f"{resource_type}|{resource_id or ''}|{status}|{timestamp_iso}"
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    # Fallback in-process lock solely for SQLite where FOR UPDATE is ignored
    _write_lock = threading.Lock()

    @classmethod
    def _get_or_create_head(cls, audit_db: Session, is_postgres: bool) -> AuditChainHead:
        q = audit_db.query(AuditChainHead).filter(AuditChainHead.id == 1)
        if is_postgres:
            q = q.with_for_update()
        head = q.first()
        if head is not None:
            return head

        last_event = (
            audit_db.query(AuditEvent)
            .order_by(AuditEvent.sequence_number.desc(), AuditEvent.id.desc())
            .first()
        )
        head = AuditChainHead(
            id=1,
            last_sequence_number=(last_event.sequence_number if (last_event and last_event.sequence_number) else 0),
            last_event_hash=(last_event.event_hash if (last_event and last_event.event_hash) else GENESIS_HASH),
            updated_at=datetime.datetime.now(datetime.timezone.utc),
        )
        audit_db.add(head)
        audit_db.flush()
        return head

    @classmethod
    def log(
        cls,
        db: Session,
        action: str,
        resource_type: str,
        actor: Optional[User] = None,
        resource_id: Optional[str] = None,
        school_id: Optional[str] = None,
        status: str = "SUCCESS",
        reason: Optional[str] = None,
        request: Optional[Request] = None,
        session_factory: Optional[Callable[[], Session]] = None,
    ) -> AuditEvent:
        """
        Persists an AuditEvent in an isolated short session bound to the caller's engine.
        Never commits or rolls back the caller's business session `db`.
        """
        # Read actor fields cleanly before opening the isolated audit session
        actor_id = None
        actor_role = None
        resolved_school_id = school_id
        if actor is not None:
            try:
                actor_id = getattr(actor, "id", None)
                actor_role = getattr(actor, "role", None)
                if not resolved_school_id:
                    resolved_school_id = getattr(actor, "school_id", None)
            except Exception:
                actor_dict = getattr(actor, "__dict__", {})
                actor_id = actor_dict.get("id")
                actor_role = actor_dict.get("role")
                if not resolved_school_id:
                    resolved_school_id = actor_dict.get("school_id")

        raw_ip = cls._extract_safe_ip(request)
        ip_hash = cls._hash_ip(raw_ip)

        # Build an isolated session tied to the exact same engine/bind (works in tests and prod)
        bind = db.get_bind()
        is_postgres = bind.dialect.name == "postgresql"
        if session_factory is None:
            session_factory = sessionmaker(autocommit=False, autoflush=False, bind=bind)

        max_retries = 5
        for attempt in range(max_retries):
            audit_db = session_factory()
            try:
                # SQLite ignores SELECT ... FOR UPDATE, so serialize writes inside process on SQLite
                ctx_lock = cls._write_lock if not is_postgres else _NoOpLock()
                with ctx_lock:
                    head = cls._get_or_create_head(audit_db, is_postgres=is_postgres)
                    now = datetime.datetime.now(datetime.timezone.utc)
                    now_ts = cls._format_timestamp_utc(now)

                    seq_num = int(head.last_sequence_number or 0) + 1
                    prev_hash = head.last_event_hash or GENESIS_HASH

                    event_hash = cls.compute_event_hash(
                        previous_hash=prev_hash,
                        sequence_number=seq_num,
                        actor_id=actor_id,
                        action=action,
                        resource_type=resource_type,
                        resource_id=resource_id,
                        status=status,
                        timestamp_iso=now_ts,
                    )

                    event = AuditEvent(
                        sequence_number=seq_num,
                        previous_event_hash=prev_hash,
                        event_hash=event_hash,
                        actor_id=actor_id,
                        actor_role=actor_role,
                        school_id=resolved_school_id,
                        action=action,
                        resource_type=resource_type,
                        resource_id=resource_id,
                        status=status,
                        reason=reason,
                        ip_hash=ip_hash,
                        timestamp=now,
                    )
                    head.last_sequence_number = seq_num
                    head.last_event_hash = event_hash
                    head.updated_at = now

                    audit_db.add(event)
                    audit_db.commit()
                    audit_db.refresh(event)
                    audit_db.expunge(event)

                    logger.info(
                        "[AUDIT] Seq: %s | Action: %s | Status: %s | Actor: %s (%s) | "
                        "Resource: %s/%s | Hash: %s...",
                        seq_num, action, status, actor_id, actor_role,
                        resource_type, resource_id, event_hash[:12],
                    )
                    return event
            except Exception as e:
                audit_db.rollback()
                if attempt == max_retries - 1:
                    logger.error(
                        "[AUDIT LOGGING FAILURE] Could not persist audit event after %s attempts: %s",
                        max_retries, e,
                    )
                    raise
            finally:
                audit_db.close()
            time.sleep(0.01 * (attempt + 1))

    @classmethod
    def verify_chain_integrity(cls, db: Session) -> Dict[str, Any]:
        """Validates the entire chronological audit trail."""
        events = db.query(AuditEvent).order_by(AuditEvent.sequence_number.asc(), AuditEvent.id.asc()).all()
        if not events:
            return {"is_valid": True, "total_events_checked": 0, "violations": []}

        expected_prev_hash = GENESIS_HASH
        violations = []

        for idx, ev in enumerate(events):
            if ev.previous_event_hash != expected_prev_hash:
                violations.append({
                    "event_id": ev.id,
                    "sequence_number": ev.sequence_number,
                    "index": idx,
                    "error": "PREVIOUS_HASH_MISMATCH",
                    "stored_prev": ev.previous_event_hash,
                    "expected_prev": expected_prev_hash,
                })

            ts_iso = cls._format_timestamp_utc(ev.timestamp)
            recomputed_hash = cls.compute_event_hash(
                previous_hash=ev.previous_event_hash or GENESIS_HASH,
                sequence_number=ev.sequence_number or (idx + 1),
                actor_id=ev.actor_id,
                action=ev.action,
                resource_type=ev.resource_type,
                resource_id=ev.resource_id,
                status=ev.status,
                timestamp_iso=ts_iso,
            )
            if ev.event_hash != recomputed_hash:
                violations.append({
                    "event_id": ev.id,
                    "sequence_number": ev.sequence_number,
                    "index": idx,
                    "error": "EVENT_HASH_CORRUPTED",
                    "stored_hash": ev.event_hash,
                    "recomputed_hash": recomputed_hash,
                })

            expected_prev_hash = ev.event_hash

        return {
            "is_valid": len(violations) == 0,
            "total_events_checked": len(events),
            "violations": violations,
        }


class _NoOpLock:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False
