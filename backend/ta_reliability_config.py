"""
Trust Assistant reliability program — runtime configuration.

All env-driven flags live here so the program has a single source of truth.
These flags are read-only after startup; they are intentionally simple
(getenv booleans/strings) so Railway changes take effect on next deploy.
"""
import os
from typing import Optional


def _bool_from_env(name: str, default: bool = False) -> bool:
    """Parse a truthy env var. Values: 1/true/yes/on (case-insensitive)."""
    value = os.environ.get(name, "").strip().lower()
    if not value:
        return default
    return value in ("1", "true", "yes", "on", "enabled")


class TAConfig:
    """Central configuration for the TA reliability program."""

    MAINTENANCE_MODE: bool = _bool_from_env("TA_MAINTENANCE_MODE", False)
    MAINTENANCE_MESSAGE: str = (
        "Trust Assistant is under maintenance — we're making it smarter and safer. Back shortly."
    )

    # Named flags (REV3 ladder off→shadow→enforce; rollback = flag flip).
    # GUARD_APPEND gates the P1.1 de-wedge breaker (stream path); it is
    # shadow-tracked always but only REWRITES text when True. Default False
    # per REV3 until 48h FP measurement gates the enforce phase.
    CLAIM_GATE: str = os.environ.get("CLAIM_GATE", "off").strip().lower() or "off"
    GUARD_APPEND: bool = _bool_from_env("GUARD_APPEND", False)  # P1.1 de-wedge breaker (off→shadow→enforce)
    LEDGER_STRICT: bool = _bool_from_env("LEDGER_STRICT", False)
    REPLY_CONTRACT: str = os.environ.get("REPLY_CONTRACT", "legacy").strip().lower() or "legacy"

    @classmethod
    def public_snapshot(cls) -> dict:
        """Public-safe config values returned by /api/config/public."""
        return {
            "trust_assistant": {
                "maintenance": cls.MAINTENANCE_MODE,
                "message": cls.MAINTENANCE_MESSAGE,
            }
        }
