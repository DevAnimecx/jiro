"""JWT session management with revocation support.

Sessions live in the same SQLite file as everything else: creation, revocation,
validity checks and cleanup. There is no Redis and no second service to run.
"""

from __future__ import annotations

import time
from typing import Any, Dict, List

from jiro.config import Settings
from jiro.db import Database


class SessionManager:
    """Manages JWT sessions backed by SQLite.

    Features:
    - Tracks active sessions in the database
    - Supports JWT revocation (logout, security incident)
    - Automatic cleanup of expired sessions
    """

    def __init__(self, settings: Settings, db: Database) -> None:
        self.settings = settings
        self.db = db

    async def create_session(self, key_id: str, jti: str, expires_at: float,
                             user_agent: str = "", ip_address: str = "") -> None:
        """Create a new session record."""
        await self.db.session_create(jti, key_id, expires_at, user_agent, ip_address)

    async def revoke_session(self, jti: str) -> None:
        """Revoke a session by JTI (logout/security)."""
        await self.db.session_revoke(jti)

    async def revoke_all_sessions(self, key_id: str) -> int:
        """Revoke all sessions for an API key.

        Returns:
            Number of sessions revoked
        """
        sessions = await self.db.session_list_for_key(key_id)
        count = 0
        for session in sessions:
            if not session.get("revoked"):
                await self.revoke_session(session["jti"])
                count += 1
        return count

    async def is_session_valid(self, jti: str) -> bool:
        """Check if a session is still valid."""
        return await self.db.session_is_valid(jti)

    async def cleanup_expired(self) -> int:
        """Remove expired sessions from the database.

        Returns:
            Number of sessions deleted
        """
        return await self.db.session_cleanup()

    async def get_active_sessions(self, key_id: str) -> List[Dict[str, Any]]:
        """Get all active (non-revoked) sessions for an API key."""
        sessions = await self.db.session_list_for_key(key_id)
        now = time.time()
        return [
            s for s in sessions
            if not s.get("revoked") and s.get("expires_at", 0) > now
        ]
