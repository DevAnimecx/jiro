"""Peer discovery and the local registry.

Two mechanisms, one interface:

* a SQLite registry (``jiro network add``) that always works, including on a
  laptop with no multicast DNS;
* mDNS (``_jiro._tcp.local.``) when the optional ``zeroconf`` package is
  installed, so two instances on the same LAN can find each other without
  typing URLs.

Both produce the same :class:`Peer` rows. Nothing here talks to a cloud
directory.
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit, urlunsplit

import httpx

from .protocol import (
    A2AError,
    A2AValidationError,
    CARD_PATH,
    AgentCard,
)

MDNS_SERVICE = "_jiro._tcp.local."


def normalise_url(url: str) -> str:
    """Trim whitespace, trailing slashes and a trailing card path."""
    text = str(url or "").strip()
    if not text:
        raise A2AValidationError("peer url is required")
    parsed = urlsplit(text)
    if parsed.scheme not in ("http", "https"):
        raise A2AValidationError("peer url must use http or https")
    if not parsed.netloc:
        raise A2AValidationError("peer url has no host")
    path = parsed.path.rstrip("/")
    for suffix in (CARD_PATH, "/v1/a2a/card", "/mcp"):
        if path.endswith(suffix):
            path = path[: -len(suffix)]
    return urlunsplit((parsed.scheme, parsed.netloc, path, "", "")).rstrip("/")


def peer_id(url: str) -> str:
    return hashlib.sha256(normalise_url(url).encode("utf-8")).hexdigest()[:12]


def _lookup_url(identifier: str) -> str:
    try:
        return normalise_url(identifier)
    except A2AValidationError:
        return ""


@dataclass(frozen=True)
class Peer:
    id: str
    name: str
    url: str
    role: str
    roles: Tuple[str, ...]
    version: str = ""
    healthy: bool = True
    last_seen: float = 0.0
    created_at: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "url": self.url,
            "role": self.role,
            "roles": list(self.roles),
            "version": self.version,
            "healthy": self.healthy,
            "last_seen": self.last_seen,
            "created_at": self.created_at,
        }


def _peer_from_row(row: Dict[str, Any]) -> Peer:
    import json

    try:
        roles = tuple(json.loads(row.get("roles") or "[]"))
    except (TypeError, ValueError):
        roles = ()
    return Peer(
        id=str(row["id"]),
        name=str(row.get("name") or ""),
        url=str(row["url"]),
        role=str(row.get("role") or "researcher"),
        roles=roles,
        version=str(row.get("version") or ""),
        healthy=bool(row.get("healthy", 1)),
        last_seen=float(row.get("last_seen") or 0.0),
        created_at=float(row.get("created_at") or 0.0),
    )


class PeerRegistry:
    """SQLite-backed peer list. One row per URL, upserted on re-add."""

    def __init__(self, db: Any) -> None:
        self._db = db

    async def add(
        self,
        url: str,
        *,
        role: str = "",
        name: str = "",
        card: Optional[AgentCard] = None,
        healthy: bool = True,
    ) -> Peer:
        from .roles import normalise_role

        clean = normalise_url(url)
        roles = card.roles if card is not None else ()
        selected = normalise_role(role or (roles[0] if roles else "researcher"))
        if roles and selected not in roles:
            raise A2AValidationError(
                f"peer does not advertise role {selected!r}; "
                f"advertised: {', '.join(roles)}")
        now = time.time()
        existing = await self._db.fetchone(
            "SELECT id FROM a2a_peers WHERE url = ?", (clean,))
        identifier = str(existing["id"]) if existing else peer_id(clean)
        import json

        await self._db.execute(
            """
            INSERT INTO a2a_peers
                (id, name, url, role, roles, version, healthy, last_seen, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(url) DO UPDATE SET
                name = excluded.name,
                role = excluded.role,
                roles = excluded.roles,
                version = excluded.version,
                healthy = excluded.healthy,
                last_seen = excluded.last_seen
            """,
            (
                identifier,
                name or (card.name if card else clean),
                clean,
                selected,
                json.dumps(list(roles or (selected,))),
                card.version if card else "",
                1 if healthy else 0,
                now,
                now,
            ),
        )
        peer = await self.get(identifier)
        assert peer is not None
        return peer

    async def list(self, *, healthy_only: bool = False) -> List[Peer]:
        sql = "SELECT * FROM a2a_peers"
        if healthy_only:
            sql += " WHERE healthy = 1"
        sql += " ORDER BY role, name, url"
        rows = await self._db.fetchall(sql)
        return [_peer_from_row(row) for row in rows]

    async def get(self, identifier: str) -> Optional[Peer]:
        row = await self._db.fetchone(
            "SELECT * FROM a2a_peers WHERE id = ? OR url = ?",
            (identifier, _lookup_url(identifier) if identifier else ""),
        )
        return _peer_from_row(row) if row else None

    async def remove(self, identifier: str) -> bool:
        rows = await self._db.fetchall(
            "SELECT id FROM a2a_peers WHERE id = ? OR url = ?",
            (identifier, _lookup_url(identifier) if identifier else ""),
        )
        if not rows:
            return False
        await self._db.execute(
            "DELETE FROM a2a_peers WHERE id = ?", (rows[0]["id"],))
        return True

    async def touch(
        self, identifier: str, *, healthy: bool = True, card: Optional[AgentCard] = None,
    ) -> Optional[Peer]:
        peer = await self.get(identifier)
        if peer is None:
            return None
        roles = list(card.roles if card else peer.roles)
        await self._db.execute(
            """
            UPDATE a2a_peers
               SET healthy = ?, last_seen = ?, version = ?, roles = ?
             WHERE id = ?
            """,
            (
                1 if healthy else 0,
                time.time(),
                card.version if card else peer.version,
                __import__("json").dumps(roles),
                peer.id,
            ),
        )
        return await self.get(peer.id)


async def probe(
    url: str, *, client: Optional[httpx.AsyncClient] = None,
    timeout: float = 5.0,
) -> AgentCard:
    """Fetch a peer's card, trying the well-known path then the API path."""
    base = normalise_url(url)
    owns_client = client is None
    client = client or httpx.AsyncClient(timeout=timeout)
    try:
        last_error: Optional[Exception] = None
        for path in (CARD_PATH, "/v1/a2a/card"):
            try:
                response = await client.get(base + path)
            except httpx.HTTPError as exc:
                last_error = exc
                continue
            if response.status_code == 200:
                try:
                    return AgentCard.from_dict(response.json())
                except (ValueError, A2AValidationError) as exc:
                    raise A2AValidationError(
                        f"{base} returned an invalid agent card: {exc}") from exc
            last_error = A2AError(f"{base}{path} returned {response.status_code}")
        raise A2AError(f"no agent card at {base}: {last_error}")
    finally:
        if owns_client:
            await client.aclose()


def mdns_available() -> bool:
    try:
        import zeroconf  # noqa: F401
    except Exception:
        return False
    return True


def url_from_service(
    *,
    addresses: List[str],
    port: int,
    properties: Optional[Dict[Any, Any]] = None,
    name: str = "",
) -> str:
    """Turn one resolved mDNS service into a base URL."""
    properties = properties or {}
    declared = properties.get(b"url") or properties.get("url")
    if isinstance(declared, bytes):
        declared = declared.decode("utf-8", "replace")
    if declared:
        return normalise_url(str(declared))
    host = next((ip for ip in addresses if ":" not in ip), "")
    if not host and addresses:
        host = addresses[0]
    if not host:
        hint = properties.get(b"host") or properties.get("host") or name
        host = str(hint or "").strip().rstrip(".")
    if not host or not port:
        raise A2AValidationError("mDNS service has no address or port")
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return normalise_url(f"http://{host}:{int(port)}")


async def discover_mdns(timeout: float = 2.5) -> List[str]:
    """Browse ``_jiro._tcp.local.`` and return peer base URLs.

    Requires the optional ``zeroconf`` package. Returns an empty list when it
    is not installed; callers fall back to the SQLite registry.
    """
    if not mdns_available():
        return []
    return await asyncio.to_thread(_browse_mdns, timeout)


def _browse_mdns(timeout: float) -> List[str]:
    from zeroconf import ServiceBrowser, ServiceListener, Zeroconf

    found: List[str] = []

    class Listener(ServiceListener):
        def add_service(self, zc, type_, name):  # noqa: N802 - library API
            info = zc.get_service_info(type_, name, timeout=int(timeout * 1000))
            if not info:
                return
            try:
                url = url_from_service(
                    addresses=[str(item) for item in info.parsed_addresses()],
                    port=info.port,
                    properties=info.properties,
                    name=name,
                )
            except A2AValidationError:
                return
            if url not in found:
                found.append(url)

        def update_service(self, zc, type_, name):  # noqa: N802 - library API
            self.add_service(zc, type_, name)

        def remove_service(self, zc, type_, name):  # noqa: N802 - library API
            return

    zc = Zeroconf()
    try:
        ServiceBrowser(zc, MDNS_SERVICE, Listener())
        time.sleep(timeout)
    finally:
        zc.close()
    return found


__all__ = [
    "MDNS_SERVICE",
    "Peer",
    "PeerRegistry",
    "discover_mdns",
    "mdns_available",
    "normalise_url",
    "peer_id",
    "probe",
    "url_from_service",
]
