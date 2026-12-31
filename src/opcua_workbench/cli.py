"""Shared plumbing for the Qt-free headless commands (``opcua-wb-*``).

Every headless command is a thin adapter: it parses its flags, connects through
:class:`~opcua_workbench.opcua.service.WorkbenchService` (the one composition root),
calls the same service method the GUI calls and prints or writes what came back. No
command builds a request of its own, and no command imports Qt.

What is identical in every command lives here: the connection flags, the password read
from an environment variable or a terminal (never from argv), the certificate approval
through the trust store, the progress printer on stderr, the exit codes and the small
versioned summary document ``--json`` prints.

Exit codes: ``0`` success, ``1`` the request was made and failed (a refusal, a broken
transfer; ``opcua-wb-compare`` uses ``1`` for "differences found"), ``2`` the input or
the approval was refused before anything was sent, ``130`` interrupted.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import logging
import os
import sys
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import __version__, operator_text
from .config import (
    SECURITY_MODES,
    AppSettings,
    ConnectionSettings,
    TrustStore,
    normalize_fingerprint,
)
from .errors import ConfigurationError, SecurityError, WorkbenchError
from .logging_setup import redaction_filter, register_secret
from .models import WriteAuthority
from .opcua import security
from .opcua.client_factory import fingerprint_of
from .opcua.security import select_endpoint
from .opcua.service import WorkbenchService

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_INTERRUPTED = 130

#: Environment variables read when ``--password-env`` / ``--key-password-env`` is not given.
PASSWORD_ENV = "OPCUA_WB_PASSWORD"
KEY_PASSWORD_ENV = "OPCUA_WB_KEY_PASSWORD"

SUMMARY_FORMAT = "opcua-workbench-cli"
SUMMARY_VERSION = 1


class CliError(Exception):
    """A problem the operator can fix; printed without a traceback."""


# ---------------------------------------------------------------------------
# Arguments
# ---------------------------------------------------------------------------


_logger = logging.getLogger(__name__)


def add_version_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")


def add_connection_arguments(parser: argparse.ArgumentParser, *, required: bool = True) -> None:
    """Add the shared endpoint, security and identity flags."""
    connection = parser.add_argument_group("connection")
    connection.add_argument(
        "--endpoint",
        required=required,
        metavar="URL",
        help="OPC UA endpoint URL, for example opc.tcp://192.168.0.10:4840",
    )
    names = ", ".join(label for label, _ in security.known_policies())
    connection.add_argument(
        "--policy",
        metavar="POLICY",
        help=f"security policy name or URI (default: None). Names: {names}",
    )
    connection.add_argument(
        "--mode",
        choices=SECURITY_MODES,
        default="None",
        help="message security mode (default: None)",
    )
    connection.add_argument(
        "--server-certificate",
        metavar="FILE",
        help=(
            "approved server certificate (.der or .pem); its SHA-256 must equal the one the "
            "endpoint advertises"
        ),
    )
    connection.add_argument(
        "--trust-store",
        metavar="FILE",
        help="trust store file to use instead of the application default",
    )
    identity = parser.add_argument_group("identity and certificates")
    identity.add_argument("--user", metavar="NAME", help="user name for user-name authentication")
    identity.add_argument(
        "--password-env",
        metavar="VAR",
        help=(
            f"environment variable holding the password (default: {PASSWORD_ENV}, else an "
            "interactive prompt)"
        ),
    )
    identity.add_argument(
        "--client-certificate", metavar="FILE", help="client certificate (.der or .pem)"
    )
    identity.add_argument("--client-key", metavar="FILE", help="client private key (.pem)")
    identity.add_argument(
        "--key-password-env",
        metavar="VAR",
        help=f"environment variable holding the private-key password (default: {KEY_PASSWORD_ENV})",
    )
    identity.add_argument(
        "--certificate-identity",
        action="store_true",
        help="authenticate with the client certificate instead of anonymously",
    )
    limits = parser.add_argument_group("timeouts")
    limits.add_argument(
        "--timeout", type=float, default=10.0, metavar="S", help="request timeout in seconds"
    )
    limits.add_argument(
        "--connect-timeout",
        type=float,
        default=10.0,
        metavar="S",
        help="connect timeout in seconds",
    )


def add_guard_argument(parser: argparse.ArgumentParser) -> None:
    """Add the one flag that authorises a device-changing command."""
    guard = parser.add_argument_group("guarded operation")
    guard.add_argument(
        "--confirm",
        action="store_true",
        help=(
            "send this one operation once; a device-changing command also needs "
            f'"{operator_text.GUARDED_SETTING_NAME}" enabled in the application settings'
        ),
    )


def require_guard(args: argparse.Namespace) -> WriteAuthority:
    """Refuse a send unless ``--confirm`` was given and the master enable is on.

    The two layers are the same as in the GUI: the machine-local master enable
    (``AppSettings.guarded_operations_enabled``, off by default) and this command's own
    confirmation (``--confirm``). Nothing is sent when either is missing, and the
    refusal names what is missing.
    """
    missing: list[str] = []
    if not bool(getattr(args, "confirm", False)):
        missing.append("--confirm")
    try:
        settings = AppSettings.load()
    except ConfigurationError as exc:
        raise CliError(f"The application settings could not be read: {exc}") from exc
    if not settings.guarded_operations_enabled:
        missing.append(f'"{operator_text.GUARDED_SETTING_NAME}" in Settings')
    if missing:
        raise CliError(
            "A device-changing command needs " + " and ".join(missing) + "; nothing was sent."
        )
    return WriteAuthority("cli:--confirm", str(getattr(args, "endpoint", "") or "opcua-wb"))


def add_output_arguments(parser: argparse.ArgumentParser) -> None:
    """Add the shared quiet/verbose flags."""
    output = parser.add_argument_group("output")
    output.add_argument("--quiet", action="store_true", help="no progress lines on stderr")
    output.add_argument("--verbose", "-v", action="store_true", help="debug logging on stderr")


# ---------------------------------------------------------------------------
# Settings, secrets and certificate approval
# ---------------------------------------------------------------------------


def read_secret(env_name: str | None, default_env: str, prompt: str) -> str:
    """Read a password from an environment variable or an interactive terminal.

    A command-line argument is deliberately not accepted: process argv is visible to
    other users on the same machine.
    """
    name = env_name or default_env
    value = os.environ.get(name)
    if value:
        # Registered with the eager redactor before it reaches anything that can log.
        register_secret(value)
        return value
    if env_name:
        raise CliError(f"Environment variable {name} is not set (or empty).")
    if sys.stdin.isatty():
        secret = getpass.getpass(prompt)
        if secret:
            register_secret(secret)
            return secret
        raise CliError("No password was entered.")
    raise CliError(
        f"No password available: set {name} or run the command in an interactive terminal."
    )


def settings_from_args(args: argparse.Namespace) -> ConnectionSettings:
    """Build the connection settings from the flags; validated, without the certificate."""
    try:
        policy = security.policy_uri_from_label(args.policy)
    except SecurityError as exc:
        raise CliError(str(exc)) from exc
    settings = ConnectionSettings(
        endpoint_url=args.endpoint,
        security_policy_uri=policy,
        security_mode=args.mode,
        connect_timeout=float(args.connect_timeout),
        request_timeout=float(args.timeout),
        # A one-shot command must not silently retry a dropped link into the void.
        auto_reconnect=False,
    )
    if bool(args.client_certificate) != bool(args.client_key):
        raise CliError("--client-certificate and --client-key must be given together.")
    if args.client_certificate:
        settings.client_certificate_path = args.client_certificate
        settings.client_private_key_path = args.client_key
    if args.key_password_env:
        settings.private_key_password = read_secret(
            args.key_password_env, KEY_PASSWORD_ENV, "Private key password: "
        )
    if args.user and args.certificate_identity:
        raise CliError("--user and --certificate-identity are mutually exclusive.")
    if args.user:
        settings.auth_mode = "username"
        settings.username = args.user
        settings.password = read_secret(
            args.password_env, PASSWORD_ENV, f"Password for {args.user}: "
        )
    elif args.certificate_identity:
        settings.auth_mode = "certificate"
        settings.use_certificate_identity = True
    problems = settings.validate(require_server_certificate=False)
    if problems:
        raise CliError(" ".join(problems))
    return settings


def _der_from_certificate_bytes(data: bytes, source: str) -> bytes:
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives.serialization import Encoding
    except ImportError as exc:  # pragma: no cover - cryptography is a runtime dependency
        raise CliError("Reading certificate files needs the 'cryptography' package.") from exc
    try:
        certificate = (
            x509.load_pem_x509_certificate(data)
            if b"-----BEGIN CERTIFICATE-----" in data
            else x509.load_der_x509_certificate(data)
        )
    except Exception as exc:
        raise CliError(f"{source} is not a certificate this client can read ({exc}).") from exc
    return certificate.public_bytes(Encoding.DER)


def read_certificate_der(path: Path) -> bytes:
    """The DER bytes of a PEM or DER certificate file."""
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise CliError(f"{path} could not be read: {exc}") from exc
    return _der_from_certificate_bytes(data, str(path))


def approved_server_certificate(
    args: argparse.Namespace, advertised: str, store: TrustStore
) -> bytes:
    """The approved DER bytes for this endpoint, or a refusal naming what to do.

    Approval is one decision: the file named by ``--server-certificate`` (its SHA-256
    must equal the advertised fingerprint) or an entry of the trust store. There is no
    trust-on-first-use — an advertised certificate is never accepted because it was
    seen, and a CA anchor never authorises a connection.
    """
    wanted = normalize_fingerprint(advertised)
    if args.server_certificate:
        der = read_certificate_der(Path(args.server_certificate))
        fingerprint = fingerprint_of(der)
        if wanted and fingerprint != wanted:
            raise CliError(
                f"{args.server_certificate} is not the certificate this endpoint advertises "
                f"(advertised {wanted}, file {fingerprint})."
            )
        return der
    if wanted and store.is_trusted(wanted):
        entry = next(
            (item for item in store.entries.values() if item.fingerprint == wanted), None
        )
        if entry is not None and entry.pem:
            return _der_from_certificate_bytes(entry.pem.encode("utf-8"), str(store.path))
        raise CliError(
            f"The trust store approves {wanted} but keeps no certificate text for it; pass "
            "--server-certificate FILE with the approved certificate."
        )
    raise CliError(
        "The server certificate has not been approved. "
        f"Advertised SHA-256: {wanted or 'not advertised'}. "
        "Pass --server-certificate FILE with the approved certificate, or approve it on the "
        f"workbench Sessions page, which stores it in {store.path}. This client never accepts a "
        "certificate just because it was seen."
    )


# ---------------------------------------------------------------------------
# Connecting
# ---------------------------------------------------------------------------


async def connect(args: argparse.Namespace) -> tuple[WorkbenchService, TrustStore]:
    """Discover, resolve the approved certificate (secure endpoints) and connect once.

    The caller owns the service and must ``await service.shutdown()``; use
    :func:`run_with_service` unless the command needs the service for a different
    lifetime.
    """
    settings = settings_from_args(args)
    store = TrustStore(args.trust_store)
    service = WorkbenchService(trust_store=store)
    try:
        discovery = await service.discover(settings.endpoint_url)
        endpoint = select_endpoint(
            discovery.endpoints,
            policy_uri=settings.security_policy_uri,
            mode=settings.security_mode,
        )
        if settings.is_secure:
            settings.server_certificate_der = approved_server_certificate(
                args, endpoint.certificate_sha256, store
            )
        await service.connect(settings)
    except BaseException:
        await service.shutdown()
        raise
    return service, store


async def run_with_service(
    args: argparse.Namespace,
    work: Callable[[WorkbenchService], Coroutine[Any, Any, int]],
) -> int:
    """Connect once, run ``work`` and always release the session afterwards."""
    service, _store = await connect(args)
    try:
        return await work(service)
    finally:
        await service.shutdown()


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------


def configure_logging(args: argparse.Namespace) -> None:
    """Debug logging on stderr with ``--verbose``; warnings otherwise.

    The stderr handler carries the same eager redaction the GUI log bus uses: a
    password a command read is registered before anything can log it, so a log line
    that mentions it loses it.
    """
    level = logging.DEBUG if getattr(args, "verbose", False) else logging.WARNING
    root = logging.getLogger()
    root.setLevel(level)
    if not root.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(logging.Formatter("%(levelname)-8s %(name)s: %(message)s"))
        handler.addFilter(redaction_filter())
        root.addHandler(handler)


class ProgressPrinter:
    """Throttled progress on stderr; stdout stays parseable.

    Progress is diagnostic output, never the result: it goes to stderr so a caller
    can read the result from stdout.
    """

    STEP = 500

    def __init__(self, *, quiet: bool = False, stream: Any = None) -> None:
        self._quiet = quiet
        self._stream = stream if stream is not None else sys.stderr
        self._phase = ""
        self._nodes = 0

    def __call__(self, update: Any) -> None:
        if self._quiet:
            return
        phase = str(getattr(update, "phase", "") or "")
        nodes = int(getattr(update, "nodes", 0) or 0)
        if phase != self._phase:
            self._phase = phase
            message = str(getattr(update, "message", "") or "working")
            print(f"[{phase}] {message}", file=self._stream, flush=True)
            self._nodes = nodes
            return
        if nodes - self._nodes >= self.STEP:
            self._nodes = nodes
            print(f"[{phase}] {nodes} node(s)", file=self._stream, flush=True)

    def note(self, message: str) -> None:
        if not self._quiet:
            print(message, file=self._stream, flush=True)


def summary_document(command: str, **fields: Any) -> dict[str, Any]:
    """The small versioned document ``--json`` prints for every command."""
    return {
        "format": SUMMARY_FORMAT,
        "version": SUMMARY_VERSION,
        "command": command,
        **fields,
    }


def print_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False))


def default_output_path(endpoint: str, suffix: str) -> Path:
    """``opc.tcp://host:port`` -> ``host-port<suffix>`` in the working directory."""
    url = endpoint.strip()
    parts = urlsplit(url if "://" in url else "opc.tcp://" + url)
    host = (parts.hostname or "server").replace(":", "-")
    return Path(f"{host}-{parts.port or 4840}{suffix}")


# ---------------------------------------------------------------------------
# Running a command
# ---------------------------------------------------------------------------


def run_command(
    parser: argparse.ArgumentParser,
    run: Callable[[argparse.Namespace], Coroutine[Any, Any, int]],
    argv: list[str] | None = None,
) -> int:
    """Parse the flags, run the command's coroutine and map the outcome to an exit code."""
    args = parser.parse_args(argv)
    configure_logging(args)
    try:
        return asyncio.run(run(args))
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return EXIT_INTERRUPTED
    except CliError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except (ConfigurationError, SecurityError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except WorkbenchError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FAILED
    except Exception as exc:  # a fault this build did not name is still a failed run
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        _logger.debug("The command failed", exc_info=True)
        return EXIT_FAILED


__all__ = [
    "EXIT_FAILED",
    "EXIT_INTERRUPTED",
    "EXIT_OK",
    "EXIT_USAGE",
    "KEY_PASSWORD_ENV",
    "PASSWORD_ENV",
    "SUMMARY_FORMAT",
    "SUMMARY_VERSION",
    "CliError",
    "ProgressPrinter",
    "add_connection_arguments",
    "add_guard_argument",
    "add_output_arguments",
    "add_version_argument",
    "approved_server_certificate",
    "configure_logging",
    "connect",
    "default_output_path",
    "print_json",
    "read_certificate_der",
    "read_secret",
    "require_guard",
    "run_command",
    "run_with_service",
    "settings_from_args",
    "summary_document",
]
