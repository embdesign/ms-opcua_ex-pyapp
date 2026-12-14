"""Settings, connection settings and trust decisions."""

from __future__ import annotations

import json

import pytest

from opcua_workbench import defaults
from opcua_workbench.config import (
    AppSettings,
    ConfigurationError,
    ConnectionProfile,
    ConnectionSettings,
    TrustStore,
    assert_no_secrets,
    normalize_fingerprint,
)

SHA = "ab" * 32


def test_settings_round_trip(tmp_path) -> None:
    path = tmp_path / "settings.json"
    settings = AppSettings(last_endpoint="opc.tcp://10.0.0.5:4840", theme="light", log_level="DEBUG")
    settings.remember_endpoint("opc.tcp://10.0.0.5:4840")
    settings.remember_endpoint("opc.tcp://10.0.0.6:4840")
    settings.save(path)

    loaded = AppSettings.load(path)
    assert loaded.last_endpoint == "opc.tcp://10.0.0.5:4840"
    assert loaded.theme == "light"
    assert loaded.log_level == "DEBUG"
    assert loaded.recent_endpoints[0] == "opc.tcp://10.0.0.6:4840"


def test_recording_retention_settings_round_trip_and_stay_off_by_default(tmp_path) -> None:
    assert AppSettings().recording_retention_enabled is False

    path = tmp_path / "settings.json"
    settings = AppSettings(recording_retention_enabled=True)
    settings.recording_retention_days = 7.5
    settings.recording_retention_megabytes = 250
    settings.save(path)

    loaded = AppSettings.load(path)
    assert loaded.recording_retention_enabled is True
    assert loaded.recording_retention_days == 7.5
    assert loaded.recording_retention_megabytes == 250


def test_a_version_one_settings_file_still_loads_with_retention_off(tmp_path) -> None:
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps({"format": "opcua-workbench-settings", "version": 1, "theme": "light"}),
        encoding="utf-8",
    )
    loaded = AppSettings.load(path)
    assert loaded.theme == "light"
    assert loaded.recording_retention_enabled is False
    assert loaded.recording_retention_days == defaults.RECORDING_RETENTION_DAYS
    assert loaded.recording_retention_megabytes == defaults.RECORDING_RETENTION_MEGABYTES


def test_recent_endpoints_are_deduplicated_and_bounded() -> None:
    settings = AppSettings()
    for index in range(20):
        settings.remember_endpoint(f"opc.tcp://host{index}:4840")
    settings.remember_endpoint("opc.tcp://host5:4840")
    assert len(settings.recent_endpoints) == 10
    assert settings.recent_endpoints[0] == "opc.tcp://host5:4840"
    assert len(set(settings.recent_endpoints)) == len(settings.recent_endpoints)


def test_settings_tolerate_unknown_keys_and_an_unknown_theme(tmp_path) -> None:
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"format": "opcua-workbench-settings", "version": 1, "theme": "neon"}), encoding="utf-8")
    loaded = AppSettings.load(path)
    assert loaded.theme == "dark"


def test_settings_from_a_newer_build_are_refused(tmp_path) -> None:
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"format": "opcua-workbench-settings", "version": 99}), encoding="utf-8")
    with pytest.raises(ConfigurationError, match="newer build"):
        AppSettings.load(path)


def test_secret_fields_are_never_persisted(tmp_path) -> None:
    path = tmp_path / "settings.json"
    payload = {"last_endpoint": "opc.tcp://x", "password": "sentinel-value"}
    with pytest.raises(ConfigurationError, match="password"):
        assert_no_secrets(payload, context=str(path))
    assert not path.exists()


def test_nested_secret_keys_are_found() -> None:
    with pytest.raises(ConfigurationError):
        assert_no_secrets({"profiles": [{"name": "x", "private_key_password": "p"}]}, context="doc")


def test_trust_store_authorises_only_approved_entries(tmp_path) -> None:
    store = TrustStore(tmp_path / "trust.json")
    assert not store.is_trusted(SHA)

    store.add_anchor(SHA, subject="CN=Test CA", pem="PEM")
    assert not store.is_trusted(SHA), "an anchor must never authorise a connection"

    store.add(SHA.upper(), subject="CN=Device")
    assert store.is_trusted(SHA)
    colonised = ":".join(SHA[i : i + 2] for i in range(0, len(SHA), 2)).upper()
    assert store.is_trusted(colonised)

    reloaded = TrustStore(tmp_path / "trust.json")
    assert reloaded.is_trusted(SHA)
    assert reloaded.remove(SHA)
    assert not reloaded.is_trusted(SHA)


def test_normalize_fingerprint_strips_separators() -> None:
    assert normalize_fingerprint("AB:CD:ef") == "abcdef"


def test_connection_settings_reject_incomplete_secure_attempts() -> None:
    secure = ConnectionSettings(
        security_policy_uri="http://opcfoundation.org/UA/SecurityPolicy#Basic256Sha256",
        security_mode="SignAndEncrypt",
    )
    problems = secure.validate()
    assert any("not been approved" in item for item in problems)
    assert any("client certificate" in item for item in problems)
    assert any("private key" in item for item in problems)


def test_connection_settings_accept_the_demo_shape() -> None:
    assert ConnectionSettings(endpoint_url="opc.tcp://127.0.0.1:4840").validate() == []


def test_connection_settings_require_a_username_password_pair() -> None:
    problems = ConnectionSettings(auth_mode="username", username="demo").validate()
    assert any("password" in item for item in problems)


def test_profile_to_settings_is_the_only_mapping() -> None:
    profile = ConnectionProfile(name="Lab", endpoint_url="opc.tcp://lab:4840", auth_mode="username", username="demo")
    settings = profile.to_settings()
    assert settings.endpoint_url == "opc.tcp://lab:4840"
    assert settings.auth_mode == "username"
    assert settings.username == "demo"
    assert settings.password is None


def test_guarded_operations_are_off_until_an_operator_enables_them(tmp_path) -> None:
    assert AppSettings().guarded_operations_enabled is False
    path = tmp_path / "settings.json"
    settings = AppSettings(guarded_operations_enabled=True)
    settings.save(path)
    assert AppSettings.load(path).guarded_operations_enabled is True
