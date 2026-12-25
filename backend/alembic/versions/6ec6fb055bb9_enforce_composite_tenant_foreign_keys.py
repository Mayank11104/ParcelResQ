"""enforce_composite_tenant_foreign_keys

Revision ID: 6ec6fb055bb9
Revises: 978893e6d221
Create Date: 2026-12-24 19:58:27.734050

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '6ec6fb055bb9'
down_revision: Union[str, Sequence[str], None] = '978893e6d221'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_PREFLIGHT_CHECKS: tuple[tuple[str, str], ...] = (
    (
        "ndr_cases -> shipments",
        """
        SELECT COUNT(*) FROM ndr_cases n
        LEFT JOIN shipments s ON n.shipment_id = s.id
        WHERE s.id IS NULL OR n.tms_key_hash <> s.tms_key_hash
        """,
    ),
    (
        "tms_operations -> shipments",
        """
        SELECT COUNT(*) FROM tms_operations o
        LEFT JOIN shipments s ON o.shipment_id = s.id
        WHERE s.id IS NULL OR o.tms_key_hash <> s.tms_key_hash
        """,
    ),
    (
        "tms_operations -> ndr_cases",
        """
        SELECT COUNT(*) FROM tms_operations o
        LEFT JOIN ndr_cases n ON o.ndr_case_id = n.id
        WHERE o.ndr_case_id IS NOT NULL
          AND (n.id IS NULL OR o.tms_key_hash <> n.tms_key_hash)
        """,
    ),
    (
        "customer_opt_outs -> tms_operations",
        """
        SELECT COUNT(*) FROM customer_opt_outs c
        LEFT JOIN tms_operations o ON c.tms_operation_id = o.id
        WHERE o.id IS NULL OR c.tms_key_hash <> o.tms_key_hash
        """,
    ),
)


def assert_tenant_fk_consistency(connection: sa.Connection) -> None:
    """Fail safely before altering constraints if cross-tenant or orphan FK rows exist."""
    violations: list[str] = []
    for label, sql in _PREFLIGHT_CHECKS:
        bad_count = int(connection.execute(sa.text(sql)).scalar_one())
        if bad_count > 0:
            violations.append(f"{label}: {bad_count} inconsistent row(s)")
    if violations:
        details = "; ".join(violations)
        raise RuntimeError(
            "Cannot enforce composite tenant foreign keys because existing data contains "
            f"cross-tenant or orphan references ({details}). Resolve mismatched rows before retrying."
        )


def upgrade() -> None:
    conn = op.get_bind()
    assert_tenant_fk_consistency(conn)

    # 1. Add composite (tms_key_hash, id) unique targets on parent tables
    op.create_unique_constraint(
        "uq_shipments_tenant_id", "shipments", ["tms_key_hash", "id"]
    )
    op.create_unique_constraint(
        "uq_ndr_cases_tenant_id", "ndr_cases", ["tms_key_hash", "id"]
    )
    op.create_unique_constraint(
        "uq_tms_operations_tenant_id", "tms_operations", ["tms_key_hash", "id"]
    )

    # 2. Drop legacy single-column foreign keys
    op.drop_constraint(
        "ndr_cases_shipment_id_fkey", "ndr_cases", type_="foreignkey"
    )
    op.drop_constraint(
        "tms_operations_shipment_id_fkey", "tms_operations", type_="foreignkey"
    )
    op.drop_constraint(
        "tms_operations_ndr_case_id_fkey", "tms_operations", type_="foreignkey"
    )
    op.drop_constraint(
        "customer_opt_outs_tms_operation_id_fkey",
        "customer_opt_outs",
        type_="foreignkey",
    )

    # 3. Create tenant-aware composite foreign keys
    op.create_foreign_key(
        "fk_ndr_cases_tenant_shipment",
        "ndr_cases",
        "shipments",
        ["tms_key_hash", "shipment_id"],
        ["tms_key_hash", "id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_tms_operations_tenant_shipment",
        "tms_operations",
        "shipments",
        ["tms_key_hash", "shipment_id"],
        ["tms_key_hash", "id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_tms_operations_tenant_ndr_case",
        "tms_operations",
        "ndr_cases",
        ["tms_key_hash", "ndr_case_id"],
        ["tms_key_hash", "id"],
        ondelete="SET NULL (ndr_case_id)",
    )
    op.create_foreign_key(
        "fk_opt_outs_tenant_operation",
        "customer_opt_outs",
        "tms_operations",
        ["tms_key_hash", "tms_operation_id"],
        ["tms_key_hash", "id"],
        ondelete="RESTRICT",
    )


def downgrade() -> None:
    # 1. Drop composite tenant foreign keys
    op.drop_constraint(
        "fk_opt_outs_tenant_operation", "customer_opt_outs", type_="foreignkey"
    )
    op.drop_constraint(
        "fk_tms_operations_tenant_ndr_case", "tms_operations", type_="foreignkey"
    )
    op.drop_constraint(
        "fk_tms_operations_tenant_shipment", "tms_operations", type_="foreignkey"
    )
    op.drop_constraint(
        "fk_ndr_cases_tenant_shipment", "ndr_cases", type_="foreignkey"
    )

    # 2. Restore original single-column foreign keys
    op.create_foreign_key(
        "customer_opt_outs_tms_operation_id_fkey",
        "customer_opt_outs",
        "tms_operations",
        ["tms_operation_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "tms_operations_ndr_case_id_fkey",
        "tms_operations",
        "ndr_cases",
        ["ndr_case_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "tms_operations_shipment_id_fkey",
        "tms_operations",
        "shipments",
        ["shipment_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "ndr_cases_shipment_id_fkey",
        "ndr_cases",
        "shipments",
        ["shipment_id"],
        ["id"],
        ondelete="CASCADE",
    )

    # 3. Drop composite unique constraints
    op.drop_constraint(
        "uq_tms_operations_tenant_id", "tms_operations", type_="unique"
    )
    op.drop_constraint("uq_ndr_cases_tenant_id", "ndr_cases", type_="unique")
    op.drop_constraint("uq_shipments_tenant_id", "shipments", type_="unique")
