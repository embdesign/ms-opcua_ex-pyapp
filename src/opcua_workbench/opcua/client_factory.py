"""The only module that constructs an ``asyncua.Client``.

Discovery and session setup are separated because discovery is a channel-level
read with no session and no identity. Every client created here is closed again
on every failure path; nothing outside this module may construct a client.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from asyncua import Client, ua
from asyncua.ua.uaerrors import UaStatusCodeError

from ..config import ConnectionSettings
from ..defaults import CLIENT_APPLICATION_NAME
from ..errors import ConnectionFailedError
from ..logging_setup import register_secret
from ..models import ConnectionInfo, DiscoveryResult, EndpointInfo, NamespaceEntry, ServerApplication
from .security import mode_from_name, policy_class, policy_label, select_endpoint
from .ua_names import status_name

_logger = logging.getLogger(__name__)

CLIENT_NAME = CLIENT_APPLICATION_NAME


def normalise_url(endpoint_url: str) -> str:
    url = (endpoint_url or "").strip()
    if not url:
        raise ConnectionFailedError("An endpoint URL is required, for example opc.tcp://192.168.0.10:4840.")
    if "://" not in url:
        url = "opc.tcp://" + url
    return url


def fingerprint_of(der: bytes) -> str:
    return hashlib.sha256(der or b"").hexdigest()


@dataclass(slots=True)
class OpenedSession:
    """Everything assigned after a successful open."""

    client: Client
    connection: ConnectionInfo
    namespaces: list[NamespaceEntry]
    namespace_index: dict[int, str]


async def _log_connection_loss(exc: Exception) -> None:
    _logger.warning("Connection to the OPC UA server was lost: %s", exc)


async def _fetch_endpoints(client: Client) -> list[ua.EndpointDescription]:
    """Channel-level GetEndpoints, with the temporary channel closed either way."""
    await client.connect_socket()
    try:
        await client.send_hello()
        await client.open_secure_channel()
        try:
            return await client.get_endpoints()
        finally:
            try:
                await client.close_secure_channel()
            except Exception as exc:  # pragma: no cover - teardown is best effort
                _logger.debug("Closing the discovery channel failed: %s", exc)
    finally:
        try:
            client.disconnect_socket()
        except Exception:  # pragma: no cover
            _logger.debug("Closing the discovery socket failed", exc_info=True)


async def discover(
    endpoint_url: str,
    *,
    application_uri: str,
    request_timeout: float = 10.0,
    connect_timeout: float | None = None,
) -> DiscoveryResult:
    """Read the advertised endpoints without authenticating."""
    url = normalise_url(endpoint_url)
    client = Client(url, timeout=float(request_timeout))
    client.name = CLIENT_NAME
    client.application_uri = application_uri
    timeout = float(connect_timeout if connect_timeout is not None else max(request_timeout, 5.0))
    try:
        raw = await asyncio.wait_for(_fetch_endpoints(client), timeout=timeout)
    except TimeoutError as exc:
        raise ConnectionFailedError(
            f"Endpoint discovery timed out after {timeout:.1f} s. Check the URL, the network and the "
            "server's port (usually 4840)."
        ) from exc
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        raise ConnectionFailedError(f"Could not read the endpoint list from {url}: {exc}.") from exc

    if not raw:
        raise ConnectionFailedError(f"{url} returned an empty endpoint list.")

    endpoints = [_endpoint_info(item) for item in raw]
    endpoints.sort(key=lambda item: (not item.is_secure, item.security_policy_label, item.security_mode))
    application = raw[0].Server
    name = application.ApplicationName
    return DiscoveryResult(
        endpoint_url=url,
        endpoints=endpoints,
        server_application=ServerApplication(
            application_name=name.Text if isinstance(name, ua.LocalizedText) else str(name or ""),
            application_uri=str(application.ApplicationUri or ""),
            product_uri=str(application.ProductUri or ""),
        ),
    )


def _endpoint_info(endpoint: ua.EndpointDescription) -> EndpointInfo:
    certificate = bytes(endpoint.ServerCertificate or b"")
    tokens: list[str] = []
    for token in endpoint.UserIdentityTokens or []:
        try:
            tokens.append(ua.UserTokenType(int(token.TokenType)).name)
        except (TypeError, ValueError):
            tokens.append(str(token.TokenType))
    return EndpointInfo(
        endpoint_url=str(endpoint.EndpointUrl or ""),
        security_policy_uri=str(endpoint.SecurityPolicyUri or ""),
        security_policy_label=policy_label(str(endpoint.SecurityPolicyUri or "")),
        security_mode=_mode_name(endpoint.SecurityMode),
        security_level=int(endpoint.SecurityLevel or 0),
        user_token_types=sorted(set(tokens)),
        certificate_sha256=fingerprint_of(certificate) if certificate else "",
        certificate_der=certificate,
    )


def _mode_name(mode: Any) -> str:
    try:
        return ua.MessageSecurityMode(int(mode)).name.replace("None_", "None")
    except (TypeError, ValueError):
        return str(mode)


async def open_session(
    settings: ConnectionSettings,
    *,
    application_uri: str,
    discovery: DiscoveryResult,
    endpoint: EndpointInfo,
) -> OpenedSession:
    """Create the client for an approved endpoint, connect, read the session facts."""
    # Every secret an attempt uses is registered with the eager log redactor here,
    # whichever surface read it (a GUI field, an environment variable, a prompt).
    register_secret(settings.password)
    register_secret(settings.private_key_password)
    url = normalise_url(settings.endpoint_url)
    client = Client(
        url,
        timeout=float(settings.request_timeout),
        auto_reconnect=bool(settings.auto_reconnect),
        reconnect_max_delay=30,
        reconnect_request_timeout=float(settings.request_timeout),
    )
    client.name = CLIENT_NAME
    client.application_uri = application_uri
    client.session_timeout = int(settings.session_timeout_ms)
    client.secure_channel_timeout = int(settings.secure_channel_timeout_ms)
    client.connection_lost_callback = _log_connection_loss

    try:
        if settings.is_secure:
            await _apply_security(client, settings)
        _apply_identity(client, settings)
        await _apply_certificate_identity(client, settings)
        try:
            await asyncio.wait_for(client.connect(), timeout=float(settings.connect_timeout))
        except TimeoutError as exc:
            raise ConnectionFailedError(
                f"Connecting to {url} timed out after {settings.connect_timeout:.1f} s."
            ) from exc
        except UaStatusCodeError as exc:
            raise ConnectionFailedError(
                f"The server refused the session: {status_name(ua.StatusCode(int(exc.code)))}. "
                f"The identity this attempt used is not allowed to open a session on {url}."
            ) from exc
    except asyncio.CancelledError:
        await safe_disconnect(client)
        raise
    except Exception:
        await safe_disconnect(client)
        raise

    namespaces, namespace_index = await load_namespaces(client)
    connection = ConnectionInfo(
        endpoint_url=url,
        security_policy_label=policy_label(settings.security_policy_uri),
        security_mode=settings.security_mode,
        auth_mode=settings.auth_mode,
        application_uri=application_uri,
        server_application_name=discovery.server_application.application_name,
        server_product_uri=discovery.server_application.product_uri,
        namespace_count=len(namespaces),
    )
    _logger.info(
        "Connected to %s using %s / %s (%d namespace(s))",
        url,
        connection.security_policy_label,
        connection.security_mode,
        len(namespaces),
    )
    return OpenedSession(
        client=client,
        connection=connection,
        namespaces=namespaces,
        namespace_index=namespace_index,
    )


async def _apply_security(client: Client, settings: ConnectionSettings) -> None:
    policy = policy_class(settings.security_policy_uri)
    if policy is None:
        raise ConnectionFailedError(f"Unsupported security policy: {settings.security_policy_uri}")
    if not settings.client_certificate_path or not settings.client_private_key_path:
        raise ConnectionFailedError("A secure connection requires a client certificate and private key.")
    # ``server_certificate_der`` must be the operator-approved certificate. asyncua
    # would otherwise fetch it silently, which is trust-on-first-use by accident.
    await client.set_security(
        policy,
        settings.client_certificate_path,
        settings.client_private_key_path,
        settings.private_key_password,
        settings.server_certificate_der,
        mode_from_name(settings.security_mode),
    )


def _apply_identity(client: Client, settings: ConnectionSettings) -> None:
    if settings.auth_mode == "username":
        client.set_user(settings.username or "")
        if settings.password is not None:
            client.set_password(settings.password)
    elif settings.auth_mode in ("anonymous", "certificate"):
        return
    else:
        raise ConnectionFailedError(f"Unknown authentication mode: {settings.auth_mode}")


async def _apply_certificate_identity(client: Client, settings: ConnectionSettings) -> None:
    if settings.auth_mode != "certificate":
        return
    if not settings.client_certificate_path or not settings.client_private_key_path:
        raise ConnectionFailedError("Certificate authentication requires a client certificate and private key.")
    await client.load_client_certificate(settings.client_certificate_path)
    await client.load_private_key(Path(settings.client_private_key_path), settings.private_key_password)


async def load_namespaces(client: Client) -> tuple[list[NamespaceEntry], dict[int, str]]:
    """Read the namespace array; a failure yields an empty table, never a crash."""
    try:
        array = await client.get_namespace_array()
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        _logger.warning("Reading the server namespace array failed: %s", exc)
        return [], {}
    namespaces = [NamespaceEntry(index=index, uri=str(uri)) for index, uri in enumerate(array)]
    return namespaces, {entry.index: entry.uri for entry in namespaces}


async def safe_disconnect(client: Client) -> None:
    """Disconnect without masking an in-flight cancellation."""
    try:
        await client.disconnect()
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        _logger.warning("Disconnecting the OPC UA session reported: %s", exc)


__all__ = [
    "CLIENT_NAME",
    "OpenedSession",
    "discover",
    "fingerprint_of",
    "load_namespaces",
    "normalise_url",
    "open_session",
    "safe_disconnect",
    "select_endpoint",
]
