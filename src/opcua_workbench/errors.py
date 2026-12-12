"""Typed errors used across the application.

Every error carries a human-readable message that is safe to show in the GUI
and to write into a log file. No secret (password, private key material) is
ever embedded in these messages.
"""

from __future__ import annotations


class OpcUaWorkbenchError(Exception):
    """Base class for all application errors."""


class NotConnectedError(OpcUaWorkbenchError):
    """Raised when an operation requires an active session but none exists."""


class ConnectionFailedError(OpcUaWorkbenchError):
    """Raised when a session could not be established."""


class EndpointNotAdvertisedError(OpcUaWorkbenchError):
    """Raised when the requested security policy/mode is not advertised.

    Deliberately fatal: the application never silently falls back to a weaker
    security configuration.
    """


class CertificateApprovalRequiredError(OpcUaWorkbenchError):
    """Raised when a secure connection needs an explicitly approved certificate."""


class CertificateRejectedError(OpcUaWorkbenchError):
    """Raised when the user (or the trust store policy) rejects a certificate."""


class InvalidNodeIdError(OpcUaWorkbenchError):
    """Raised when a NodeId string cannot be parsed."""


class ExportError(OpcUaWorkbenchError):
    """Raised when a snapshot could not be written."""


class MonitorNotActiveError(OpcUaWorkbenchError):
    """Raised when a monitored-item operation needs a running subscription."""


class FileTransferError(OpcUaWorkbenchError):
    """Raised when a device-file transfer cannot be prepared, opened or completed.

    The message names the step that failed and the StatusCode the server
    returned; a transfer is never retried and never resumed automatically.
    """


class RecordingError(OpcUaWorkbenchError):
    """Raised when a recording cannot be started, closed or written as asked.

    The message names the state that made the request impossible; a recording
    failure is reported, never retried silently.
    """


class RecordingFormatError(RecordingError):
    """Raised when a recording file is foreign or written by a newer build."""