"""security_hardening_and_indexes

Revision ID: 003_security_hardening_and_indexes
Revises: 002_complete_production_schema
Create Date: 2026-12-21 19:15:00.000000

Adds:
- content_items.submitted_by column (separation of duties)
- Safe defaults on content_items (is_approved=false, moderation_status='PENDING_REVIEW', human_reviewed=false)
- Missing foreign-key indexes across core tables
- Case-insensitive unique index on lower(email) in users
- Non-null child_profiles.created_at enforcement on PostgreSQL
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "003_security_hardening_and_indexes"
down_revision: Union[str, None] = "002_complete_production_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, col: str) -> bool:
    insp = sa.inspect(op.get_bind())
    return col in [c["name"] for c in insp.get_columns(table)]


def _has_index(table: str, idx_name: str) -> bool:
    insp = sa.inspect(op.get_bind())
    return idx_name in [i["name"] for i in insp.get_indexes(table)]


def _create_index_if_missing(idx_name: str, table: str, cols: list, unique: bool = False):
    if not _has_index(table, idx_name):
        op.create_index(idx_name, table, cols, unique=unique)


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    # 1. Reconcile schema drift from 001_initial_schema so blank DB upgrades match all 45 models (C17)
    missing_columns = [
        ("badges", sa.Column("category", sa.String(), nullable=True)),
        ("class_assignments", sa.Column("quiz_id", sa.String(), nullable=True)),
        ("content_items", sa.Column("submitted_by", sa.String(), nullable=True)),
        ("curriculum_chunks", sa.Column("board", sa.String(), nullable=True)),
        ("curriculum_chunks", sa.Column("chapter", sa.String(), nullable=True)),
        ("curriculum_chunks", sa.Column("curriculum_code", sa.String(), nullable=True)),
        ("curriculum_chunks", sa.Column("source_id", sa.String(), nullable=True)),
        ("curriculum_chunks", sa.Column("source_url", sa.String(), nullable=True)),
        ("ingested_sources", sa.Column("board", sa.String(), nullable=True)),
        ("ingested_sources", sa.Column("chapter", sa.String(), nullable=True)),
        ("ingested_sources", sa.Column("curriculum_code", sa.String(), nullable=True)),
        ("ingested_sources", sa.Column("description", sa.Text(), nullable=True)),
        ("ingested_sources", sa.Column("edu_score", sa.Integer(), nullable=True)),
        ("ingested_sources", sa.Column("error_code", sa.String(), nullable=True)),
        ("ingested_sources", sa.Column("error_message", sa.Text(), nullable=True)),
        ("ingested_sources", sa.Column("grade_level", sa.Integer(), nullable=True)),
        ("ingested_sources", sa.Column("last_attempt_at", sa.DateTime(), nullable=True)),
        ("ingested_sources", sa.Column("pipeline_version", sa.String(), nullable=True)),
        ("ingested_sources", sa.Column("raw_text", sa.Text(), nullable=True)),
        ("ingested_sources", sa.Column("retry_count", sa.Integer(), nullable=True, server_default="0")),
        ("ingested_sources", sa.Column("safety_audit", sa.JSON(), nullable=True)),
        ("ingested_sources", sa.Column("source_platform", sa.String(), nullable=False, server_default="unknown")),
        ("ingested_sources", sa.Column("subject", sa.String(), nullable=True)),
        ("ingested_sources", sa.Column("submitted_by", sa.String(), nullable=True)),
        ("ingested_sources", sa.Column("title", sa.String(), nullable=False, server_default="Discovered Resource")),
        ("ingested_sources", sa.Column("topic", sa.String(), nullable=True)),
        ("ingested_sources", sa.Column("url_hash", sa.String(), nullable=False, server_default="")),
        ("parent_student_links", sa.Column("relationship_type", sa.String(), nullable=True)),
        ("parent_student_links", sa.Column("revoked_at", sa.DateTime(), nullable=True)),
        ("parent_student_links", sa.Column("verification_method", sa.String(), nullable=True)),
        ("parent_student_links", sa.Column("verified_at", sa.DateTime(), nullable=True)),
        ("parent_student_links", sa.Column("verified_by", sa.String(), nullable=True)),
        ("parental_consent_logs", sa.Column("ip_hash", sa.String(), nullable=True)),
        ("parental_consent_logs", sa.Column("verification_token", sa.String(), nullable=True)),
        ("questions", sa.Column("created_at", sa.DateTime(), nullable=True)),
        ("questions", sa.Column("question_type", sa.String(), nullable=True)),
        ("quiz_attempts", sa.Column("attempt_number", sa.Integer(), nullable=True, server_default="1")),
        ("quiz_attempts", sa.Column("xp_awarded", sa.Integer(), nullable=True, server_default="0")),
        ("teacher_classes", sa.Column("assigned_at", sa.DateTime(), nullable=True)),
        ("teacher_classes", sa.Column("assigned_by", sa.String(), nullable=True)),
        ("users", sa.Column("email_verified", sa.Boolean(), nullable=True, server_default=sa.false())),
        ("users", sa.Column("guardian_verified", sa.Boolean(), nullable=True, server_default=sa.false())),
    ]
    for tbl, col in missing_columns:
        if not _has_column(tbl, col.name):
            op.add_column(tbl, col)

    # 2. Missing foreign-key indexes (C33)
    fk_indexes = [
        ("ix_users_school_id", "users", ["school_id"]),
        ("ix_student_profiles_school_id", "student_profiles", ["school_id"]),
        ("ix_student_profiles_class_id", "student_profiles", ["class_id"]),
        ("ix_content_items_school_id", "content_items", ["school_id"]),
        ("ix_content_items_submitted_by", "content_items", ["submitted_by"]),
        ("ix_quizzes_content_item_id", "quizzes", ["content_item_id"]),
        ("ix_quizzes_school_id", "quizzes", ["school_id"]),
        ("ix_questions_quiz_id", "questions", ["quiz_id"]),
        ("ix_school_classes_school_id", "school_classes", ["school_id"]),
        ("ix_user_badges_user_id", "user_badges", ["user_id"]),
        ("ix_user_badges_badge_id", "user_badges", ["badge_id"]),
        ("ix_class_assignments_class_id", "class_assignments", ["class_id"]),
        ("ix_class_assignments_content_item_id", "class_assignments", ["content_item_id"]),
        ("ix_class_assignments_quiz_id", "class_assignments", ["quiz_id"]),
        ("ix_curriculum_chunks_source_id", "curriculum_chunks", ["source_id"]),
        ("ix_parental_consent_logs_student", "parental_consent_logs", ["student_user_id"]),
        ("ix_parental_consent_logs_parent", "parental_consent_logs", ["parent_user_id"]),
        ("ix_content_reports_reporter", "content_reports", ["reporter_user_id"]),
        ("ix_content_reports_content", "content_reports", ["content_item_id"]),
        ("ix_pending_guardian_invitations_student", "pending_guardian_invitations", ["student_user_id"]),
        ("ix_parental_screen_time_student", "parental_screen_time_policies", ["student_user_id"]),
    ]
    for name, table, cols in fk_indexes:
        _create_index_if_missing(name, table, cols)

    # 3. Case-insensitive unique index on users.email (C12)
    if not _has_index("users", "uq_users_email_lower"):
        op.execute("CREATE UNIQUE INDEX uq_users_email_lower ON users (lower(email))")

    # 4. PostgreSQL-specific safe defaults & NOT NULL hardening
    if dialect == "postgresql":
        op.execute("UPDATE child_profiles SET created_at = NOW() WHERE created_at IS NULL")
        op.execute("ALTER TABLE child_profiles ALTER COLUMN created_at SET DEFAULT NOW()")
        op.execute("ALTER TABLE child_profiles ALTER COLUMN created_at SET NOT NULL")
        op.execute("ALTER TABLE content_items ALTER COLUMN moderation_status SET DEFAULT 'PENDING_REVIEW'")
        op.execute("ALTER TABLE content_items ALTER COLUMN human_reviewed SET DEFAULT false")
        op.execute("ALTER TABLE content_items ALTER COLUMN is_approved SET DEFAULT false")
        op.execute("ALTER TABLE content_items ALTER COLUMN age_min SET DEFAULT 10")
        op.execute("ALTER TABLE content_items ALTER COLUMN age_max SET DEFAULT 17")
        op.execute(
            "DO $$ BEGIN "
            "IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_staff_requires_school') THEN "
            "ALTER TABLE users ADD CONSTRAINT ck_staff_requires_school "
            "CHECK (role NOT IN ('teacher', 'school_admin') OR school_id IS NOT NULL) NOT VALID; "
            "END IF; END $$;"
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("ALTER TABLE users DROP CONSTRAINT IF EXISTS ck_staff_requires_school")
    op.execute("DROP INDEX IF EXISTS uq_users_email_lower")
    for idx_name, table in [
        ("ix_users_school_id", "users"),
        ("ix_student_profiles_school_id", "student_profiles"),
        ("ix_student_profiles_class_id", "student_profiles"),
        ("ix_content_items_school_id", "content_items"),
        ("ix_content_items_submitted_by", "content_items"),
        ("ix_quizzes_content_item_id", "quizzes"),
        ("ix_quizzes_school_id", "quizzes"),
        ("ix_questions_quiz_id", "questions"),
        ("ix_school_classes_school_id", "school_classes"),
        ("ix_user_badges_user_id", "user_badges"),
        ("ix_user_badges_badge_id", "user_badges"),
        ("ix_class_assignments_class_id", "class_assignments"),
        ("ix_class_assignments_content_item_id", "class_assignments"),
        ("ix_class_assignments_quiz_id", "class_assignments"),
        ("ix_curriculum_chunks_source_id", "curriculum_chunks"),
        ("ix_parental_consent_logs_student", "parental_consent_logs"),
        ("ix_parental_consent_logs_parent", "parental_consent_logs"),
        ("ix_content_reports_reporter", "content_reports"),
        ("ix_content_reports_content", "content_reports"),
        ("ix_pending_guardian_invitations_student", "pending_guardian_invitations"),
        ("ix_parental_screen_time_student", "parental_screen_time_policies"),
    ]:
        if _has_index(table, idx_name):
            op.drop_index(idx_name, table_name=table)
    if _has_column("content_items", "submitted_by"):
        op.drop_column("content_items", "submitted_by")
