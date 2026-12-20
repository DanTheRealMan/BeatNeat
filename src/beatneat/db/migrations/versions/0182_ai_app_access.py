"""Keep AI apps that were connected before 0.8.67 working as they did.

Connected apps may apply changes only where the person allows it, and a library starts without
that. This update looks once whether an AI app was connected to a library in use: BeatNeat's entry
in an app's settings on this computer, or a job that an app started. Then the permission stays on,
and Settings says why. Everywhere else it is off from now on, also for an app that somebody
connects by hand later (application/ai_app_access.py).

Revision ID: 0182_ai_app_access
Revises: 0181_pending_file_recovery
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = "0182_ai_app_access"
down_revision = "0181_pending_file_recovery"
branch_labels = None
depends_on = None
FOREIGN_KEY_CHECK_AFTER = False


def upgrade() -> None:
    connection = op.get_bind()
    used, asked = connection.execute(
        text(
            """
            SELECT EXISTS (SELECT 1 FROM app_settings WHERE key = 'user_settings')
                OR EXISTS (SELECT 1 FROM scan_roots)
                OR EXISTS (SELECT 1 FROM inventory_records),
                EXISTS (SELECT 1 FROM operation_runs WHERE transport = 'mcp')
            """
        )
    ).one()
    if used and (asked or _an_app_is_connected()):
        op.execute(
            """
            INSERT OR IGNORE INTO app_settings (key, value, updated_at)
            VALUES ('ai_app_access', '{"may_apply": true, "why": "connected_before"}',
                    CURRENT_TIMESTAMP)
            """
        )


def _an_app_is_connected() -> bool:
    """Read the settings of the AI apps on this computer. No answer counts as no connection."""

    try:
        from mp3_cleaner.installer import system
        from mp3_cleaner.installer.ai_apps import APPS

        apps = system.apps_on_this_computer()
        return any(apps.names(app.key) for app in APPS)
    except Exception:  # the update never fails for this
        return False


def downgrade() -> None:
    op.execute("DELETE FROM app_settings WHERE key = 'ai_app_access'")
