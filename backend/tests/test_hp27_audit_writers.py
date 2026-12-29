"""Regression test for HP27: moderation, consent, and export routes write AuditLogger.log."""

import pathlib


def test_critical_routers_wire_audit_logger_log_after_commit():
    moderation_src = pathlib.Path("backend/app/routers/moderation.py").read_text(encoding="utf-8")
    assert "AuditLogger.log(" in moderation_src
    assert "AuditLogger.log_event" not in moderation_src

    teacher_src = pathlib.Path("backend/app/routers/teacher.py").read_text(encoding="utf-8")
    assert 'action="CONTENT_REPORT_MODERATED"' in teacher_src
    assert teacher_src.index("db.commit()") < teacher_src.index('action="CONTENT_REPORT_MODERATED"')

    privacy_src = pathlib.Path("backend/app/routers/privacy.py").read_text(encoding="utf-8")
    assert 'action="PARENTAL_CONSENT_GRANTED"' in privacy_src
    assert 'action="PARENTAL_CONSENT_REVOKED"' in privacy_src
    assert 'action="USER_DATA_EXPORTED"' in privacy_src

    admin_src = pathlib.Path("backend/app/routers/admin.py").read_text(encoding="utf-8")
    assert 'action="ADMIN_EXCEL_EXPORTED"' in admin_src
    assert 'action="ADMIN_STUDENTS_EXPORTED"' in admin_src
    assert 'action="ADMIN_LEARNING_EXPORTED"' in admin_src
