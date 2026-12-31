"""X.509 certificate summaries for an approval decision.

Before a secure connection the operator is shown what they are asked to approve: the
subject, the issuer, the serial, the validity window and the SHA-256 fingerprint of the
certificate the endpoint advertised. This module only *describes* a certificate — it
never decides whether one is trustworthy (one trust-store entry's fingerprint does that)
and it never fetches, chains or revokes anything.

The module imports neither asyncua nor Qt, so it is part of the typed pure surface.
"""

from __future__ import annotations

import hashlib
import ssl
from dataclasses import dataclass
from datetime import UTC, datetime

from .models.common import isoformat, utc_now


@dataclass(frozen=True, slots=True)
class CertificateSummary:
    """The facts a certificate carries, as they were read from its DER bytes."""

    subject: str
    issuer: str
    serial: str
    not_before: datetime
    not_after: datetime
    sha256: str

    def validity_state(self, now: datetime | None = None) -> str:
        """``valid``, ``not yet valid`` or ``expired`` at ``now`` (UTC when absent)."""
        moment = now or utc_now()
        if moment < self.not_before:
            return "not yet valid"
        if moment > self.not_after:
            return "expired"
        return "valid"

    def validity_text(self, now: datetime | None = None) -> str:
        return (
            f"{self.validity_state(now)}: {isoformat(self.not_before)} … "
            f"{isoformat(self.not_after)}"
        )

    def summary_text(self, now: datetime | None = None) -> str:
        """The multi-line text an approval dialog or a log line shows."""
        return "\n".join(
            [
                f"Subject: {self.subject}",
                f"Issuer: {self.issuer}",
                f"Serial: {self.serial}",
                f"Validity: {self.validity_text(now)}",
                f"SHA-256: {self.sha256}",
            ]
        )


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def summarise(der: bytes, *, sha256: str = "") -> CertificateSummary | None:
    """Describe one DER certificate, or ``None`` when its bytes cannot be read.

    ``None`` is an honest answer (*this client cannot show you what it is*), never a
    reason to accept the certificate. ``sha256`` is the fingerprint the caller already
    showed; when empty it is computed from the same bytes.
    """
    data = bytes(der or b"")
    if not data:
        return None
    try:
        from cryptography import x509
    except ImportError:  # pragma: no cover - cryptography is a runtime dependency
        return None
    try:
        certificate = x509.load_der_x509_certificate(data)
    except Exception:
        return None
    return CertificateSummary(
        subject=certificate.subject.rfc4514_string(),
        issuer=certificate.issuer.rfc4514_string(),
        serial=format(certificate.serial_number, "x"),
        not_before=_aware(certificate.not_valid_before_utc),
        not_after=_aware(certificate.not_valid_after_utc),
        sha256=sha256 or hashlib.sha256(data).hexdigest(),
    )


def pem_text(der: bytes) -> str:
    """The certificate as PEM text, as the trust store keeps it beside the fingerprint."""
    return ssl.DER_cert_to_PEM_cert(bytes(der))


def fingerprint(der: bytes) -> str:
    """The SHA-256 fingerprint of a certificate, in lower-case hex."""
    return hashlib.sha256(bytes(der or b"")).hexdigest()


def der_from_pem(pem: str) -> bytes | None:
    """The DER bytes of a stored PEM certificate, or ``None`` when it is not one."""
    text = str(pem or "").strip()
    if not text:
        return None
    try:
        return ssl.PEM_cert_to_DER_cert(text)
    except ValueError:
        return None


__all__ = ["CertificateSummary", "der_from_pem", "fingerprint", "pem_text", "summarise"]
