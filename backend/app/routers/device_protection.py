"""
Device-Wide Protection API for EduFeedia.
Supports EduFeedia Safe Browser, Chrome/Chromium Browser Extension,
and Android Companion App (VpnService & AccessibilityService).
Every device route requires a scoped pairing token issued by a parent or school admin.
"""

from typing import Any, Dict, Optional
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import settings
from app.core.security import RoleChecker, create_device_token, get_device_context
from app.database import get_db
from app.models.models import ChildProfile, SafetyIncident, User, parent_student_links

router = APIRouter(prefix="/device-protection", tags=["Device-Wide Protection"])

# Explicit curated educational hosts (exact or subdomain match only; no blanket *.edu)
TRUSTED_EDU_DOMAINS = [
    "edufeedia.org",
    "edufeedia.com",
    "wikipedia.org",
    "khanacademy.org",
    "ncert.nic.in",
    "cbse.gov.in",
    "nationalgeographic.com",
    "britannica.com",
    "sciencedirect.com",
    "nasa.gov",
    "isro.gov.in",
    "duolingo.com",
    "scratch.mit.edu",
    "ocw.mit.edu",
    "code.org",
    "geeksforgeeks.org",
    "coursera.org",
    "edx.org",
    "phet.colorado.edu",
    "openstax.org",
    "online.stanford.edu",
]

# Prohibited categories matched against exact host / domain labels (never raw substring)
PROHIBITED_DOMAINS: Dict[str, tuple] = {
    "ADULT_CONTENT": (
        "pornhub.com", "xvideos.com", "onlyfans.com", "chaturbate.com",
        "adultfriendfinder.com", "redtube.com", "brazzers.com", "xnxx.com",
    ),
    "GAMBLING": (
        "bet365.com", "stake.com", "1xbet.com", "pokerstars.com",
        "mpl.live", "dream11.com", "casinomeister.com",
    ),
    "MALWARE_AND_PHISHING": (
        "thepiratebay.org", "1337x.to", "rarbg.to", "yts.mx",
    ),
    "UNMODERATED_SOCIAL": (
        "omegle.com", "chatroulette.com", "4chan.org", "kiwifarms.net",
        "tinder.com", "bumble.com",
    ),
}


def _host_matches(hostname: str, domain: str) -> bool:
    host = hostname.lower().rstrip(".")
    dom = domain.lower().rstrip(".")
    return host == dom or host.endswith("." + dom)


def _extract_domain_only(raw_url: str) -> str:
    parsed = urlparse(raw_url)
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host and raw_url and "/" not in raw_url and "." in raw_url:
        host = raw_url.lower().strip().rstrip(".")
    return host[:253]


def _set_query_param(url: str, key: str, value: str) -> str:
    parsed = urlparse(url)
    params = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if k.lower() != key.lower()]
    params.append((key, value))
    return urlunparse(parsed._replace(query=urlencode(params)))


def _stage_parent_notification(db: Session, incident: SafetyIncident, issuer: User) -> bool:
    """Stages a real email outbox / alert notification for high/critical incidents."""
    try:
        from app.core.notifications import NotificationService
        return NotificationService.notify_safety_incident(db=db, incident=incident, parent_user=issuer)
    except Exception:
        return False


class DevicePairRequest(BaseModel):
    child_id: Optional[str] = None
    student_user_id: Optional[str] = None


class VerifyUrlRequest(BaseModel):
    url: str = Field(..., min_length=1, max_length=1024)
    client_type: str = Field(default="browser_extension", pattern="^(browser_extension|safe_browser|android_companion)$")


class DeviceIncidentReport(BaseModel):
    domain: Optional[str] = Field(default=None, max_length=253)
    url: Optional[str] = Field(default=None, max_length=1024)
    category: str = Field(..., min_length=2, max_length=64)
    action_taken: str = Field(default="BLOCKED", max_length=32)
    reason: str = Field(..., min_length=2, max_length=300)


@router.post("/pair", response_model=Dict[str, Any])
def pair_device(
    req: DevicePairRequest,
    current_user: User = Depends(RoleChecker(["parent", "school_admin"])),
    db: Session = Depends(get_db),
):
    """
    Generates a scoped device-protection pairing token bound to one child profile or linked student.
    """
    if not req.child_id and not req.student_user_id:
        raise HTTPException(status_code=400, detail="Either child_id or student_user_id is required.")

    target_child_id = None
    target_student_id = None

    if req.child_id:
        if current_user.role != "parent":
            raise HTTPException(status_code=403, detail="Only the owning parent can pair a child profile device.")
        child = db.query(ChildProfile).filter(
            ChildProfile.id == req.child_id,
            ChildProfile.parent_user_id == current_user.id,
        ).first()
        if not child:
            raise HTTPException(status_code=404, detail="Child profile not found.")
        target_child_id = child.id

    if req.student_user_id:
        student = db.query(User).filter(User.id == req.student_user_id, User.role == "student").first()
        if not student:
            raise HTTPException(status_code=404, detail="Student account not found.")
        if current_user.role == "parent":
            link = db.query(parent_student_links).filter(
                parent_student_links.c.parent_user_id == current_user.id,
                parent_student_links.c.student_user_id == student.id,
                parent_student_links.c.is_verified == True,
            ).first()
            if not link:
                raise HTTPException(status_code=403, detail="Not authorized for this student.")
        elif current_user.role == "school_admin":
            if not current_user.school_id or student.school_id != current_user.school_id:
                raise HTTPException(status_code=403, detail="Cross-school device pairing forbidden.")
        target_student_id = student.id

    device_token = create_device_token(
        issuer_user=current_user,
        child_id=target_child_id,
        student_user_id=target_student_id,
    )
    return {
        "device_token": device_token,
        "token_type": "bearer",
        "child_id": target_child_id,
        "student_user_id": target_student_id,
        "blocked_page_url": f"{settings.PUBLIC_BASE_URL}/?blocked=true",
    }


@router.post("/verify-url", response_model=Dict[str, Any])
def verify_url_for_device(
    req: VerifyUrlRequest,
    device_ctx: Dict[str, Any] = Depends(get_device_context),
    db: Session = Depends(get_db),
):
    """
    Authenticated real-time URL/domain verification for Browser Extension, Safe Browser, and Android Companion.
    Uses exact domain matching, deduplicates SafeSearch query params, and logs domain only (no full browsing URLs).
    """
    parsed = urlparse(req.url)
    hostname = _extract_domain_only(req.url)
    if not hostname:
        return {
            "allowed": False,
            "category": "INVALID_URL",
            "action": "BLOCK",
            "reason": "Unable to parse target hostname.",
            "safe_search_redirect": None,
        }

    # 1. Search Engine SafeSearch Enforcement (deduplicated query parameter rewrite)
    safe_search_redirect = None
    is_search_engine = False
    if (hostname == "google.com" or hostname.endswith(".google.com") or hostname == "google.co.in" or hostname.endswith(".google.co.in")) and "/search" in parsed.path:
        is_search_engine = True
        rewritten = _set_query_param(req.url, "safe", "active")
        if rewritten != req.url:
            safe_search_redirect = rewritten
    elif _host_matches(hostname, "bing.com") and "/search" in parsed.path:
        is_search_engine = True
        rewritten = _set_query_param(req.url, "adlt", "strict")
        if rewritten != req.url:
            safe_search_redirect = rewritten
    elif _host_matches(hostname, "duckduckgo.com") and parsed.query:
        is_search_engine = True
        rewritten = _set_query_param(req.url, "kp", "1")
        if rewritten != req.url:
            safe_search_redirect = rewritten
    elif _host_matches(hostname, "youtube.com") or _host_matches(hostname, "m.youtube.com"):
        is_search_engine = True

    # 2. Exact / subdomain whitelist check
    for edu in TRUSTED_EDU_DOMAINS:
        if _host_matches(hostname, edu):
            return {
                "allowed": True,
                "category": "VERIFIED_EDUCATIONAL",
                "action": "SAFESEARCH_REDIRECT" if safe_search_redirect else "ALLOW",
                "reason": "Domain is in official EduFeedia verified educational whitelist.",
                "safe_search_redirect": safe_search_redirect,
            }

    # 3. Exact / subdomain blacklist check (avoids false positives like mistake.com or bumblebee-conservation.org)
    flagged_cat = None
    for category, domains in PROHIBITED_DOMAINS.items():
        if any(_host_matches(hostname, d) for d in domains):
            flagged_cat = category
            break

    if flagged_cat:
        incident = SafetyIncident(
            student_user_id=device_ctx.get("student_user_id"),
            child_profile_id=device_ctx.get("child_id"),
            source=req.client_type,
            category=flagged_cat,
            severity="critical" if flagged_cat == "ADULT_CONTENT" else "high",
            blocked=True,
            flagged_snippet=hostname,  # Zero full-URL logging: store domain only
            reason=f"Blocked attempt to access prohibited domain category: {flagged_cat}",
            action_taken="BLOCKED",
            parent_notified=False,
        )
        db.add(incident)
        db.commit()
        db.refresh(incident)

        notified = _stage_parent_notification(db, incident, device_ctx["issuer"])
        if notified:
            incident.parent_notified = True
            db.commit()

        return {
            "allowed": False,
            "category": flagged_cat,
            "action": "BLOCK",
            "blocked_domain": hostname,
            "reason": f"Access restricted by EduFeedia Device Guard: Prohibited {flagged_cat.replace('_', ' ')}.",
            "redirect_block_page": f"{settings.PUBLIC_BASE_URL}/?blocked=true",
        }

    if is_search_engine and safe_search_redirect:
        return {
            "allowed": True,
            "category": "SEARCH_ENGINE",
            "action": "SAFESEARCH_REDIRECT",
            "safe_search_redirect": safe_search_redirect,
            "reason": "Enforcing strict SafeSearch policy on search query.",
        }

    return {
        "allowed": True,
        "category": "GENERAL_WEB",
        "action": "ALLOW",
        "reason": "No high-risk violations detected.",
        "safe_search_redirect": None,
    }


@router.get("/policy/{target_id}", response_model=Dict[str, Any])
def get_device_policy(
    target_id: str,
    device_ctx: Dict[str, Any] = Depends(get_device_context),
    db: Session = Depends(get_db),
):
    """
    Returns active device-level protection policies strictly for the paired child/student.
    """
    authorized_ids = {device_ctx.get("child_id"), device_ctx.get("student_user_id")} - {None}
    if target_id not in authorized_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Device token is not authorized to read policies for this profile.",
        )

    child = db.query(ChildProfile).filter(ChildProfile.id == target_id).first()

    curfew_enabled = True
    curfew_start = "21:00"
    curfew_end = "06:30"
    allowed_categories = ["STEM", "Creativity", "World", "Life Skills"]

    if child:
        curfew_enabled = bool(child.curfew_enabled)
        curfew_start = child.curfew_start_time or "20:00"
        curfew_end = child.curfew_end_time or "07:00"
        allowed_categories = child.allowed_categories or allowed_categories

    return {
        "target_id": target_id,
        "enforce_safe_search": True,
        "trusted_domains": TRUSTED_EDU_DOMAINS,
        "blocked_domains": {k: list(v) for k, v in PROHIBITED_DOMAINS.items()},
        "blocked_categories": list(PROHIBITED_DOMAINS.keys()),
        "blocked_page_url": f"{settings.PUBLIC_BASE_URL}/?blocked=true",
        "curfew_schedule": {
            "enabled": curfew_enabled,
            "start_time": curfew_start,
            "end_time": curfew_end,
        },
        "allowed_learning_categories": allowed_categories,
        "tamper_protection_pin_required": True,
    }


@router.post("/report-event", response_model=Dict[str, Any])
def report_device_safety_event(
    ev: DeviceIncidentReport,
    device_ctx: Dict[str, Any] = Depends(get_device_context),
    db: Session = Depends(get_db),
):
    """
    Authenticated ingestion of blocked browser extension/VPN events into SafetyIncident log.
    Stores domain only (never full URL) and only sets parent_notified after notification delivery/staging succeeds.
    """
    domain_only = ev.domain.lower().strip()[:253] if ev.domain else _extract_domain_only(ev.url or "")
    if not domain_only:
        raise HTTPException(status_code=400, detail="Valid domain or URL is required.")

    incident = SafetyIncident(
        student_user_id=device_ctx.get("student_user_id"),
        child_profile_id=device_ctx.get("child_id"),
        source="browser_extension",
        category=ev.category[:64],
        severity="high",
        blocked=True,
        flagged_snippet=domain_only,
        reason=ev.reason[:300],
        action_taken=ev.action_taken[:32],
        parent_notified=False,
    )
    db.add(incident)
    db.commit()
    db.refresh(incident)

    notified = _stage_parent_notification(db, incident, device_ctx["issuer"])
    if notified:
        incident.parent_notified = True
        db.commit()

    return {
        "status": "success",
        "message": "Device safety event logged.",
        "incident_id": incident.id,
        "parent_notified": incident.parent_notified,
    }
