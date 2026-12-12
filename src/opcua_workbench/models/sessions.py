"""Session facts: what one open connection is, and its lifecycle state."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

from .common import isoformat, utc_now


class SessionState(StrEnum):
    """The lifecycle the GUI may display.

    ``CLOSED`` is the absence of a session, not a failure; ``or`` errors are
    reported through :attr:`SessionEvent.detail`.
    """

    CLOSED = "closed"
    DISCOVERING = "discovering"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    DISCONNECTING = "disconnecting"


@dataclass(slots=True)
class ConnectionInfo:
    """Facts about a connected session, all read from the server or the request."""

    endpoint_url: str
    security_policy_label: str = "None"
    security_mode: str = "None"
    auth_mode: str = "anonymous"
    application_uri: str = ""
    server_application_name: str = ""
    server_product_uri: str = ""
    namespace_count: int = 0
    connected_at: datetime = field(default_factory=utc_now)

    def headline(self) -> str:
        server = self.server_application_name or "server"
        return f"{server} at {self.endpoint_url} · {self.security_policy_label}/{self.security_mode} · {self.auth_mode}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "endpoint_url": self.endpoint_url,
            "security_policy_label": self.security_policy_label,
            "security_mode": self.security_mode,
            "auth_mode": self.auth_mode,
            "application_uri": self.application_uri,
            "server_application_name": self.server_application_name,
            "server_product_uri": self.server_product_uri,
            "namespace_count": self.namespace_count,
            "connected_at": isoformat(self.connected_at),
        }
