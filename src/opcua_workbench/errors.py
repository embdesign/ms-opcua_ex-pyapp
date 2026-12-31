"""Exception hierarchy.

Every error the workbench raises on purpose derives from :class:`WorkbenchError`,
so a GUI boundary can distinguish an explained failure from an unexpected one.
The hierarchy is Qt-free and asyncua-free; the protocol layer maps asyncua
exceptions onto it.
"""

from __future__ import annotations


class WorkbenchError(Exception):
    """Base class for explained failures."""


class ConfigurationError(WorkbenchError):
    """A settings, trust-store or layout document is invalid or unusable."""


class ProjectError(WorkbenchError):
    """A project document is malformed, newer than this build, or refuses secrets."""


class ConnectionFailedError(WorkbenchError):
    """The endpoint could not be reached, discovered or authenticated."""


class SecurityError(WorkbenchError):
    """An endpoint, certificate or identity decision was refused."""


class InvalidNodeIdError(WorkbenchError):
    """User input is not a NodeId this client can address."""


class BrowseError(WorkbenchError):
    """A browse request failed or returned an unusable result."""


class ExportError(WorkbenchError):
    """A document could not be built or written, or has an unsupported format."""


class SequenceError(WorkbenchError):
    """A sequence document is malformed, newer than this build, or asks for a step this build cannot run."""


class FileTransferError(WorkbenchError):
    """A device-file transfer could not be started or did not complete."""
