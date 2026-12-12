"""Server status and operation-limit facts.

Every field carries the status of the read that produced it. A standard node the
server answers with a Null value is recorded as "not stated", never as zero or
false.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .common import isoformat, utc_now


@dataclass(slots=True)
class BuildInfo:
    """The server's BuildInfo object, as far as it was readable."""

    product_uri: str = ""
    manufacturer_name: str = ""
    software_version: str = ""
    build_number: str = ""
    build_date: datetime | None = None

    def label(self) -> str:
        parts = [item for item in (self.manufacturer_name, self.product_uri) if item]
        version = " ".join(item for item in (self.software_version, self.build_number) if item)
        if version:
            parts.append(version)
        return " · ".join(parts)


@dataclass(slots=True)
class OperationLimit:
    """One OperationLimits value; ``value`` is None when the server did not state it."""

    name: str
    value: int | None
    status: str = "Good"

    def text(self) -> str:
        return "not stated" if self.value is None else str(self.value)


@dataclass(slots=True)
class ServerStatusSnapshot:
    """One read of ServerStatus, BuildInfo and OperationLimits."""

    endpoint_url: str = ""
    state: str = "Unknown"
    state_status: str = "Good"
    current_time: datetime | None = None
    start_time: datetime | None = None
    service_level: int | None = None
    auditing: bool | None = None
    seconds_till_shutdown: int | None = None
    shutdown_reason: str = ""
    build_info: BuildInfo = field(default_factory=BuildInfo)
    namespace_count: int = 0
    server_array_count: int = 0
    operation_limits: list[OperationLimit] = field(default_factory=list)
    #: field name -> why it is not a fact (StatusCode or "not stated by the server").
    unavailable: dict[str, str] = field(default_factory=dict)
    read_at: datetime = field(default_factory=utc_now)

    def summary_text(self) -> str:
        parts = [f"Server {self.state}"]
        if self.state_status != "Good":
            parts.append(f"(state read returned {self.state_status})")
        build = self.build_info.label()
        if build:
            parts.append(build)
        if self.service_level is not None:
            parts.append(f"service level {self.service_level}")
        parts.append(f"{self.namespace_count} namespace(s)")
        stated = sum(1 for limit in self.operation_limits if limit.value is not None)
        parts.append(f"{stated} of {len(self.operation_limits)} operation limit(s) stated")
        if self.unavailable:
            parts.append(f"{len(self.unavailable)} fact(s) not stated")
        return "; ".join(parts)

    def to_export_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "state_status": self.state_status,
            "current_time": isoformat(self.current_time),
            "start_time": isoformat(self.start_time),
            "service_level": self.service_level,
            "auditing": self.auditing,
            "seconds_till_shutdown": self.seconds_till_shutdown,
            "shutdown_reason": self.shutdown_reason,
            "build_info": {
                "product_uri": self.build_info.product_uri,
                "manufacturer_name": self.build_info.manufacturer_name,
                "software_version": self.build_info.software_version,
                "build_number": self.build_info.build_number,
                "build_date": isoformat(self.build_info.build_date),
            },
            "namespace_count": self.namespace_count,
            "server_array_count": self.server_array_count,
            "operation_limits": [
                {"name": limit.name, "value": limit.value, "status": limit.status}
                for limit in self.operation_limits
            ],
            "unavailable": dict(self.unavailable),
        }
