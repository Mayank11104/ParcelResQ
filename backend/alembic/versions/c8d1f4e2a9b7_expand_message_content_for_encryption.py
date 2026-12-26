"""expand_message_content_for_encryption

Revision ID: c8d1f4e2a9b7
Revises: 29bc7a35d542
Create Date: 2026-12-26 11:36:00.000000

Stage 5.2B Phase 5 additive constraint migration:
- Expands `ck_conv_messages_content_length` from `1..2000` to `1..12288` so
  AES-256-GCM base64url envelopes (`msgenc:v1:<key_id>:<blob>`) for up to
  2,000 multibyte UTF-8 characters (Devanagari/Tamil) persist safely.
- Application-layer validation strictly continues enforcing plaintext
  `MAX_MESSAGE_CONTENT_LENGTH = 2000`.
- Does NOT rewrite, delete, or re-encrypt existing legacy plaintext rows.

Downgrade limitations:
- Refuses to downgrade if any row in `conversation_messages` has
  `char_length(content) > 2000` (e.g., encrypted envelopes), preventing silent
  truncation or constraint failure.
"""

from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa

revision: str = "c8d1f4e2a9b7"
down_revision: Union[str, Sequence[str], None] = "29bc7a35d542"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LEGACY_CONTENT_LENGTH_CHECK = "char_length(content) >= 1 AND char_length(content) <= 2000"
ENCRYPTED_CONTENT_LENGTH_CHECK = (
    "char_length(content) >= 1 AND char_length(content) <= 12288"
)


def upgrade() -> None:
    op.drop_constraint(
        "ck_conv_messages_content_length",
        "conversation_messages",
        type_="check",
    )
    op.create_check_constraint(
        "ck_conv_messages_content_length",
        "conversation_messages",
        ENCRYPTED_CONTENT_LENGTH_CHECK,
    )


def downgrade() -> None:
    if not context.is_offline_mode():
        conn = op.get_bind()
        oversized_count = conn.execute(
            sa.text(
                "SELECT COUNT(*) FROM conversation_messages "
                "WHERE char_length(content) > 2000"
            )
        ).scalar_one()
        if oversized_count > 0:
            raise RuntimeError(
                f"Cannot downgrade c8d1f4e2a9b7: {oversized_count} row(s) in "
                "conversation_messages exceed 2000 characters (encrypted envelopes)."
            )

    op.drop_constraint(
        "ck_conv_messages_content_length",
        "conversation_messages",
        type_="check",
    )
    op.create_check_constraint(
        "ck_conv_messages_content_length",
        "conversation_messages",
        LEGACY_CONTENT_LENGTH_CHECK,
    )
