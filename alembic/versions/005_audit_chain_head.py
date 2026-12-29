"""Add single-row audit_chain_head table for multi-worker sequence locking (SCALE-4 / HP21)

Revision ID: 005_audit_chain_head
Revises: 004_quiz_attempt_idempotency
Create Date: 2026-12-29 12:15:00.000000
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "005_audit_chain_head"
down_revision: Union[str, None] = "004_quiz_attempt_idempotency"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

GENESIS_HASH = "0" * 64


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "audit_chain_head" not in insp.get_table_names():
        op.create_table(
            "audit_chain_head",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("last_sequence_number", sa.BigInteger(), nullable=False, server_default="0"),
            sa.Column("last_event_hash", sa.String(), nullable=False, server_default=GENESIS_HASH),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
        )

    # Seed head row (id=1) from the latest existing audit_events row if present
    existing_head = bind.execute(sa.text("SELECT id FROM audit_chain_head WHERE id = 1")).first()
    if not existing_head:
        last_ev = bind.execute(
            sa.text("SELECT sequence_number, event_hash FROM audit_events ORDER BY sequence_number DESC LIMIT 1")
        ).first()
        last_seq = int(last_ev[0]) if last_ev and last_ev[0] else 0
        last_hash = str(last_ev[1]) if last_ev and last_ev[1] else GENESIS_HASH
        bind.execute(
            sa.text(
                "INSERT INTO audit_chain_head (id, last_sequence_number, last_event_hash) "
                "VALUES (1, :seq, :h)"
            ),
            {"seq": last_seq, "h": last_hash},
        )


def downgrade() -> None:
    bind = op.get_bind()
    if "audit_chain_head" in sa.inspect(bind).get_table_names():
        op.drop_table("audit_chain_head")
