"""Add idempotency_key and unique index on quiz_attempts (DB-5 / HP4)

Revision ID: 004_quiz_attempt_idempotency
Revises: 003_security_hardening_and_indexes
Create Date: 2026-12-29 12:00:00.000000
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "004_quiz_attempt_idempotency"
down_revision: Union[str, None] = "003_security_hardening_and_indexes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, col: str) -> bool:
    insp = sa.inspect(op.get_bind())
    return col in [c["name"] for c in insp.get_columns(table)]


def _has_constraint_or_index(table: str, name: str) -> bool:
    insp = sa.inspect(op.get_bind())
    idx_names = {i["name"] for i in insp.get_indexes(table)}
    uq_names = {u["name"] for u in insp.get_unique_constraints(table)}
    return name in idx_names or name in uq_names


def upgrade() -> None:
    if not _has_column("quiz_attempts", "idempotency_key"):
        op.add_column("quiz_attempts", sa.Column("idempotency_key", sa.String(length=128), nullable=True))

    if not _has_constraint_or_index("quiz_attempts", "uq_student_quiz_idempotency"):
        op.create_index(
            "uq_student_quiz_idempotency",
            "quiz_attempts",
            ["student_user_id", "quiz_id", "idempotency_key"],
            unique=True,
        )


def downgrade() -> None:
    if _has_constraint_or_index("quiz_attempts", "uq_student_quiz_idempotency"):
        op.drop_index("uq_student_quiz_idempotency", table_name="quiz_attempts")
    if _has_column("quiz_attempts", "idempotency_key"):
        op.drop_column("quiz_attempts", "idempotency_key")
