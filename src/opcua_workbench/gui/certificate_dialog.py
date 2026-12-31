"""The explicit certificate-approval dialog of a secure connection.

It shows what the operator is asked to approve — the endpoint, the advertised
fingerprint and the certificate's own facts — and asks one question. The default button
is **Refuse**: a certificate is accepted only because someone pressed *Approve*, never
because a dialog was dismissed.
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from .. import operator_text
from ..certificates import CertificateSummary


class CertificateApprovalDialog(QDialog):
    """Show one certificate and ask for an explicit decision."""

    def __init__(
        self,
        summary: CertificateSummary | None,
        fingerprint: str,
        endpoint_url: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Approve this server certificate?")
        self.setObjectName("certificateApprovalDialog")
        self.summary = summary
        self.fingerprint = fingerprint
        self.endpoint_url = endpoint_url

        self.prompt_label = QLabel(
            operator_text.certificate_approval_text(endpoint_url, fingerprint), self
        )
        self.prompt_label.setWordWrap(True)
        self.details_view = QPlainTextEdit(self)
        self.details_view.setReadOnly(True)
        self.details_view.setObjectName("certificateDetails")
        self.details_view.setPlainText(
            summary.summary_text()
            if summary is not None
            else operator_text.certificate_unreadable_text(fingerprint)
        )
        self.details_view.setMinimumHeight(120)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Yes | QDialogButtonBox.StandardButton.No, self
        )
        approve = self.buttons.button(QDialogButtonBox.StandardButton.Yes)
        approve.setText("Approve and connect")
        refuse = self.buttons.button(QDialogButtonBox.StandardButton.No)
        refuse.setText("Refuse")
        refuse.setDefault(True)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(self.prompt_label)
        layout.addWidget(self.details_view)
        layout.addWidget(self.buttons)


def ask_certificate_approval(
    parent: QWidget | None,
    summary: CertificateSummary | None,
    fingerprint: str,
    endpoint_url: str,
) -> bool:
    """The one place that asks; module-level so a test can stub the dialog."""
    dialog = CertificateApprovalDialog(summary, fingerprint, endpoint_url, parent)
    return dialog.exec() == QDialog.DialogCode.Accepted


__all__ = ["CertificateApprovalDialog", "ask_certificate_approval"]
