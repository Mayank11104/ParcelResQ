"""Shared pytest configuration and path setup."""

import base64
import os
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

# Provision an ephemeral, dedicated test-only MESSAGE_ENCRYPTION_KEY for offline
# suites so ConversationService exercises real AES-256-GCM encryption at rest.
# Missing-key fail-closed tests explicitly override this with None/delenv.
if not os.environ.get("MESSAGE_ENCRYPTION_KEY"):
    os.environ["MESSAGE_ENCRYPTION_KEY"] = base64.urlsafe_b64encode(
        os.urandom(32)
    ).decode("ascii")
