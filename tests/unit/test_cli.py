"""Headless CLI plumbing: flags, secrets, certificate approval and exit codes."""

from __future__ import annotations

import argparse
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from opcua_workbench import cli
from opcua_workbench.config import TrustStore, normalize_fingerprint
from opcua_workbench.errors import ConfigurationError, ConnectionFailedError, SecurityError
from opcua_workbench.models import EndpointInfo
from opcua_workbench.opcua import security
from opcua_workbench.opcua.client_factory import fingerprint_of

ENDPOINT = "opc.tcp://127.0.0.1:4840"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="opcua-wb-test")
    cli.add_connection_arguments(parser)
    cli.add_output_arguments(parser)
    return parser


def _args(*extra: str) -> argparse.Namespace:
    return _parser().parse_args(["--endpoint", ENDPOINT, *extra])


def _write_certificate(path: Path, *, pem: bool) -> bytes:
    der, pem_text = _certificate_bytes()
    path.write_bytes(pem_text if pem else der)
    return der


def _certificate_bytes() -> tuple[bytes, bytes]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "demo server")])
    moment = __import__("datetime").datetime(2026, 1, 1)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(moment)
        .not_valid_after(moment.replace(year=2027))
        .sign(key, hashes.SHA256())
    )
    return (
        certificate.public_bytes(serialization.Encoding.DER),
        certificate.public_bytes(serialization.Encoding.PEM),
    )


# -- security policy names --------------------------------------------------


def test_a_policy_label_or_uri_resolves_to_the_same_uri() -> None:
    label, uri = security.known_policies()[0]
    assert security.policy_uri_from_label(label) == uri
    assert security.policy_uri_from_label(uri) == uri
    assert security.policy_uri_from_label(label.lower()) == uri
    assert security.policy_uri_from_label(None) == "http://opcfoundation.org/UA/SecurityPolicy#None"
    basic = dict(security.known_policies())["Basic256Sha256"]
    assert security.policy_uri_from_label("basic256sha256") == basic


def test_an_unknown_or_ecc_policy_is_refused_with_a_reason() -> None:
    with pytest.raises(SecurityError) as unknown:
        security.policy_uri_from_label("Basic999")
    assert "Known policies" in str(unknown.value)
    with pytest.raises(SecurityError) as ecc:
        security.policy_uri_from_label(security.PART6_ECC_POLICIES[0])
    assert "ECC" in str(ecc.value)


# -- settings from flags ----------------------------------------------------


def test_the_defaults_are_anonymous_and_never_reconnect() -> None:
    settings = cli.settings_from_args(_args())
    assert settings.endpoint_url == ENDPOINT
    assert settings.auth_mode == "anonymous"
    assert settings.security_mode == "None"
    assert settings.auto_reconnect is False, "a one-shot command must not retry a lost link"
    assert settings.password is None


def test_a_username_reads_its_password_from_an_environment_variable(monkeypatch) -> None:
    monkeypatch.setenv("TEST_WB_SECRET", "s3cret")
    settings = cli.settings_from_args(_args("--user", "demo", "--password-env", "TEST_WB_SECRET"))
    assert settings.auth_mode == "username"
    assert settings.username == "demo"
    assert settings.password == "s3cret"
    assert "s3cret" not in repr(settings), "the password never appears in a repr"


def test_a_missing_password_variable_is_refused_by_name(monkeypatch) -> None:
    monkeypatch.delenv("TEST_WB_MISSING", raising=False)
    with pytest.raises(cli.CliError) as missing:
        cli.settings_from_args(_args("--user", "demo", "--password-env", "TEST_WB_MISSING"))
    assert "TEST_WB_MISSING" in str(missing.value)
    with pytest.raises(cli.CliError) as unattended:
        cli.settings_from_args(_args("--user", "demo"))
    assert cli.PASSWORD_ENV in str(unattended.value)


def test_conflicting_or_incomplete_identity_flags_are_refused() -> None:
    with pytest.raises(cli.CliError) as both:
        cli.settings_from_args(_args("--user", "demo", "--certificate-identity"))
    assert "mutually exclusive" in str(both.value)
    with pytest.raises(cli.CliError) as half:
        cli.settings_from_args(_args("--client-certificate", "client.der"))
    assert "must be given together" in str(half.value)
    with pytest.raises(cli.CliError) as policy:
        cli.settings_from_args(_args("--policy", "NothingLikeThis"))
    assert "Known policies" in str(policy.value)
    with pytest.raises(cli.CliError) as endpoint:
        cli.settings_from_args(_parser().parse_args(["--endpoint", "not-a-url"]))
    assert "opc.tcp://" in str(endpoint.value)


def test_a_secure_request_without_a_client_certificate_is_refused() -> None:
    with pytest.raises(cli.CliError) as refused:
        cli.settings_from_args(
            _args("--policy", "Basic256Sha256", "--mode", "SignAndEncrypt")
        )
    assert "client certificate is required" in str(refused.value)


# -- certificate approval ---------------------------------------------------


def test_a_certificate_file_is_read_as_der_from_der_and_pem(tmp_path) -> None:
    der, pem_text = _certificate_bytes()
    der_path = tmp_path / "server.der"
    pem_path = tmp_path / "server.pem"
    der_path.write_bytes(der)
    pem_path.write_bytes(pem_text)
    assert cli.read_certificate_der(der_path) == der
    assert cli.read_certificate_der(pem_path) == der


def test_an_unreadable_certificate_file_is_refused_by_name(tmp_path) -> None:
    missing = tmp_path / "nope.der"
    with pytest.raises(cli.CliError) as absent:
        cli.read_certificate_der(missing)
    assert "nope.der" in str(absent.value)
    junk = tmp_path / "junk.der"
    junk.write_bytes(b"not a certificate")
    with pytest.raises(cli.CliError) as unreadable:
        cli.read_certificate_der(junk)
    assert "junk.der" in str(unreadable.value)


def test_the_approved_certificate_must_match_the_advertised_fingerprint(tmp_path) -> None:
    path = tmp_path / "server.der"
    der = _write_certificate(path, pem=False)
    advertised = fingerprint_of(der)
    store = TrustStore(tmp_path / "trust.json")
    args = _args("--server-certificate", str(path))
    assert cli.approved_server_certificate(args, advertised, store) == der
    with pytest.raises(cli.CliError) as mismatch:
        cli.approved_server_certificate(args, "f" * 64, store)
    assert "advertised" in str(mismatch.value)


def test_the_trust_store_approves_only_an_entry_with_certificate_text(tmp_path) -> None:
    path = tmp_path / "server.der"
    der = _write_certificate(path, pem=True)
    advertised = fingerprint_of(der)
    store = TrustStore(tmp_path / "trust.json")
    args = _args()
    with pytest.raises(cli.CliError) as unapproved:
        cli.approved_server_certificate(args, advertised, store)
    assert "never accepts a certificate just because it was seen" in str(unapproved.value)
    assert advertised in str(unapproved.value)

    store.add_anchor(advertised, subject="demo")
    with pytest.raises(cli.CliError):
        cli.approved_server_certificate(args, advertised, store)

    store.add(advertised, subject="demo", pem=path.read_text(encoding="utf-8"))
    assert cli.approved_server_certificate(args, advertised, store) == der

    store.add(normalize_fingerprint("a" * 64), subject="textless")
    with pytest.raises(cli.CliError) as textless:
        cli.approved_server_certificate(args, "a" * 64, store)
    assert "no certificate text" in str(textless.value)


# -- output helpers ---------------------------------------------------------


def test_the_default_output_path_is_derived_from_the_endpoint() -> None:
    assert str(cli.default_output_path("opc.tcp://plc.example:4840", ".json")) == (
        "plc.example-4840.json"
    )
    assert str(cli.default_output_path("opc.tcp://127.0.0.1:4841", ".csv")) == "127.0.0.1-4841.csv"


def test_the_summary_document_is_versioned_and_names_the_command() -> None:
    document = cli.summary_document("export", nodes=3)
    assert document["format"] == cli.SUMMARY_FORMAT
    assert document["version"] == cli.SUMMARY_VERSION
    assert document["command"] == "export"
    assert document["nodes"] == 3


def test_the_progress_printer_writes_to_stderr_only(capsys) -> None:
    printer = cli.ProgressPrinter()
    printer.note("starting")
    quiet = cli.ProgressPrinter(quiet=True)
    quiet.note("hidden")
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "starting" in captured.err
    assert "hidden" not in captured.err


# -- exit codes -------------------------------------------------------------


def _busy_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="opcua-wb-busy")
    cli.add_output_arguments(parser)
    return parser


def test_exit_codes_map_input_failure_and_refusal(capsys) -> None:
    async def ok(_args) -> int:
        return cli.EXIT_OK

    async def refused(_args) -> int:
        raise cli.CliError("bad flag")

    async def broke(_args) -> int:
        raise ConnectionFailedError("no server")

    async def misconfigured(_args) -> int:
        raise ConfigurationError("bad trust store")

    assert cli.run_command(_busy_parser(), ok, []) == cli.EXIT_OK
    assert cli.run_command(_busy_parser(), refused, []) == cli.EXIT_USAGE
    assert cli.run_command(_busy_parser(), broke, []) == cli.EXIT_FAILED
    assert cli.run_command(_busy_parser(), misconfigured, []) == cli.EXIT_USAGE
    captured = capsys.readouterr()
    assert "error: bad flag" in captured.err
    assert "error: no server" in captured.err


def test_an_unknown_endpoint_in_a_discovery_is_a_security_error() -> None:
    endpoint = EndpointInfo(
        endpoint_url=ENDPOINT,
        security_policy_uri=security.policy_uri_from_label("None"),
        security_policy_label="None",
        security_mode="None",
    )
    assert endpoint.is_secure is False
    with pytest.raises(SecurityError):
        security.select_endpoint(
            [endpoint], policy_uri=security.policy_uri_from_label("Basic256Sha256"), mode="Sign"
        )


def test_an_unnamed_fault_is_still_a_failed_run_with_an_exit_code(capsys) -> None:
    """A crash must not hide the exit code: it prints one error line and exits 1."""

    async def boom(_args: argparse.Namespace) -> int:  # pragma: no cover - raises
        raise RuntimeError("the unexpected happened")

    parser = argparse.ArgumentParser(prog="opcua-wb-test")
    parser.add_argument("--verbose", action="store_true")
    code = cli.run_command(parser, boom, [])
    assert code == cli.EXIT_FAILED
    captured = capsys.readouterr()
    assert "error: RuntimeError: the unexpected happened" in captured.err
    assert "Traceback" not in captured.err

