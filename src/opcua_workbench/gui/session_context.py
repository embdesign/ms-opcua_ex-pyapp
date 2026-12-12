"""One session's GUI-facing facts.

A page reads connection state and the selected node from here; it never reads the
service object across the thread boundary.
"""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from ..models import ConnectionInfo
from ..opcua import WorkbenchService


class SessionContext(QObject):
    """Session identity, connection facts and the shared node selection."""

    connection_changed = Signal(object)  # ConnectionInfo | None
    selection_changed = Signal(str)

    def __init__(self, session_id: str, service: WorkbenchService, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.session_id = session_id
        self.service = service
        self._connection: ConnectionInfo | None = None
        self._selected_node = ""

    # -- connection -------------------------------------------------------
    @property
    def connection(self) -> ConnectionInfo | None:
        return self._connection

    @property
    def is_connected(self) -> bool:
        return self._connection is not None

    def set_connection(self, connection: ConnectionInfo | None) -> None:
        self._connection = connection
        if connection is None:
            self.set_selected_node("")
        self.connection_changed.emit(connection)

    def label(self) -> str:
        if self._connection is None:
            return "Not connected"
        return self._connection.headline()

    # -- selection --------------------------------------------------------
    @property
    def selected_node(self) -> str:
        return self._selected_node

    def set_selected_node(self, node_id: str) -> None:
        cleaned = str(node_id or "")
        if cleaned == self._selected_node:
            return
        self._selected_node = cleaned
        self.selection_changed.emit(cleaned)
