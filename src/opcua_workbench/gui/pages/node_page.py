"""Node management: preview one add or delete, confirm it, and see what came back.

The page is a thin front end over ``opcua/node_management.py``: previews go through
``WorkbenchService.node_add_preview``/``node_delete_preview`` (which read only and
send nothing) and sends go through ``add_node``/``delete_node`` with a named
authority. Like every guarded surface it stays behind the default-off
guarded-operations master enable and asks for its own confirmation.
"""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ... import operator_text
from ...config import AppSettings
from ...models import (
    NODE_DATA_TYPE_NAMES,
    SUPPORTED_NODE_CLASSES,
    NodeAddPreview,
    NodeAddResult,
    NodeDeletePreview,
    NodeDeleteResult,
    WriteAuthority,
)
from ..async_runner import AsyncRunner, TaskHandle
from ..session_context import SessionContext
from ..session_manager import SessionManager
from ..tab_notice import TabNotice
from .binding import bind_context

SUMMARY = "Preview adding or deleting one node, confirm it, and see what the server answered."
DETAIL = (
    "Nothing is sent without the guarded-operations master enable and this page's own "
    "confirmation. An add creates one Object or Variable with an explicit NodeId and a built-in "
    "scalar DataType; a delete removes one node in a server namespace and does not delete its "
    "children. One send, never retried, never rolled back."
)


def ask_confirmation(parent: QWidget, title: str, text: str) -> bool:
    """The one confirmation dialog of this page (module-level so a test can stub it)."""
    from PySide6.QtWidgets import QMessageBox

    answer = QMessageBox.question(
        parent,
        title,
        text,
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return answer == QMessageBox.StandardButton.Yes


class NodePage(QWidget):
    """One add preview, one delete preview, two confirmed sends and the master enable."""

    status_changed = Signal(str)

    def __init__(
        self,
        runner: AsyncRunner,
        manager: SessionManager,
        settings: AppSettings,
        parent: QWidget | None = None,
        *,
        context: SessionContext | None = None,
        tap_provider=None,
    ) -> None:
        super().__init__(parent)
        self._runner = runner
        self._manager = manager
        self._settings = settings
        self._context: SessionContext | None = None
        self._add_preview: NodeAddPreview | None = None
        self._delete_preview: NodeDeletePreview | None = None
        self._handle: TaskHandle | None = None
        self._tap_provider = tap_provider

        notice = TabNotice(SUMMARY, DETAIL, self)

        self.guard_label = QLabel(operator_text.node_management_disabled_text(), self)
        self.guard_label.setObjectName("mutedLabel")
        self.guard_label.setWordWrap(True)

        content = QWidget(self)
        layout = QVBoxLayout(content)
        layout.addWidget(notice)
        layout.addWidget(self.guard_label)

        # -- add a node ---------------------------------------------------
        self.parent_edit = QLineEdit(content)
        self.parent_edit.setPlaceholderText("Parent node, e.g. ns=2;s=Line1")
        self.browse_edit = QLineEdit(content)
        self.browse_edit.setPlaceholderText("Browse name, e.g. NewValve")
        self.class_combo = QComboBox(content)
        self.class_combo.addItems(SUPPORTED_NODE_CLASSES)
        self.class_combo.currentTextChanged.connect(self._on_class_changed)
        self.requested_edit = QLineEdit(content)
        self.requested_edit.setPlaceholderText("Requested NodeId (required), e.g. ns=2;s=NewValve")
        self.data_type_combo = QComboBox(content)
        self.data_type_combo.addItems(NODE_DATA_TYPE_NAMES)
        self.data_type_combo.setCurrentText("Double")
        self.value_edit = QLineEdit(content)
        self.value_edit.setPlaceholderText("Initial scalar value, typed from the DataType")
        self.add_preview_button = QPushButton("Read preview", content)
        self.add_preview_button.clicked.connect(self.preview_add)
        self.add_button = QPushButton("Add once…", content)
        self.add_button.clicked.connect(self.add)
        self.add_preview_label = QLabel("No preview yet.", content)
        self.add_preview_label.setObjectName("mutedLabel")
        self.add_preview_label.setWordWrap(True)

        add_form = QFormLayout()
        add_form.addRow("Parent", self.parent_edit)
        add_form.addRow("Browse name", self.browse_edit)
        add_form.addRow("Class", self.class_combo)
        add_form.addRow("Requested NodeId", self.requested_edit)
        add_form.addRow("DataType", self.data_type_combo)
        add_form.addRow("Initial value", self.value_edit)
        add_buttons = QHBoxLayout()
        add_buttons.addWidget(self.add_preview_button)
        add_buttons.addWidget(self.add_button)
        add_buttons.addStretch(1)
        add_box = QGroupBox("Add a node", content)
        add_layout = QVBoxLayout(add_box)
        add_layout.addLayout(add_form)
        add_layout.addLayout(add_buttons)
        add_layout.addWidget(self.add_preview_label)

        # -- delete a node ------------------------------------------------
        self.node_edit = QLineEdit(content)
        self.node_edit.setPlaceholderText("Node to delete, e.g. ns=2;s=NewValve")
        self.delete_preview_button = QPushButton("Read preview", content)
        self.delete_preview_button.clicked.connect(self.preview_delete)
        self.delete_button = QPushButton("Delete once…", content)
        self.delete_button.clicked.connect(self.delete)
        self.delete_preview_label = QLabel("No preview yet.", content)
        self.delete_preview_label.setObjectName("mutedLabel")
        self.delete_preview_label.setWordWrap(True)

        delete_row = QHBoxLayout()
        delete_row.addWidget(QLabel("Node", content))
        delete_row.addWidget(self.node_edit, 1)
        delete_row.addWidget(self.delete_preview_button)
        delete_row.addWidget(self.delete_button)
        delete_box = QGroupBox("Delete a node", content)
        delete_layout = QVBoxLayout(delete_box)
        delete_layout.addLayout(delete_row)
        delete_layout.addWidget(self.delete_preview_label)

        self.result_view = QPlainTextEdit(content)
        self.result_view.setReadOnly(True)
        self.result_view.setPlaceholderText("What the server answered appears here.")
        self.result_view.setMinimumHeight(90)

        self.status_label = QLabel("Pick a node, read a preview, then send.", content)
        self.status_label.setObjectName("mutedLabel")
        self.status_label.setWordWrap(True)

        layout.addWidget(add_box)
        layout.addWidget(delete_box)
        layout.addWidget(QLabel("Result", content))
        layout.addWidget(self.result_view, 1)
        layout.addWidget(self.status_label)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(content)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

        bind_context(self, manager, context)
        self._on_class_changed(self.class_combo.currentText())
        self.refresh_master_enable()

    # -- facts -------------------------------------------------------------
    def add_preview_state(self) -> NodeAddPreview | None:
        return self._add_preview

    def delete_preview_state(self) -> NodeDeletePreview | None:
        return self._delete_preview

    def master_enabled(self) -> bool:
        return bool(self._settings.guarded_operations_enabled)

    def set_context(self, context: SessionContext | None) -> None:
        self._context = context

    def _connected(self) -> bool:
        context = self._manager.active
        return context is not None and context.is_connected

    # -- the guard ----------------------------------------------------------
    def refresh_master_enable(self) -> None:
        """Follow the setting: previews always work, sends only when it is on."""
        enabled = self.master_enabled()
        self.add_button.setEnabled(enabled)
        self.delete_button.setEnabled(enabled)
        self.guard_label.setVisible(not enabled)
        if enabled:
            self.guard_label.setText("")
        else:
            self.guard_label.setText(operator_text.node_management_disabled_text())

    def _on_class_changed(self, text: str) -> None:
        variable = text == "Variable"
        self.data_type_combo.setEnabled(variable)
        self.value_edit.setEnabled(variable)
        if not variable:
            self.data_type_combo.setCurrentText("Double")
            self.value_edit.clear()

    def _audit(self, operation: str, outcome: str, detail: str = "") -> None:
        tap = self._tap_provider() if self._tap_provider is not None else None
        if tap is not None:
            tap.note_audit(operation, outcome, detail)

    def _submit(self, factory, on_done, on_error) -> None:
        self._handle = self._runner.submit(factory, on_done=on_done, on_error=on_error)

    # -- add ----------------------------------------------------------------
    def preview_add(self) -> bool:
        parent_id = self.parent_edit.text().strip()
        browse_name = self.browse_edit.text().strip()
        if not parent_id or not browse_name:
            self._set_status("Name the parent node and the browse name before previewing.")
            return False
        if not self._connected():
            self._set_status("Connect a session before previewing a node change.")
            return False
        context = self._manager.active
        assert context is not None
        node_class = self.class_combo.currentText()
        requested_id = self.requested_edit.text().strip()
        data_type_name = self.data_type_combo.currentText()
        value_text = self.value_edit.text()

        async def factory() -> NodeAddPreview:
            return await context.service.node_add_preview(
                parent_id=parent_id,
                browse_name=browse_name,
                node_class=node_class,
                requested_id=requested_id,
                data_type_name=data_type_name,
                value_text=value_text,
            )

        self._submit(factory, on_done=self._on_add_preview, on_error=self._on_error)
        return True

    def _on_add_preview(self, preview: NodeAddPreview) -> None:
        self._add_preview = preview
        self.add_preview_label.setText(self._preview_text(preview.describe(), preview.warnings))
        if preview.problem:
            self._set_status(f"The node cannot be added: {preview.problem}")
        else:
            self._set_status("Preview ready; nothing has been sent.")

    def add(self) -> bool:
        if not self.master_enabled():
            self._refuse_guarded("node add")
            return False
        preview = self._add_preview
        if preview is None:
            self._set_status("Read a preview first; this page never adds an unvalidated node.")
            return False
        if not preview.can_send:
            self._set_status(f"The node cannot be added: {preview.problem}")
            return False
        if not ask_confirmation(
            self,
            "Add this node?",
            operator_text.node_add_confirmation(
                preview.node_class,
                preview.qualified_browse_name(),
                preview.parent_id,
                preview.requested_id,
            ),
        ):
            self._set_status("Nothing was sent: the node add was not confirmed.")
            return False
        context = self._manager.active
        assert context is not None
        authority = WriteAuthority("operator-dialog", "Node management page")

        async def factory() -> NodeAddResult:
            return await context.service.add_node(preview, authorization=authority)

        self._submit(factory, on_done=self._on_added, on_error=self._on_error)
        return True

    def _on_added(self, result: NodeAddResult) -> None:
        self.result_view.setPlainText(result.describe())
        self._audit("node-add", result.outcome.value, result.describe())
        self._set_status(f"{result.outcome.text}.")
        self._add_preview = None
        self.add_preview_label.setText("No preview yet.")

    # -- delete -------------------------------------------------------------
    def preview_delete(self) -> bool:
        node_id = self.node_edit.text().strip()
        if not node_id:
            self._set_status("Name the node to delete before previewing.")
            return False
        if not self._connected():
            self._set_status("Connect a session before previewing a node change.")
            return False
        context = self._manager.active
        assert context is not None

        async def factory() -> NodeDeletePreview:
            return await context.service.node_delete_preview(node_id)

        self._submit(factory, on_done=self._on_delete_preview, on_error=self._on_error)
        return True

    def _on_delete_preview(self, preview: NodeDeletePreview) -> None:
        self._delete_preview = preview
        self.delete_preview_label.setText(
            self._preview_text(preview.describe(), preview.warnings)
        )
        if preview.problem:
            self._set_status(f"The node cannot be deleted: {preview.problem}")
        else:
            self._set_status("Preview ready; nothing has been sent.")

    def delete(self) -> bool:
        if not self.master_enabled():
            self._refuse_guarded("node delete")
            return False
        preview = self._delete_preview
        if preview is None:
            self._set_status("Read a preview first; this page never deletes an unchecked node.")
            return False
        if not preview.can_send:
            self._set_status(f"The node cannot be deleted: {preview.problem}")
            return False
        if not ask_confirmation(
            self,
            "Delete this node?",
            operator_text.node_delete_confirmation(preview.node_id, preview.child_count),
        ):
            self._set_status("Nothing was sent: the node delete was not confirmed.")
            return False
        context = self._manager.active
        assert context is not None
        authority = WriteAuthority("operator-dialog", "Node management page")

        async def factory() -> NodeDeleteResult:
            return await context.service.delete_node(preview, authorization=authority)

        self._submit(factory, on_done=self._on_deleted, on_error=self._on_error)
        return True

    def _on_deleted(self, result: NodeDeleteResult) -> None:
        self.result_view.setPlainText(result.describe())
        self._audit("node-delete", result.outcome.value, result.describe())
        self._set_status(f"{result.outcome.text}.")
        self._delete_preview = None
        self.delete_preview_label.setText("No preview yet.")

    # -- helpers ------------------------------------------------------------
    @staticmethod
    def _preview_text(description: str, warnings: tuple[str, ...]) -> str:
        if not warnings:
            return description
        return description + "\n" + "\n".join(f"Note: {warning}" for warning in warnings)

    def _refuse_guarded(self, operation: str) -> None:
        text = operator_text.guarded_operation_skipped_text(operation)
        self._audit("guarded-operation", "skipped", f"{operation}: guarded operations are off")
        self._set_status(text)

    def _on_error(self, exc: BaseException) -> None:
        self._set_status(f"The request failed: {exc}")

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)
        self.status_changed.emit(text)

    def shutdown(self) -> None:
        if self._handle is not None and self._handle.is_active:
            self._handle.cancel()


__all__ = ["NodePage", "ask_confirmation"]
