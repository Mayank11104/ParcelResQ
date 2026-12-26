"""add_phase6_automation_tables

Revision ID: f2a9c4b7d1e3
Revises: c8d1f4e2a9b7
Create Date: 2026-12-26 11:55:00.000000

Stage 5.2B Phase 6 additive migration:
- Adds `conversations.legal_hold` (`BOOLEAN NOT NULL DEFAULT false`) to protect
  held records from automated retention purging.
- Adds 6 tenant-isolated durable automation tables:
  * `ndr_backfill_jobs`
  * `ndr_ingestion_state`
  * `recovery_activation_decisions`
  * `conversation_reminder_attempts`
  * `automation_controls`
  * `automation_job_runs`

All constraints use composite tenant foreign keys `(tms_key_hash, ...)` and
partial unique indexes guaranteeing single active backfill job, single
activation per NDR case, and at most one bounded reminder per conversation.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "f2a9c4b7d1e3"
down_revision: Union[str, Sequence[str], None] = "c8d1f4e2a9b7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column(
            "legal_hold",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )

    op.create_table(
        "ndr_backfill_jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tms_key_hash", sa.String(length=64), nullable=False),
        sa.Column("status_filter", sa.String(length=32), nullable=False, server_default=sa.text("'open'")),
        sa.Column("per_page", sa.Integer(), nullable=False, server_default=sa.text("50")),
        sa.Column("status", sa.String(length=32), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("current_page", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("last_completed_page", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("records_discovered", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("records_imported", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("records_skipped", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("records_failed", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("checkpoint_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("lease_owner", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("lease_generation", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_code", sa.String(length=64), nullable=True),
        sa.Column("last_error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("per_page >= 1 AND per_page <= 50", name="ck_ndr_backfill_per_page_bounds"),
        sa.CheckConstraint("status IN ('pending', 'running', 'paused', 'completed', 'failed')", name="ck_ndr_backfill_status_valid"),
        sa.CheckConstraint("current_page >= 1", name="ck_ndr_backfill_current_page_positive"),
        sa.CheckConstraint("last_completed_page >= 0", name="ck_ndr_backfill_last_page_non_negative"),
        sa.CheckConstraint("records_discovered >= 0 AND records_imported >= 0 AND records_skipped >= 0 AND records_failed >= 0", name="ck_ndr_backfill_counts_non_negative"),
        sa.CheckConstraint("lease_generation >= 0", name="ck_ndr_backfill_lease_gen_non_negative"),
    )
    op.create_index(
        "uq_ndr_backfill_active_tenant_status",
        "ndr_backfill_jobs",
        ["tms_key_hash", "status_filter"],
        unique=True,
        postgresql_where=sa.text("status IN ('pending', 'running')"),
    )
    op.create_index(
        "ix_ndr_backfill_tenant_created",
        "ndr_backfill_jobs",
        ["tms_key_hash", "created_at"],
    )

    op.create_table(
        "ndr_ingestion_state",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tms_key_hash", sa.String(length=64), nullable=False),
        sa.Column("source_key", sa.String(length=64), nullable=False, server_default=sa.text("'open_poll'")),
        sa.Column("last_page_checkpoint", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("last_status", sa.String(length=32), nullable=False, server_default=sa.text("'idle'")),
        sa.Column("last_fetched_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("last_created_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("last_updated_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("last_request_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("lease_owner", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("lease_generation", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_poll_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_poll_completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_code", sa.String(length=64), nullable=True),
        sa.Column("last_error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("tms_key_hash", "source_key", name="uq_ndr_ingestion_state_tenant_source"),
        sa.CheckConstraint("last_status IN ('idle', 'running', 'completed', 'partial', 'failed')", name="ck_ndr_ingestion_status_valid"),
        sa.CheckConstraint("last_page_checkpoint >= 1", name="ck_ndr_ingestion_page_positive"),
        sa.CheckConstraint("lease_generation >= 0", name="ck_ndr_ingestion_lease_gen_non_negative"),
    )

    op.create_table(
        "recovery_activation_decisions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tms_key_hash", sa.String(length=64), nullable=False),
        sa.Column("ndr_case_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("shipment_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("decision", sa.String(length=24), nullable=False),
        sa.Column("reason_code", sa.String(length=64), nullable=False),
        sa.Column("reason_detail", sa.String(length=255), nullable=True),
        sa.Column("source", sa.String(length=32), nullable=False, server_default=sa.text("'manual_activation'")),
        sa.Column("ndr_age_hours", sa.Integer(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("decision IN ('activated', 'skipped', 'rejected')", name="ck_recovery_activation_decision_valid"),
        sa.ForeignKeyConstraint(
            ["tms_key_hash", "ndr_case_id"],
            ["ndr_cases.tms_key_hash", "ndr_cases.id"],
            ondelete="CASCADE",
            name="fk_recovery_activation_tenant_ndr",
        ),
        sa.ForeignKeyConstraint(
            ["tms_key_hash", "shipment_id"],
            ["shipments.tms_key_hash", "shipments.id"],
            ondelete="CASCADE",
            name="fk_recovery_activation_tenant_shipment",
        ),
        sa.ForeignKeyConstraint(
            ["tms_key_hash", "conversation_id"],
            ["conversations.tms_key_hash", "conversations.id"],
            ondelete="SET NULL (conversation_id)",
            name="fk_recovery_activation_tenant_conv",
        ),
    )
    op.create_index(
        "uq_recovery_activation_activated_case",
        "recovery_activation_decisions",
        ["tms_key_hash", "ndr_case_id"],
        unique=True,
        postgresql_where=sa.text("decision = 'activated'"),
    )
    op.create_index(
        "ix_recovery_activation_tenant_decided",
        "recovery_activation_decisions",
        ["tms_key_hash", "decision", "decided_at"],
    )

    op.create_table(
        "conversation_reminder_attempts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tms_key_hash", sa.String(length=64), nullable=False),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("reminder_seq", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default=sa.text("'scheduled'")),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("cancel_reason", sa.String(length=64), nullable=True),
        sa.Column("message_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("tms_key_hash", "conversation_id", "reminder_seq", name="uq_reminder_attempts_tenant_conv_seq"),
        sa.CheckConstraint("reminder_seq = 1", name="ck_reminder_attempts_seq_bounded"),
        sa.CheckConstraint("status IN ('scheduled', 'processing', 'sent', 'cancelled', 'suppressed', 'failed')", name="ck_reminder_attempts_status_valid"),
        sa.CheckConstraint("attempt_count >= 0", name="ck_reminder_attempts_count_non_negative"),
        sa.ForeignKeyConstraint(
            ["tms_key_hash", "conversation_id"],
            ["conversations.tms_key_hash", "conversations.id"],
            ondelete="CASCADE",
            name="fk_reminder_attempts_tenant_conv",
        ),
    )
    op.create_index(
        "ix_reminder_attempts_tenant_status_due",
        "conversation_reminder_attempts",
        ["tms_key_hash", "status", "scheduled_for"],
    )

    op.create_table(
        "automation_controls",
        sa.Column("scope_key", sa.String(length=80), primary_key=True, nullable=False),
        sa.Column("tms_key_hash", sa.String(length=64), nullable=True),
        sa.Column("automated_contact_paused", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("pause_reason", sa.String(length=160), nullable=True),
        sa.Column("updated_by", sa.String(length=120), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )

    op.create_table(
        "automation_job_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tms_key_hash", sa.String(length=64), nullable=True),
        sa.Column("job_type", sa.String(length=48), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default=sa.text("'running'")),
        sa.Column("processed_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("succeeded_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("skipped_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("failed_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("summary_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('running', 'completed', 'partial', 'failed', 'stopped')", name="ck_automation_job_runs_status_valid"),
        sa.CheckConstraint("processed_count >= 0 AND succeeded_count >= 0 AND skipped_count >= 0 AND failed_count >= 0", name="ck_automation_job_runs_counts_non_negative"),
    )
    op.create_index(
        "ix_automation_job_runs_type_started",
        "automation_job_runs",
        ["job_type", "started_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_automation_job_runs_type_started", table_name="automation_job_runs")
    op.drop_table("automation_job_runs")

    op.drop_table("automation_controls")

    op.drop_index("ix_reminder_attempts_tenant_status_due", table_name="conversation_reminder_attempts")
    op.drop_table("conversation_reminder_attempts")

    op.drop_index("ix_recovery_activation_tenant_decided", table_name="recovery_activation_decisions")
    op.drop_index("uq_recovery_activation_activated_case", table_name="recovery_activation_decisions")
    op.drop_table("recovery_activation_decisions")

    op.drop_table("ndr_ingestion_state")

    op.drop_index("ix_ndr_backfill_tenant_created", table_name="ndr_backfill_jobs")
    op.drop_index("uq_ndr_backfill_active_tenant_status", table_name="ndr_backfill_jobs")
    op.drop_table("ndr_backfill_jobs")

    op.drop_column("conversations", "legal_hold")
