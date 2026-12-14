"""Machine-local application state: settings, connection settings and the trust store.

Nothing here touches the network or Qt. Two rules are deliberate and tested:

* passwords live only in :class:`ConnectionSettings` (``repr=False``) and are never
  written to disk;
* the trust store authorises a connection from ``entries`` only — anchors and CRLs
  are evidence, never an authorisation.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from . import defaults
from .errors import ConfigurationError
from .models import isoformat, utc_now

_logger = logging.getLogger(__name__)

SETTINGS_VERSION = 2
TRUST_STORE_VERSION = 1
PROFILE_VERSION = 1

SETTINGS_FORMAT = "opcua-workbench-settings"
TRUST_STORE_FORMAT = "opcua-workbench-trust"

NONE_POLICY_URI = "http://opcfoundation.org/UA/SecurityPolicy#None"
SECURITY_MODES = ("None", "Sign", "SignAndEncrypt")
AUTH_MODES = ("anonymous", "username", "certificate")

#: Keys that must never appear in a persisted document.
SECRET_KEYS = frozenset(
    {
        "password",
        "private_key_password",
        "key_password",
        "passphrase",
        "secret",
        "token",
        "credentials",
    }
)


def config_dir() -> Path:
    """Per-user configuration directory (not created here)."""
    override = os.environ.get("OPCUA_WORKBENCH_CONFIG_DIR", "").strip()
    if override:
        base = Path(override)
    elif os.name == "nt":
        base = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config")))
    return base / "opcua-workbench"


def normalize_fingerprint(value: str) -> str:
    """Lower-case hex, no separators."""
    return "".join(char for char in str(value or "").lower() if char in "0123456789abcdef")


def _secret_keys_in(data: Any) -> list[str]:
    found: list[str] = []
    if isinstance(data, dict):
        for key, value in data.items():
            if isinstance(key, str) and key.lower() in SECRET_KEYS:
                found.append(key)
            found.extend(_secret_keys_in(value))
    elif isinstance(data, (list, tuple)):
        for item in data:
            found.extend(_secret_keys_in(item))
    return found


def assert_no_secrets(data: Any, *, context: str) -> None:
    """Refuse to persist a document that names a secret field."""
    keys = sorted(set(_secret_keys_in(data)))
    if keys:
        raise ConfigurationError(
            f"Refusing to write {context}: it contains secret field(s) {', '.join(keys)}. "
            "Passwords and private-key passwords are kept in memory only."
        )


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    assert_no_secrets(payload, context=str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(path)


def read_json_document(path: Path) -> dict[str, Any] | None:
    """Read a JSON object, returning ``None`` for a missing or unreadable file."""
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        _logger.warning("Could not read %s: %s", path, exc)
        return None
    try:
        data = json.loads(raw)
    except ValueError as exc:
        _logger.warning("%s is not valid JSON (%s); using defaults", path, exc)
        return None
    if not isinstance(data, dict):
        _logger.warning("%s does not hold a JSON object; using defaults", path)
        return None
    return data


def refuse_newer_version(document: dict[str, Any], *, expected: int, what: str, path: Path) -> int:
    """Refuse a document written by a newer build; return its version otherwise."""
    try:
        version = int(document.get("version", expected))
    except (TypeError, ValueError) as exc:
        raise ConfigurationError(f"{what} {path} has a non-numeric version.") from exc
    if version > expected:
        raise ConfigurationError(
            f"{what} {path} was written by a newer build (version {version}, this build reads {expected})."
        )
    return version


def _refuse_newer(document: dict[str, Any], *, expected: int, what: str, path: Path) -> int:
    return refuse_newer_version(document, expected=expected, what=what, path=path)


def _number(value: Any, fallback: float) -> float:
    """A numeric setting as a float; junk falls back to the documented default."""
    if isinstance(value, bool) or value is None:
        return float(fallback)
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(fallback)


# ---------------------------------------------------------------------------
# Trust store
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class TrustedCertificate:
    """One approved certificate."""

    fingerprint: str
    subject: str = ""
    approved_at: datetime = field(default_factory=utc_now)
    pem: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "fingerprint": self.fingerprint,
            "subject": self.subject,
            "approved_at": isoformat(self.approved_at),
            "pem": self.pem,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TrustedCertificate:
        fingerprint = normalize_fingerprint(str(data.get("fingerprint", "")))
        if not fingerprint:
            raise ConfigurationError("A trusted certificate entry has no fingerprint.")
        approved = data.get("approved_at")
        try:
            approved_at = datetime.fromisoformat(str(approved)) if approved else utc_now()
        except ValueError:
            approved_at = utc_now()
        return cls(
            fingerprint=fingerprint,
            subject=str(data.get("subject", "")),
            approved_at=approved_at,
            pem=str(data.get("pem", "")),
        )


class TrustStore:
    """Approved server certificates (``entries``) plus CA anchors and CRLs."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path is not None else config_dir() / "trust.json"
        self.entries: dict[str, TrustedCertificate] = {}
        self.anchors: dict[str, TrustedCertificate] = {}
        self.crls: dict[str, str] = {}
        self.reload()

    # -- persistence ------------------------------------------------------
    def reload(self) -> None:
        self.entries.clear()
        self.anchors.clear()
        self.crls.clear()
        document = read_json_document(self.path)
        if document is None:
            return
        if document.get("format") not in (None, TRUST_STORE_FORMAT):
            raise ConfigurationError(f"{self.path} is not a trust store of this application.")
        _refuse_newer(document, expected=TRUST_STORE_VERSION, what="Trust store", path=self.path)
        for item in document.get("entries", []):
            if isinstance(item, dict):
                entry = TrustedCertificate.from_dict(item)
                self.entries[entry.fingerprint] = entry
        for item in document.get("anchors", []):
            if isinstance(item, dict):
                anchor = TrustedCertificate.from_dict(item)
                self.anchors[anchor.fingerprint] = anchor
        for item in document.get("crls", []):
            if isinstance(item, dict) and item.get("fingerprint"):
                self.crls[str(item["fingerprint"])] = str(item.get("pem", ""))

    def save(self) -> None:
        payload = {
            "format": TRUST_STORE_FORMAT,
            "version": TRUST_STORE_VERSION,
            "note": "Only 'entries' authorise a connection; anchors and CRLs are evidence.",
            "entries": [entry.to_dict() for entry in self.entries.values()],
            "anchors": [anchor.to_dict() for anchor in self.anchors.values()],
            "crls": [{"fingerprint": key, "pem": value} for key, value in self.crls.items()],
        }
        _write_json_atomic(self.path, payload)

    # -- decisions --------------------------------------------------------
    def is_trusted(self, fingerprint: str) -> bool:
        return normalize_fingerprint(fingerprint) in self.entries

    def add(self, fingerprint: str, subject: str = "", pem: str = "") -> TrustedCertificate:
        entry = TrustedCertificate(
            fingerprint=normalize_fingerprint(fingerprint), subject=subject, pem=pem
        )
        if not entry.fingerprint:
            raise ConfigurationError("An approved certificate needs a SHA-256 fingerprint.")
        self.entries[entry.fingerprint] = entry
        self.save()
        return entry

    def add_anchor(self, fingerprint: str, subject: str = "", pem: str = "") -> None:
        anchor = TrustedCertificate(
            fingerprint=normalize_fingerprint(fingerprint), subject=subject, pem=pem
        )
        if not anchor.fingerprint:
            raise ConfigurationError("A CA anchor needs a SHA-256 fingerprint.")
        self.anchors[anchor.fingerprint] = anchor
        self.save()

    def add_crl(self, issuer_fingerprint: str, pem: str) -> None:
        self.crls[normalize_fingerprint(issuer_fingerprint)] = pem
        self.save()

    def remove(self, fingerprint: str) -> bool:
        removed = self.entries.pop(normalize_fingerprint(fingerprint), None) is not None
        if removed:
            self.save()
        return removed

    def summary(self) -> str:
        return (
            f"{len(self.entries)} approved certificate(s), "
            f"{len(self.anchors)} CA anchor(s), {len(self.crls)} CRL(s) in {self.path}"
        )


# ---------------------------------------------------------------------------
# Connection settings (may hold secrets, never persisted)
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class ConnectionSettings:
    """One connection attempt.

    ``password`` and ``private_key_password`` are ``repr=False`` so logging a
    settings object cannot leak them.
    """

    endpoint_url: str = defaults.DEFAULT_ENDPOINT_URL
    security_policy_uri: str = NONE_POLICY_URI
    security_mode: str = "None"
    auth_mode: str = "anonymous"
    username: str | None = None
    password: str | None = field(default=None, repr=False)
    client_certificate_path: str | None = None
    client_private_key_path: str | None = None
    private_key_password: str | None = field(default=None, repr=False)
    use_certificate_identity: bool = False
    connect_timeout: float = defaults.DEFAULT_CONNECT_TIMEOUT_S
    request_timeout: float = defaults.DEFAULT_REQUEST_TIMEOUT_S
    session_timeout_ms: int = defaults.DEFAULT_SESSION_TIMEOUT_MS
    secure_channel_timeout_ms: int = defaults.DEFAULT_SECURE_CHANNEL_TIMEOUT_MS
    application_uri: str | None = None
    auto_reconnect: bool = True
    #: DER bytes of the server certificate the operator approved (secure modes).
    server_certificate_der: bytes | None = field(default=None, repr=False)

    @property
    def is_secure(self) -> bool:
        return self.security_mode not in ("None", "Invalid") and self.security_policy_uri != NONE_POLICY_URI

    def validate(
        self,
        *,
        require_server_certificate: bool = True,
        require_client_credentials: bool = True,
    ) -> list[str]:
        """Return explained problems; an empty list means the attempt may proceed.

        ``require_server_certificate=False`` is used before discovery, when the
        certificate to approve is not known yet.
        """
        problems: list[str] = []
        if not self.endpoint_url.strip():
            problems.append("An endpoint URL is required, for example opc.tcp://192.168.0.10:4840.")
        elif not self.endpoint_url.strip().lower().startswith(("opc.tcp://", "opc.https://", "https://")):
            problems.append("The endpoint URL must start with opc.tcp:// (or opc.https://).")
        if self.security_mode not in SECURITY_MODES:
            problems.append(f"Security mode {self.security_mode!r} is not one of {', '.join(SECURITY_MODES)}.")
        if self.auth_mode not in AUTH_MODES:
            problems.append(f"Identity {self.auth_mode!r} is not one of {', '.join(AUTH_MODES)}.")
        if self.is_secure and require_server_certificate and self.server_certificate_der is None:
            problems.append("The server certificate has not been approved for this secure endpoint.")
        if require_client_credentials:
            if self.is_secure or self.auth_mode == "certificate":
                if not self.client_certificate_path:
                    problems.append("A client certificate is required for a secure connection.")
                if not self.client_private_key_path:
                    problems.append("A client private key is required for a secure connection.")
            if self.auth_mode == "username" and (not self.username or not self.password):
                problems.append("Username and password are required for username identity.")
        return problems


# ---------------------------------------------------------------------------
# Portable profile (no secrets)
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class ConnectionProfile:
    """A saved connection profile: everything except credentials."""

    name: str
    endpoint_url: str
    security_policy_uri: str = NONE_POLICY_URI
    security_mode: str = "None"
    auth_mode: str = "anonymous"
    username: str | None = None
    client_certificate_path: str | None = None
    client_private_key_path: str | None = None
    use_certificate_identity: bool = False
    auto_reconnect: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "endpoint_url": self.endpoint_url,
            "security_policy_uri": self.security_policy_uri,
            "security_mode": self.security_mode,
            "auth_mode": self.auth_mode,
            "username": self.username,
            "client_certificate_path": self.client_certificate_path,
            "client_private_key_path": self.client_private_key_path,
            "use_certificate_identity": self.use_certificate_identity,
            "auto_reconnect": self.auto_reconnect,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ConnectionProfile:
        name = str(data.get("name") or "").strip()
        if not name:
            raise ConfigurationError("A saved connection profile needs a name.")
        return cls(
            name=name,
            endpoint_url=str(data.get("endpoint_url") or defaults.DEFAULT_ENDPOINT_URL),
            security_policy_uri=str(data.get("security_policy_uri") or NONE_POLICY_URI),
            security_mode=str(data.get("security_mode") or "None"),
            auth_mode=str(data.get("auth_mode") or "anonymous"),
            username=data.get("username") or None,
            client_certificate_path=data.get("client_certificate_path") or None,
            client_private_key_path=data.get("client_private_key_path") or None,
            use_certificate_identity=bool(data.get("use_certificate_identity", False)),
            auto_reconnect=bool(data.get("auto_reconnect", True)),
        )

    def to_settings(self) -> ConnectionSettings:
        """The only profile → runtime mapping; never re-list the fields elsewhere."""
        return ConnectionSettings(
            endpoint_url=self.endpoint_url,
            security_policy_uri=self.security_policy_uri,
            security_mode=self.security_mode,
            auth_mode=self.auth_mode,
            username=self.username,
            client_certificate_path=self.client_certificate_path,
            client_private_key_path=self.client_private_key_path,
            use_certificate_identity=self.use_certificate_identity,
            auto_reconnect=self.auto_reconnect,
        )


# ---------------------------------------------------------------------------
# Application settings
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class AppSettings:
    """Persisted machine-local application state."""

    last_endpoint: str = defaults.DEFAULT_ENDPOINT_URL
    log_level: str = "INFO"
    theme: str = defaults.DEFAULT_THEME
    active_activity: str = "sessions"
    auto_reconnect: bool = True
    last_layout: str = defaults.DEFAULT_LAYOUT_NAME
    last_project_path: str | None = None
    guarded_operations_enabled: bool = False
    recording_retention_enabled: bool = False
    recording_retention_days: float = defaults.RECORDING_RETENTION_DAYS
    recording_retention_megabytes: int = defaults.RECORDING_RETENTION_MEGABYTES
    recent_endpoints: list[str] = field(default_factory=list)
    profiles: list[ConnectionProfile] = field(default_factory=list)

    @classmethod
    def path(cls) -> Path:
        return config_dir() / "settings.json"

    def remember_endpoint(self, url: str) -> None:
        """Newest first, no duplicates, bounded; selecting one only fills the field."""
        cleaned = (url or "").strip()
        if not cleaned:
            return
        recent = [item for item in self.recent_endpoints if item != cleaned]
        recent.insert(0, cleaned)
        self.recent_endpoints = recent[: defaults.MAX_RECENT_ENDPOINTS]

    @classmethod
    def load(cls, path: Path | str | None = None) -> AppSettings:
        target = Path(path) if path is not None else cls.path()
        document = read_json_document(target)
        if document is None:
            return cls()
        if document.get("format") not in (None, SETTINGS_FORMAT):
            raise ConfigurationError(f"{target} is not a settings file of this application.")
        _refuse_newer(document, expected=SETTINGS_VERSION, what="Settings file", path=target)

        theme = str(document.get("theme") or defaults.DEFAULT_THEME)
        profiles: list[ConnectionProfile] = []
        for item in document.get("profiles", []):
            if isinstance(item, dict):
                try:
                    profiles.append(ConnectionProfile.from_dict(item))
                except ConfigurationError as exc:
                    _logger.warning("Ignoring a malformed saved profile: %s", exc)
        recent = [
            str(item)
            for item in document.get("recent_endpoints", [])
            if isinstance(item, str) and item.strip()
        ]
        return cls(
            last_endpoint=str(document.get("last_endpoint") or defaults.DEFAULT_ENDPOINT_URL),
            log_level=str(document.get("log_level") or "INFO"),
            theme=theme if theme in defaults.THEMES else defaults.DEFAULT_THEME,
            active_activity=str(document.get("active_activity") or "sessions"),
            auto_reconnect=bool(document.get("auto_reconnect", True)),
            last_layout=str(document.get("last_layout") or defaults.DEFAULT_LAYOUT_NAME),
            last_project_path=document.get("last_project_path") or None,
            guarded_operations_enabled=bool(document.get("guarded_operations_enabled", False)),
            recording_retention_enabled=bool(document.get("recording_retention_enabled", False)),
            recording_retention_days=_number(
                document.get("recording_retention_days"), defaults.RECORDING_RETENTION_DAYS
            ),
            recording_retention_megabytes=int(
                _number(
                    document.get("recording_retention_megabytes"),
                    defaults.RECORDING_RETENTION_MEGABYTES,
                )
            ),
            recent_endpoints=recent[: defaults.MAX_RECENT_ENDPOINTS],
            profiles=profiles,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": SETTINGS_FORMAT,
            "version": SETTINGS_VERSION,
            "note": "Connection profiles never contain passwords or private-key passwords.",
            "last_endpoint": self.last_endpoint,
            "log_level": self.log_level,
            "theme": self.theme,
            "active_activity": self.active_activity,
            "auto_reconnect": self.auto_reconnect,
            "last_layout": self.last_layout,
            "last_project_path": self.last_project_path,
            "guarded_operations_enabled": self.guarded_operations_enabled,
            "recording_retention_enabled": self.recording_retention_enabled,
            "recording_retention_days": self.recording_retention_days,
            "recording_retention_megabytes": self.recording_retention_megabytes,
            "recent_endpoints": list(self.recent_endpoints),
            "profiles": [profile.to_dict() for profile in self.profiles],
        }

    def save(self, path: Path | str | None = None) -> None:
        target = Path(path) if path is not None else self.path()
        _write_json_atomic(target, self.to_dict())
