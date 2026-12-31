"""Discovery facts: advertised endpoints and the server application description."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class EndpointInfo:
    """One endpoint the server advertises.

    ``certificate_sha256`` is the fingerprint of the certificate *that endpoint*
    presented during discovery; it is evidence for the approval dialog, never an
    approval by itself. ``certificate_der`` keeps the bytes behind that fingerprint so
    the operator can be shown what they are asked to approve; it is never written into
    a document (``to_dict`` carries the fingerprint only).
    """

    endpoint_url: str
    security_policy_uri: str
    security_policy_label: str
    security_mode: str
    security_level: int = 0
    user_token_types: list[str] = field(default_factory=list)
    certificate_sha256: str = ""
    certificate_der: bytes = field(default=b"", repr=False)

    @property
    def is_secure(self) -> bool:
        return self.security_mode not in ("None", "Invalid")

    def label(self) -> str:
        return f"{self.security_policy_label} / {self.security_mode}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "endpoint_url": self.endpoint_url,
            "security_policy_uri": self.security_policy_uri,
            "security_policy_label": self.security_policy_label,
            "security_mode": self.security_mode,
            "security_level": self.security_level,
            "user_token_types": list(self.user_token_types),
            "certificate_sha256": self.certificate_sha256,
        }


@dataclass(slots=True)
class ServerApplication:
    """The application description the server returned during discovery."""

    application_name: str = ""
    application_uri: str = ""
    product_uri: str = ""
    application_type: str = ""


@dataclass(slots=True)
class DiscoveryResult:
    """The endpoint list of one URL, as read by the last discovery request."""

    endpoint_url: str
    endpoints: list[EndpointInfo] = field(default_factory=list)
    server_application: ServerApplication = field(default_factory=ServerApplication)

    def secure_endpoints(self) -> list[EndpointInfo]:
        return [endpoint for endpoint in self.endpoints if endpoint.is_secure]

    def to_dict(self) -> dict[str, Any]:
        return {
            "endpoint_url": self.endpoint_url,
            "server_application": {
                "application_name": self.server_application.application_name,
                "application_uri": self.server_application.application_uri,
                "product_uri": self.server_application.product_uri,
                "application_type": self.server_application.application_type,
            },
            "endpoints": [endpoint.to_dict() for endpoint in self.endpoints],
        }
