"""add_orchestration_schema_foundations

Revision ID: 29bc7a35d542
Revises: 112a6e7052ab
Create Date: 2026-12-26 00:29:13.695905

Stage 5.2B Phase 1 additive schema migration:
- Adds lease/fencing, workflow_stage, pending-action, encrypted address draft,
  escalation, reminder, and tenant-scoped active_tms_operation_id columns,
  CHECK constraints, composite FK, and justified partial indexes to conversations.
- Adds durable next_retry_at column and pending-dispatch index to tms_operations
  (dispatched_at intentionally deferred; started_at + post-120s reconciliation
  already handles mid-flight crashes conservatively).
- Expands ck_conv_messages_delivery_state backward-compatibly to preserve legacy
  'sending' and 'sent' alongside 'persisted', 'accepted', 'delivered', and 'read'.

Downgrade limitations:
- Dropping the new conversations and tms_operations columns removes any data
  stored in them (acceptable only before Phase 2+ writes to those fields, or
  after exporting them).
- Downgrading refuses to run if conversation_messages contains rows using any
  new delivery_state ('persisted', 'accepted', 'delivered', 'read'), preventing
  silent data loss or constraint failures on rollback.
"""

from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "29bc7a35d542"
down_revision: Union[str, Sequence[str], None] = "112a6e7052ab"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LEGACY_DELIVERY_STATE_CHECK = (
    "delivery_state IN ('received', 'sending', 'sent', 'failed')"
)
EXPANDED_DELIVERY_STATE_CHECK = (
    "delivery_state IN ("
    "'received', 'sending', 'sent', 'persisted', 'accepted', "
    "'delivered', 'read', 'failed'"
    ")"
)


def upgrade() -> None:
    # 1. conversations: additive orchestration, lease-fencing, draft & reminder columns
    op.add_column(
        "conversations",
        sa.Column("processing_lease_id", sa.UUID(), nullable=True),
    )
    op.add_column(
        "conversations",
        sa.Column(
            "lease_generation",
            sa.BigInteger(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.add_column(
        "conversations",
        sa.Column(
            "processing_lease_expires_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )
    op.add_column(
        "conversations",
        sa.Column(
            "state_version",
            sa.BigInteger(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.add_column(
        "conversations",
        sa.Column(
            "workflow_stage",
            sa.String(length=40),
            server_default=sa.text("'initial'"),
            nullable=False,
        ),
    )
    op.add_column(
        "conversations",
        sa.Column(
            "pending_action_version",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.add_column(
        "conversations",
        sa.Column("pending_action_type", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "conversations",
        sa.Column(
            "pending_action_fingerprint", sa.String(length=64), nullable=True
        ),
    )
    op.add_column(
        "conversations",
        sa.Column(
            "pending_action_payload",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
    op.add_column(
        "conversations",
        sa.Column("pending_address_draft_ciphertext", sa.Text(), nullable=True),
    )
    op.add_column(
        "conversations",
        sa.Column(
            "pending_action_expires_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )
    op.add_column(
        "conversations",
        sa.Column(
            "clarification_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.add_column(
        "conversations",
        sa.Column("handoff_reason", sa.String(length=120), nullable=True),
    )
    op.add_column(
        "conversations",
        sa.Column(
            "reminder_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.add_column(
        "conversations",
        sa.Column("reminder_due_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "conversations",
        sa.Column("next_reminder_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "conversations",
        sa.Column("reminder_sent_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "conversations",
        sa.Column("active_tms_operation_id", sa.UUID(), nullable=True),
    )

    # 2. conversations: CHECK constraints
    op.create_check_constraint(
        "ck_conversations_lease_gen_non_negative",
        "conversations",
        "lease_generation >= 0",
    )
    op.create_check_constraint(
        "ck_conversations_state_version_non_negative",
        "conversations",
        "state_version >= 0",
    )
    op.create_check_constraint(
        "ck_conversations_workflow_stage_valid",
        "conversations",
        "workflow_stage IN ("
        "'initial', 'collecting_details', 'awaiting_confirmation', "
        "'executing', 'awaiting_reconciliation', 'completed_recovery', "
        "'escalated', 'closed_opt_out', 'closed_polite'"
        ")",
    )
    op.create_check_constraint(
        "ck_conversations_pending_action_ver_non_negative",
        "conversations",
        "pending_action_version >= 0",
    )
    op.create_check_constraint(
        "ck_conversations_pending_action_type_valid",
        "conversations",
        "pending_action_type IS NULL OR "
        "pending_action_type IN ('reattempt', 'address', 'prepaid', 'rto')",
    )
    op.create_check_constraint(
        "ck_conversations_clarification_non_negative",
        "conversations",
        "clarification_count >= 0",
    )
    op.create_check_constraint(
        "ck_conversations_reminder_count_bounds",
        "conversations",
        "reminder_count >= 0 AND reminder_count <= 1",
    )

    # 3. conversations: composite tenant-aware FK to tms_operations
    op.create_foreign_key(
        "fk_conversations_tenant_active_tms_op",
        "conversations",
        "tms_operations",
        ["tms_key_hash", "active_tms_operation_id"],
        ["tms_key_hash", "id"],
        ondelete="SET NULL (active_tms_operation_id)",
    )

    # 4. conversations: justified partial indexes
    op.create_index(
        "ix_conversations_lease_expiry",
        "conversations",
        ["processing_lease_expires_at"],
        unique=False,
        postgresql_where=sa.text("processing_lease_id IS NOT NULL"),
    )
    op.create_index(
        "ix_conversations_reminder_due",
        "conversations",
        ["reminder_due_at"],
        unique=False,
        postgresql_where=sa.text(
            "reminder_count = 0 AND reminder_due_at IS NOT NULL"
        ),
    )
    op.create_index(
        "ix_conversations_tenant_active_op",
        "conversations",
        ["tms_key_hash", "active_tms_operation_id"],
        unique=False,
        postgresql_where=sa.text("active_tms_operation_id IS NOT NULL"),
    )

    # 5. tms_operations: durable retry/reconciliation backoff timestamp & dispatch index
    op.add_column(
        "tms_operations",
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_tms_operations_pending_dispatch",
        "tms_operations",
        ["status", "operation_type", "created_at"],
        unique=False,
    )

    # 6. conversation_messages: backward-compatible delivery_state CHECK expansion
    op.drop_constraint(
        "ck_conv_messages_delivery_state",
        "conversation_messages",
        type_="check",
    )
    op.create_check_constraint(
        "ck_conv_messages_delivery_state",
        "conversation_messages",
        EXPANDED_DELIVERY_STATE_CHECK,
    )


def downgrade() -> None:
    # Guard against silently breaking or losing rows with new delivery states
    if not context.is_offline_mode():
        conn = op.get_bind()
        incompatible_count = conn.execute(
            sa.text(
                "SELECT COUNT(*) FROM conversation_messages "
                "WHERE delivery_state IN ('persisted', 'accepted', 'delivered', 'read')"
            )
        ).scalar_one()
        if incompatible_count > 0:
            raise RuntimeError(
                f"Cannot downgrade 29bc7a35d542: {incompatible_count} row(s) in "
                "conversation_messages use delivery_state values incompatible with "
                "legacy revision 112a6e7052ab ('persisted', 'accepted', 'delivered', 'read')."
            )

    op.drop_constraint(
        "ck_conv_messages_delivery_state",
        "conversation_messages",
        type_="check",
    )
    op.create_check_constraint(
        "ck_conv_messages_delivery_state",
        "conversation_messages",
        LEGACY_DELIVERY_STATE_CHECK,
    )

    op.drop_index("ix_tms_operations_pending_dispatch", table_name="tms_operations")
    op.drop_column("tms_operations", "next_retry_at")

    op.drop_index(
        "ix_conversations_tenant_active_op",
        table_name="conversations",
        postgresql_where=sa.text("active_tms_operation_id IS NOT NULL"),
    )
    op.drop_index(
        "ix_conversations_reminder_due",
        table_name="conversations",
        postgresql_where=sa.text(
            "reminder_count = 0 AND reminder_due_at IS NOT NULL"
        ),
    )
    op.drop_index(
        "ix_conversations_lease_expiry",
        table_name="conversations",
        postgresql_where=sa.text("processing_lease_id IS NOT NULL"),
    )

    op.drop_constraint(
        "fk_conversations_tenant_active_tms_op",
        "conversations",
        type_="foreignkey",
    )

    op.drop_constraint(
        "ck_conversations_reminder_count_bounds",
        "conversations",
        type_="check",
    )
    op.drop_constraint(
        "ck_conversations_clarification_non_negative",
        "conversations",
        type_="check",
    )
    op.drop_constraint(
        "ck_conversations_pending_action_type_valid",
        "conversations",
        type_="check",
    )
    op.drop_constraint(
        "ck_conversations_pending_action_ver_non_negative",
        "conversations",
        type_="check",
    )
    op.drop_constraint(
        "ck_conversations_workflow_stage_valid",
        "conversations",
        type_="check",
    )
    op.drop_constraint(
        "ck_conversations_state_version_non_negative",
        "conversations",
        type_="check",
    )
    op.drop_constraint(
        "ck_conversations_lease_gen_non_negative",
        "conversations",
        type_="check",
    )

    op.drop_column("conversations", "active_tms_operation_id")
    op.drop_column("conversations", "reminder_sent_at")
    op.drop_column("conversations", "next_reminder_at")
    op.drop_column("conversations", "reminder_due_at")
    op.drop_column("conversations", "reminder_count")
    op.drop_column("conversations", "handoff_reason")
    op.drop_column("conversations", "clarification_count")
    op.drop_column("conversations", "pending_action_expires_at")
    op.drop_column("conversations", "pending_address_draft_ciphertext")
    op.drop_column("conversations", "pending_action_payload")
    op.drop_column("conversations", "pending_action_fingerprint")
    op.drop_column("conversations", "pending_action_type")
    op.drop_column("conversations", "pending_action_version")
    op.drop_column("conversations", "workflow_stage")
    op.drop_column("conversations", "state_version")
    op.drop_column("conversations", "processing_lease_expires_at")
    op.drop_column("conversations", "lease_generation")
    op.drop_column("conversations", "processing_lease_id")
