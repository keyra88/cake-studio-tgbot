"""Lightweight per-engine TTL cache for hot settings and admin role lookups."""

import time
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession


class TTLCacheStore:
    """In-process key-value TTL cache partitioned by SQLAlchemy engine bind."""

    def __init__(self, ttl_seconds: float = 30.0) -> None:
        self.ttl_seconds = ttl_seconds
        self._entries: dict[tuple[str, int], tuple[object, float]] = {}

    @staticmethod
    def _bind_key(session: AsyncSession) -> int:
        try:
            bind = session.get_bind()
        except Exception:
            bind = None
        return id(bind) if bind is not None else 0

    def get(self, name: str, session: AsyncSession) -> tuple[bool, object]:
        """Return (hit, value) for the cache entry bound to session's engine."""
        key = (name, self._bind_key(session))
        entry = self._entries.get(key)
        if entry is None:
            return False, None
        value, expires_at = entry
        if time.monotonic() >= expires_at:
            del self._entries[key]
            return False, None
        return True, value

    def set(self, name: str, session: AsyncSession, value: object) -> None:
        """Store a cached value with configured TTL."""
        key = (name, self._bind_key(session))
        self._entries[key] = (value, time.monotonic() + self.ttl_seconds)

    def invalidate(
        self,
        name: str,
        session: Optional[AsyncSession] = None,
    ) -> None:
        """Invalidate entries for the given cache key name."""
        if session is not None:
            self._entries.pop((name, self._bind_key(session)), None)
            return
        for key in [k for k in self._entries if k[0] == name]:
            del self._entries[key]


app_cache = TTLCacheStore(ttl_seconds=30.0)
