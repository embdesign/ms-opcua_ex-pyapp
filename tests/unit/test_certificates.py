"""Unit tests for the certificate summary shown before an approval decision."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from opcua_workbench import certificates
from opcua_workbench.models import EndpointInfo


def _certificate_der(*, not_before: datetime, not_after: datetime) -> bytes:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "demo server")])
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(not_before)
        .not_valid_after(not_after)
        .sign(key, hashes.SHA256())
    )
    return certificate.public_bytes(serialization.Encoding.DER)


def _valid_der() -> bytes:
    return _certificate_der(
        not_before=datetime(2026, 1, 1, tzinfo=UTC),
        not_after=datetime(2030, 1, 1, tzinfo=UTC),
    )


def test_a_summary_describes_the_certificate_it_was_given() -> None:
    der = _valid_der()
    summary = certificates.summarise(der)
    assert summary is not None
    assert "CN=demo server" in summary.subject
    assert summary.issuer == summary.subject
    assert summary.sha256 == hashlib.sha256(der).hexdigest()
    assert summary.sha256 == certificates.fingerprint(der)
    assert summary.not_before == datetime(2026, 1, 1, tzinfo=UTC)
    assert summary.not_after == datetime(2030, 1, 1, tzinfo=UTC)
    assert summary.validity_state(datetime(2026, 6, 1, tzinfo=UTC)) == "valid"


def test_an_advertised_fingerprint_is_not_recomputed_away() -> None:
    summary = certificates.summarise(_valid_der(), sha256="ab" * 32)
    assert summary is not None
    assert summary.sha256 == "ab" * 32


def test_the_validity_window_is_reported_as_three_states() -> None:
    summary = certificates.summarise(_valid_der())
    assert summary is not None
    assert summary.validity_state(datetime(2025, 12, 31, tzinfo=UTC)) == "not yet valid"
    assert summary.validity_state(datetime(2031, 1, 1, tzinfo=UTC)) == "expired"
    assert summary.validity_text(datetime(2025, 12, 31, tzinfo=UTC)).startswith("not yet valid")
    assert summary.validity_text(datetime(2026, 6, 1, tzinfo=UTC)).startswith("valid")
    assert summary.validity_text(datetime(2031, 1, 1, tzinfo=UTC)).startswith("expired")


def test_the_summary_text_names_every_fact_it_shows() -> None:
    summary = certificates.summarise(_valid_der())
    assert summary is not None
    text = summary.summary_text(datetime(2026, 6, 1, tzinfo=UTC))
    lines = text.splitlines()
    assert lines[0] == f"Subject: {summary.subject}"
    assert lines[1] == f"Issuer: {summary.issuer}"
    assert lines[2] == f"Serial: {summary.serial}"
    assert lines[3].startswith("Validity: valid:")
    assert lines[4] == f"SHA-256: {summary.sha256}"


def test_bytes_that_are_not_a_certificate_have_no_summary() -> None:
    assert certificates.summarise(b"") is None
    assert certificates.summarise(b"not a certificate") is None
    assert certificates.summarise(None) is None  # type: ignore[arg-type]


def test_pem_text_round_trips_through_the_stored_form() -> None:
    der = _valid_der()
    pem = certificates.pem_text(der)
    assert pem.startswith("-----BEGIN CERTIFICATE-----")
    assert certificates.der_from_pem(pem) == der
    assert certificates.der_from_pem("") is None
    assert certificates.der_from_pem("not pem") is None


def test_the_fingerprint_helper_is_lower_case_hex_of_the_bytes() -> None:
    der = _valid_der()
    assert certificates.fingerprint(b"") == hashlib.sha256(b"").hexdigest()
    assert certificates.fingerprint(der) == hashlib.sha256(der).hexdigest()
    assert certificates.fingerprint(der) == certificates.fingerprint(der).lower()


def test_the_endpoint_document_never_carries_certificate_bytes() -> None:
    endpoint = EndpointInfo(
        endpoint_url="opc.tcp://127.0.0.1:4840",
        security_policy_uri="http://opcfoundation.org/UA/SecurityPolicy#Basic256Sha256",
        security_policy_label="Basic256Sha256",
        security_mode="SignAndEncrypt",
        security_level=3,
        user_token_types=["anonymous"],
        certificate_sha256="ab" * 32,
        certificate_der=b"\x30\x82\x01\x00",
    )
    document = endpoint.to_dict()
    assert "certificate_der" not in document
    assert document["certificate_sha256"] == "ab" * 32
    assert "certificate_der" not in repr(endpoint)
