"""A secure GUI connection: one explicit certificate approval, never a silent accept."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from PySide6.QtWidgets import QDialogButtonBox

from opcua_workbench import certificates
from opcua_workbench.certificates import CertificateSummary
from opcua_workbench.config import AppSettings, TrustStore
from opcua_workbench.gui.async_runner import AsyncRunner
from opcua_workbench.gui.certificate_dialog import CertificateApprovalDialog
from opcua_workbench.gui.pages import sessions_page as sessions_page_module
from opcua_workbench.gui.pages.sessions_page import SessionsPage
from opcua_workbench.gui.session_manager import SessionManager
from opcua_workbench.gui.shell import WorkbenchWindow
from opcua_workbench.layouts import LayoutStore
from opcua_workbench.logging_setup import LogBus
from opcua_workbench.opcua.client_factory import fingerprint_of

from .gui_support import (
    free_port,
    pump_until,
    start_demo_server_process,
    stop_demo_server_process,
)

SECURE_LABEL = "Basic256Sha256/SignAndEncrypt"


def _make_certificate(folder: Path, name: str, common: str) -> tuple[Path, Path, bytes]:
    """Write one self-signed certificate and key as ``.pem`` files.

    asyncua decides PEM versus DER from the file suffix, so the key file is named
    ``*.pem``. The SAN URI keeps asyncua from warning about a missing application URI.
    """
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
    return certificate_path, key_path, certificate.public_bytes(serialization.Encoding.DER)


class _Gui:
    """One window with one session, plus the bits a test needs to reach into."""

    def __init__(self, qapp, store: TrustStore, tmp_path: Path) -> None:
        self.qapp = qapp
        self.store = store
        self.runner = AsyncRunner()
        self.runner.start()
        self.manager = SessionManager(runner=self.runner, trust_store=store)
        self.window = WorkbenchWindow(
            runner=self.runner,
            manager=self.manager,
            settings=AppSettings(),
            layouts=LayoutStore(tmp_path / "layouts.json"),
            log_bus=LogBus(),
        )
        self.window.show()
        qapp.processEvents()
        page = self.window._open_activity("sessions")
        assert isinstance(page, SessionsPage)
        self.page = page

    def discover_and_select(self, url: str) -> CertificateSummary:
        page = self.page
        page.endpoint_edit.setText(url)
        page.discover_button.click()
        assert pump_until(self.qapp, lambda: page.endpoints.rowCount() > 0, 60), (
            page.status_label.text()
        )
        row = next(
            index
            for index in range(page.endpoints.rowCount())
            if page.endpoints.item(index, 1).text() == SECURE_LABEL
        )
        page.endpoints.selectRow(row)
        self.qapp.processEvents()
        endpoint = page.selected_endpoint()
        assert endpoint is not None, page.selected_endpoint_label.text()
        assert endpoint.certificate_der, "the advertised certificate bytes are kept for approval"
        summary = certificates.summarise(endpoint.certificate_der)
        assert summary is not None
        return summary

    def close(self) -> None:
        self.window.shutdown()
        self.manager.shutdown()
        self.runner.stop()
        self.window.close()
        self.window.deleteLater()
        self.qapp.processEvents()


def test_approving_one_certificate_connects_securely_and_remembers_it(
    qapp, tmp_path, monkeypatch
) -> None:
    port = free_port()
    server_cert, server_key, server_der = _make_certificate(tmp_path, "server", "demo-server")
    client_cert, client_key, _ = _make_certificate(tmp_path, "client", "demo-client")
    process = start_demo_server_process(
        port, "--certificate", str(server_cert), "--private-key", str(server_key)
    )
    store = TrustStore(tmp_path / "trust.json")
    asked: list[tuple[str, CertificateSummary | None, str]] = []

    def approve(_parent, summary, fingerprint, endpoint_url) -> bool:
        asked.append((fingerprint, summary, endpoint_url))
        return True

    monkeypatch.setattr(sessions_page_module, "ask_certificate_approval", approve)
    gui = _Gui(qapp, store, tmp_path)
    try:
        summary = gui.discover_and_select(f"opc.tcp://127.0.0.1:{port}")
        page = gui.page
        assert fingerprint_of(server_der) in page.selected_endpoint_label.text()

        page.client_certificate_edit.setText(str(client_cert))
        page.client_key_edit.setText(str(client_key))
        page.connect_button.click()

        assert pump_until(qapp, lambda: gui.manager.active.is_connected, 60), (
            page.status_label.text()
        )
        assert len(asked) == 1
        fingerprint, shown, endpoint_url = asked[0]
        assert fingerprint == fingerprint_of(server_der)
        assert shown is not None and shown.subject == summary.subject
        assert endpoint_url == f"opc.tcp://127.0.0.1:{port}"
        assert store.is_trusted(fingerprint)
        entry = store.entries[fingerprint]
        assert certificates.der_from_pem(entry.pem) == server_der
        assert "SignAndEncrypt" in page.status_label.text()
        assert "anonymous" in page.status_label.text()
    finally:
        gui.close()
        stop_demo_server_process(process)


def test_refusing_the_certificate_connects_nothing_and_stores_nothing(
    qapp, tmp_path, monkeypatch
) -> None:
    port = free_port()
    server_cert, server_key, server_der = _make_certificate(tmp_path, "server", "demo-server")
    client_cert, client_key, _ = _make_certificate(tmp_path, "client", "demo-client")
    process = start_demo_server_process(
        port, "--certificate", str(server_cert), "--private-key", str(server_key)
    )
    store = TrustStore(tmp_path / "trust.json")
    asked: list[str] = []

    def refuse(_parent, _summary, fingerprint, _endpoint_url) -> bool:
        asked.append(fingerprint)
        return False

    monkeypatch.setattr(sessions_page_module, "ask_certificate_approval", refuse)
    gui = _Gui(qapp, store, tmp_path)
    try:
        gui.discover_and_select(f"opc.tcp://127.0.0.1:{port}")
        page = gui.page
        page.client_certificate_edit.setText(str(client_cert))
        page.client_key_edit.setText(str(client_key))
        page.connect_button.click()
        qapp.processEvents()

        assert asked == [fingerprint_of(server_der)]
        assert "not approved" in page.status_label.text()
        assert "Nothing was connected" in page.status_label.text()
        assert not gui.manager.active.is_connected
        assert store.entries == {}
        assert not store.is_trusted(fingerprint_of(server_der))
        # The page is usable again: a refusal is not a stuck busy state.
        assert page.connect_button.isEnabled()
    finally:
        gui.close()
        stop_demo_server_process(process)


def test_an_already_trusted_certificate_is_not_asked_about_again(
    qapp, tmp_path, monkeypatch
) -> None:
    port = free_port()
    server_cert, server_key, server_der = _make_certificate(tmp_path, "server", "demo-server")
    client_cert, client_key, _ = _make_certificate(tmp_path, "client", "demo-client")
    process = start_demo_server_process(
        port, "--certificate", str(server_cert), "--private-key", str(server_key)
    )
    store = TrustStore(tmp_path / "trust.json")
    store.add(fingerprint_of(server_der), subject="CN=demo-server", pem=certificates.pem_text(server_der))
    called: list[str] = []

    def unexpected(_parent, _summary, fingerprint, _endpoint_url) -> bool:
        called.append(fingerprint)
        return False

    monkeypatch.setattr(sessions_page_module, "ask_certificate_approval", unexpected)
    gui = _Gui(qapp, store, tmp_path)
    try:
        gui.discover_and_select(f"opc.tcp://127.0.0.1:{port}")
        page = gui.page
        page.client_certificate_edit.setText(str(client_cert))
        page.client_key_edit.setText(str(client_key))
        page.connect_button.click()

        assert pump_until(qapp, lambda: gui.manager.active.is_connected, 60), (
            page.status_label.text()
        )
        assert called == []
        assert "SignAndEncrypt" in page.status_label.text()
    finally:
        gui.close()
        stop_demo_server_process(process)


def test_the_approval_dialog_shows_the_fingerprint_and_defaults_to_refuse(qapp, tmp_path) -> None:
    der = _make_certificate(tmp_path, "dialog", "dialog-server")[2]
    summary = certificates.summarise(der)
    assert summary is not None
    dialog = CertificateApprovalDialog(
        summary, fingerprint_of(der), "opc.tcp://127.0.0.1:4840"
    )
    try:
        assert dialog.windowTitle() == "Approve this server certificate?"
        assert fingerprint_of(der) in dialog.prompt_label.text()
        assert "opc.tcp://127.0.0.1:4840" in dialog.prompt_label.text()
        assert summary.subject in dialog.details_view.toPlainText()
        buttons = dialog.buttons
        assert buttons.button(QDialogButtonBox.StandardButton.Yes).text() == "Approve and connect"
        refuse = buttons.button(QDialogButtonBox.StandardButton.No)
        assert refuse.text() == "Refuse"
        assert refuse.isDefault(), "a dismissed dialog must never approve a certificate"
    finally:
        dialog.deleteLater()
        qapp.processEvents()
