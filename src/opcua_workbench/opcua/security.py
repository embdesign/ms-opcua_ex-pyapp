"""Endpoint and security-policy decisions.

The one rule that must never be relaxed: a secure endpoint is selected explicitly
and a policy this client cannot honour is an error, never a silently weaker
fallback.
"""

from __future__ import annotations

from collections.abc import Iterable

from asyncua import ua
from asyncua.crypto.security_policies import (
    SecurityPolicyAes128Sha256RsaOaep,
    SecurityPolicyAes256Sha256RsaPss,
    SecurityPolicyBasic128Rsa15,
    SecurityPolicyBasic256,
    SecurityPolicyBasic256Sha256,
    SecurityPolicyNone,
)

from ..config import NONE_POLICY_URI
from ..errors import SecurityError
from ..models import EndpointInfo

_POLICIES = {
    SecurityPolicyNone.URI: SecurityPolicyNone,
    SecurityPolicyBasic128Rsa15.URI: SecurityPolicyBasic128Rsa15,
    SecurityPolicyBasic256.URI: SecurityPolicyBasic256,
    SecurityPolicyBasic256Sha256.URI: SecurityPolicyBasic256Sha256,
    SecurityPolicyAes128Sha256RsaOaep.URI: SecurityPolicyAes128Sha256RsaOaep,
    SecurityPolicyAes256Sha256RsaPss.URI: SecurityPolicyAes256Sha256RsaPss,
}

_POLICY_LABELS = {
    SecurityPolicyNone.URI: "None",
    SecurityPolicyBasic128Rsa15.URI: "Basic128Rsa15",
    SecurityPolicyBasic256.URI: "Basic256",
    SecurityPolicyBasic256Sha256.URI: "Basic256Sha256",
    SecurityPolicyAes128Sha256RsaOaep.URI: "Aes128_Sha256_RsaOaep",
    SecurityPolicyAes256Sha256RsaPss.URI: "Aes256_Sha256_RsaPss",
}

#: Part 6 ECC policy URIs. asyncua 2.1.0 exposes no ECC policy class, so these are
#: reported (and refused with a reason) but never offered as selectable.
PART6_ECC_POLICIES = (
    "http://opcfoundation.org/UA/SecurityPolicy#ECC_nistP256",
    "http://opcfoundation.org/UA/SecurityPolicy#ECC_nistP384",
    "http://opcfoundation.org/UA/SecurityPolicy#ECC_brainpoolP256r1",
    "http://opcfoundation.org/UA/SecurityPolicy#ECC_brainpoolP384r1",
    "http://opcfoundation.org/UA/SecurityPolicy#ECC_curve25519",
    "http://opcfoundation.org/UA/SecurityPolicy#ECC_curve448",
)

_MODES = {
    "None": ua.MessageSecurityMode.None_,
    "Sign": ua.MessageSecurityMode.Sign,
    "SignAndEncrypt": ua.MessageSecurityMode.SignAndEncrypt,
}


def policy_class(policy_uri: str):
    """The asyncua policy class for a URI, or ``None`` when unsupported."""
    return _POLICIES.get(str(policy_uri or ""))


def policy_label(policy_uri: str) -> str:
    uri = str(policy_uri or "")
    if uri in PART6_ECC_POLICIES:
        return uri.rsplit("#", 1)[-1]
    return _POLICY_LABELS.get(uri, uri or "None")


def known_policies() -> tuple[tuple[str, str], ...]:
    """``(label, URI)`` for every policy this build can honour, in label order."""
    return tuple(
        sorted((label, uri) for uri, label in _POLICY_LABELS.items())
    )


def policy_uri_from_label(value: str | None) -> str:
    """Map a policy label or URI onto the canonical URI; an unknown name is refused.

    There is no defaulting: an empty value is the ``None`` policy, a name this build
    does not know is an error (an ECC URI says why it cannot be honoured), never a
    silently weaker policy.
    """
    text = str(value or "").strip()
    if not text:
        return NONE_POLICY_URI
    if text in _POLICIES:
        return text
    for uri, label in _POLICY_LABELS.items():
        if label.lower() == text.lower():
            return uri
    if text in PART6_ECC_POLICIES:
        raise SecurityError(unsupported_policy_note(text))
    names = ", ".join(label for label, _ in known_policies())
    raise SecurityError(f"Unknown security policy {text!r}. Known policies: {names}.")


def mode_from_name(mode: str) -> ua.MessageSecurityMode:
    try:
        return _MODES[str(mode)]
    except KeyError as exc:
        raise SecurityError(f"Security mode {mode!r} is not one of None, Sign, SignAndEncrypt.") from exc


def is_secure(policy_uri: str, mode: str) -> bool:
    return str(mode) not in ("None", "Invalid") and str(policy_uri) != NONE_POLICY_URI


def unsupported_policy_note(policy_uri: str) -> str:
    if str(policy_uri) in PART6_ECC_POLICIES:
        return (
            "This endpoint uses an ECC security policy. asyncua 2.1.0 provides no ECC policy "
            "implementation, so this client cannot connect to it."
        )
    return f"Security policy {policy_label(policy_uri)} is not supported by this client."


def select_endpoint(
    endpoints: Iterable[EndpointInfo], *, policy_uri: str, mode: str
) -> EndpointInfo:
    """Pick the advertised endpoint that matches the request, or raise.

    No ranking, no fallback: an endpoint is either advertised exactly as asked for
    or the connection is refused with the reason.
    """
    wanted_policy = str(policy_uri or NONE_POLICY_URI)
    wanted_mode = str(mode or "None")
    if policy_class(wanted_policy) is None:
        raise SecurityError(unsupported_policy_note(wanted_policy))
    for endpoint in endpoints:
        if endpoint.security_policy_uri == wanted_policy and endpoint.security_mode == wanted_mode:
            return endpoint
    advertised = ", ".join(sorted({f"{item.security_policy_label}/{item.security_mode}" for item in endpoints}))
    raise SecurityError(
        f"The server does not advertise {policy_label(wanted_policy)}/{wanted_mode}. "
        f"Advertised endpoints: {advertised or 'none'}. This client never falls back to a weaker policy."
    )


__all__ = [
    "PART6_ECC_POLICIES",
    "is_secure",
    "known_policies",
    "mode_from_name",
    "policy_class",
    "policy_label",
    "policy_uri_from_label",
    "select_endpoint",
    "unsupported_policy_note",
]
