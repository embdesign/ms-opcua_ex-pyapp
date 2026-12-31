"""A secure session at service level: the approved bytes decide, nothing else."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from opcua_workbench import certificates
from opcua_workbench.config import ConnectionSettings, TrustStore
from opcua_workbench.demo.demo_server import start_demo_server, stop_demo_server
from opcua_workbench.errors import SecurityError
from opcua_workbench.opcua import WorkbenchService
from opcua_workbench.opcua.client_factory import fingerprint_of

BASIC256 = "http://opcfoundation.org/UA/SecurityPolicy#Basic256Sha256"


def _make_certificate(folder: Path, name: str, common: str) -> tuple[str, str, bytes]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common)])
    moment = dt.datetime(2026, 1, 1)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(moment)
        .not_valid_after(moment.replace(year=2030))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.SubjectAlternativeName([x509.UniformResourceIdentifier(f"urn:{common}")]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    certificate_path = folder / f"{name}.pem"
    key_path = folder / f"{name}-key.pem"
    certificate_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    return (
        str(certificate_path),
        str(key_path),
        certificate.public_bytes(serialization.Encoding.DER),
    )


def _settings(endpoint_url: str, approved: bytes, client: tuple[str, str, bytes]) -> ConnectionSettings:
    return ConnectionSettings(
        endpoint_url=endpoint_url,
        security_policy_uri=BASIC256,
        security_mode="SignAndEncrypt",
        server_certificate_der=approved,
        client_certificate_path=client[0],
        client_private_key_path=client[1],
    )


async def test_an_approved_certificate_opens_a_secure_session(tmp_path) -> None:
    server_cert, server_key, server_der = _make_certificate(tmp_path, "server", "secure-demo")
    client = _make_certificate(tmp_path, "client", "secure-client")
    model = await start_demo_server(
        port=0, update_values=False, certificate=server_cert, private_key=server_key
    )
    service = WorkbenchService(trust_store=TrustStore(tmp_path / "trust.json"))
    try:
        connection = await service.connect(_settings(model.endpoint, server_der, client))
        assert connection.security_policy_label == "Basic256Sha256"
        assert connection.security_mode == "SignAndEncrypt"
        assert connection.auth_mode == "anonymous"
        details = await service.read_node_details("ns=2;s=Temperature")
        assert details.value_text == "21.5"
        assert details.status == "Good"
        await service.disconnect()
    finally:
        await service.shutdown()
        await stop_demo_server(model)


async def test_an_approved_certificate_that_is_not_the_advertised_one_is_refused(
    tmp_path,
) -> None:
    server_cert, server_key, _server_der = _make_certificate(tmp_path, "server", "secure-demo")
    other_cert, _other_key, other_der = _make_certificate(tmp_path, "other", "other-server")
    client = _make_certificate(tmp_path, "client", "secure-client")
    model = await start_demo_server(
        port=0, update_values=False, certificate=server_cert, private_key=server_key
    )
    service = WorkbenchService(trust_store=TrustStore(tmp_path / "trust.json"))
    try:
        with pytest.raises(SecurityError, match="does not match"):
            await service.connect(_settings(model.endpoint, other_der, client))
        assert not service.is_connected
    finally:
        await service.shutdown()
        await stop_demo_server(model)


async def test_a_secure_request_without_approved_bytes_is_refused(tmp_path) -> None:
    server_cert, server_key, server_der = _make_certificate(tmp_path, "server", "secure-demo")
    client = _make_certificate(tmp_path, "client", "secure-client")
    model = await start_demo_server(
        port=0, update_values=False, certificate=server_cert, private_key=server_key
    )
    service = WorkbenchService(trust_store=TrustStore(tmp_path / "trust.json"))
    try:
        settings = _settings(model.endpoint, server_der, client)
        settings.server_certificate_der = None
        with pytest.raises(Exception, match="certificate"):
            await service.connect(settings)
        assert not service.is_connected
        # The advertised bytes discovery returns are the ones the fingerprint names.
        discovery = await service.discover(model.endpoint)
        secure = next(item for item in discovery.endpoints if item.security_policy_label == "Basic256Sha256")
        assert fingerprint_of(secure.certificate_der) == secure.certificate_sha256
        assert certificates.summarise(secure.certificate_der) is not None
    finally:
        await service.shutdown()
        await stop_demo_server(model)
