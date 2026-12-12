"""Portable project document.

A project records *intent*: which sessions to offer, where to start browsing and
which page was open. It never records geometry, subscriptions or credentials, and
loading it performs no device activity.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import assert_no_secrets, read_json_document
from .defaults import DEFAULT_ENDPOINT_URL
from .errors import ConfigurationError, ProjectError

PROJECT_FORMAT = "opcua-workbench-project"
PROJECT_VERSION = 1
DEFAULT_START_NODE_ID = "i=85"
DEFAULT_PAGE = "sessions"


@dataclass(slots=True)
class ProjectSession:
    """One session entry of a project."""

    name: str
    endpoint_url: str = DEFAULT_ENDPOINT_URL
    security_policy_uri: str = ""
    security_mode: str = "None"
    auth_mode: str = "anonymous"
    start_node_id: str = DEFAULT_START_NODE_ID
    active_page: str = DEFAULT_PAGE

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "endpoint_url": self.endpoint_url,
            "security_policy_uri": self.security_policy_uri,
            "security_mode": self.security_mode,
            "auth_mode": self.auth_mode,
            "start_node_id": self.start_node_id,
            "active_page": self.active_page,
        }

    @classmethod
    def from_dict(cls, data: Any) -> ProjectSession:
        if not isinstance(data, dict):
            raise ProjectError("A project session entry is not an object.")
        return cls(
            name=str(data.get("name") or "session"),
            endpoint_url=str(data.get("endpoint_url") or DEFAULT_ENDPOINT_URL),
            security_policy_uri=str(data.get("security_policy_uri") or ""),
            security_mode=str(data.get("security_mode") or "None"),
            auth_mode=str(data.get("auth_mode") or "anonymous"),
            start_node_id=str(data.get("start_node_id") or DEFAULT_START_NODE_ID),
            active_page=str(data.get("active_page") or DEFAULT_PAGE),
        )


@dataclass(slots=True)
class ProjectDocument:
    """A portable project file."""

    sessions: list[ProjectSession] = field(default_factory=list)
    active_session: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": PROJECT_FORMAT,
            "version": PROJECT_VERSION,
            "note": "No credentials and no window geometry; layout is machine-local.",
            "active_session": self.active_session,
            "sessions": [session.to_dict() for session in self.sessions],
        }

    def problems(self) -> list[str]:
        found: list[str] = []
        if not self.sessions:
            found.append("The project contains no sessions.")
        for index, session in enumerate(self.sessions):
            if not session.endpoint_url.strip():
                found.append(f"Session {index + 1} has no endpoint URL.")
        if not 0 <= self.active_session < max(len(self.sessions), 1):
            found.append("The active session index points outside the session list.")
        return found

    @classmethod
    def from_dict(cls, data: Any) -> ProjectDocument:
        if not isinstance(data, dict):
            raise ProjectError("A project file must contain a JSON object.")
        if data.get("format") != PROJECT_FORMAT:
            raise ProjectError(
                f"This is not an OPC UA Workbench project (format {data.get('format')!r})."
            )
        try:
            version = int(data.get("version", PROJECT_VERSION))
        except (TypeError, ValueError) as exc:
            raise ProjectError("The project's version is not a number.") from exc
        if version > PROJECT_VERSION:
            raise ProjectError(
                f"The project was written by a newer build (version {version}, this build reads "
                f"{PROJECT_VERSION})."
            )
        sessions = [ProjectSession.from_dict(item) for item in data.get("sessions", [])]
        try:
            active = int(data.get("active_session", 0))
        except (TypeError, ValueError) as exc:
            raise ProjectError("The project's active session index is not a number.") from exc
        return cls(sessions=sessions, active_session=active)

    def save(self, path: Path | str) -> None:
        target = Path(path)
        assert_no_secrets(self.to_dict(), context=str(target))
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + ".tmp")
        temporary.write_text(json.dumps(self.to_dict(), indent=2, sort_keys=True), encoding="utf-8")
        temporary.replace(target)

    @classmethod
    def load(cls, path: Path | str) -> ProjectDocument:
        target = Path(path)
        document = read_json_document(target)
        if document is None:
            raise ProjectError(f"{target} could not be read as a project file.")
        project = cls.from_dict(document)
        try:
            assert_no_secrets(document, context=str(target))
        except ConfigurationError as exc:
            raise ProjectError(str(exc)) from exc
        return project


__all__ = [
    "DEFAULT_PAGE",
    "DEFAULT_START_NODE_ID",
    "PROJECT_FORMAT",
    "PROJECT_VERSION",
    "ProjectDocument",
    "ProjectSession",
]
