"""Write & call: the one guarded surface for a value, metadata or method change.

The page is a thin front end over the single write path: it previews through
``WorkbenchService.write_preview``/``metadata_write_preview``/``call_preview``/
``restore_preview``/``file_write_preview`` (which send nothing) and sends through
``write_node_value``/``write_node_metadata``/``invoke_method``/``restore_node_value``/
``write_device_file`` with a named authority.

Every send sits behind the **guarded-operations master enable**
(``AppSettings.guarded_operations_enabled``, off by default). While it is off the
send buttons are disabled, a banner names the setting, a programmatic send still
refuses, and a ``guarded-operation``/``skipped`` audit row is recorded. Each send
still asks for its own confirmation with the text in ``operator_text.py``.

The one **explicit restore** is offered for the value a confirmed value write
replaced: it is previewed (which reads the node again), confirmed separately and
sent once through the same write path. Nothing is ever restored automatically.
"""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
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
    METADATA_ATTRIBUTES,
    CallPreview,
    CallResult,
    DeviceFileRead,
    DeviceFileWritePreview,
    DeviceFileWriteResult,
    MetadataPreview,
    MetadataResult,
    RestorePreview,
    WriteAuthority,
    WritePreview,
    WriteResult,
    isoformat,
    utc_now,
)
from ..async_runner import AsyncRunner, TaskHandle
from ..session_context import SessionContext
from ..session_manager import SessionManager
from ..tab_notice import TabNotice
from .binding import bind_context

SUMMARY = "Preview one value, metadata or method change, confirm it, and see what came back."
DETAIL = (
    "Nothing is sent without the guarded-operations master enable and this page's own confirmation. "
    "A value is typed from the node's own DataType; a metadata write changes Description, "
    "DisplayName or BrowseName; a method's arguments are typed from its InputArguments. Every "
    "attribute is read back afterwards as evidence. One send, never retried, never rolled back. "
    "A device file is one bounded sequence of FileType method calls: reading it stores nothing on "
    "the device, writing it is guarded here and reads a bounded prefix back. After a confirmed "
    "value write the value the node held before it is offered as an explicit restore — its own "
    "preview, its own confirmation and its own single send; nothing is restored automatically."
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


class WritePage(QWidget):
    """Five previews, their confirmed sends, and the master enable in between."""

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
        self._preview: WritePreview | None = None
        self._metadata_preview: MetadataPreview | None = None
        self._call_preview: CallPreview | None = None
        self._file_preview: DeviceFileWritePreview | None = None
        self._file_read: DeviceFileRead | None = None
        # The value the node held before the last confirmed write: node, restorable
        # text and when it was read. ``None`` until a write has been sent.
        self._restore_candidate: tuple[str, str, str] | None = None
        self._pending_restore: tuple[str, str, str] | None = None
        self._restore_preview: RestorePreview | None = None
        self._handle: TaskHandle | None = None
        self._tap_provider = tap_provider

        notice = TabNotice(SUMMARY, DETAIL, self)

        self.guard_label = QLabel(operator_text.guarded_operations_disabled_text(), self)
        self.guard_label.setObjectName("mutedLabel")
        self.guard_label.setWordWrap(True)

        # -- value write --------------------------------------------------
        self.node_edit = QLineEdit(self)
        self.node_edit.setPlaceholderText("Node to write, e.g. ns=2;s=Setpoint")
        self.value_edit = QLineEdit(self)
        self.value_edit.setPlaceholderText("Value to write, typed from the node's DataType")
        self.preview_button = QPushButton("Read preview", self)
        self.preview_button.clicked.connect(self.preview)
        self.send_button = QPushButton("Write once…", self)
        self.send_button.clicked.connect(self.send)
        self.preview_label = QLabel("No preview yet.", self)
        self.preview_label.setObjectName("mutedLabel")
        self.preview_label.setWordWrap(True)
        self.result_view = QPlainTextEdit(self)
        self.result_view.setReadOnly(True)
        self.result_view.setPlaceholderText("What the server answered appears here.")
        self.result_view.setMinimumHeight(90)

        value_row = QHBoxLayout()
        value_row.addWidget(QLabel("Node", self))
        value_row.addWidget(self.node_edit, 1)
        value_row.addWidget(QLabel("Value", self))
        value_row.addWidget(self.value_edit, 1)
        value_row.addWidget(self.preview_button)
        value_row.addWidget(self.send_button)

        value_box = QGroupBox("Value write", self)
        value_layout = QVBoxLayout(value_box)
        value_layout.addLayout(value_row)
        value_layout.addWidget(self.preview_label)

        # -- explicit restore of the value a confirmed write replaced ------
        self.restore_label = QLabel(
            "No previous value yet: a confirmed value write records what the node held before it.",
            self,
        )
        self.restore_label.setObjectName("mutedLabel")
        self.restore_label.setWordWrap(True)
        self.restore_preview_button = QPushButton("Preview restore", self)
        self.restore_preview_button.clicked.connect(self.preview_restore)
        self.restore_send_button = QPushButton("Restore once…", self)
        self.restore_send_button.clicked.connect(self.restore)
        self.restore_preview_label = QLabel("No restore preview yet.", self)
        self.restore_preview_label.setObjectName("mutedLabel")
        self.restore_preview_label.setWordWrap(True)
        restore_row = QHBoxLayout()
        restore_row.addWidget(self.restore_label, 1)
        restore_row.addWidget(self.restore_preview_button)
        restore_row.addWidget(self.restore_send_button)
        value_layout.addLayout(restore_row)
        value_layout.addWidget(self.restore_preview_label)

        # -- method call --------------------------------------------------
        self.object_edit = QLineEdit(self)
        self.object_edit.setPlaceholderText("Object node, e.g. ns=2;s=Device")
        self.method_edit = QLineEdit(self)
        self.method_edit.setPlaceholderText("Method node, e.g. ns=2;s=Device/Reset")
        self.arguments_edit = QPlainTextEdit(self)
        self.arguments_edit.setPlaceholderText("One argument per line, in the method's own order")
        self.arguments_edit.setMinimumHeight(60)
        self.call_preview_button = QPushButton("Read preview", self)
        self.call_preview_button.clicked.connect(self.preview_call)
        self.call_button = QPushButton("Call once…", self)
        self.call_button.clicked.connect(self.call)
        self.call_preview_label = QLabel("No preview yet.", self)
        self.call_preview_label.setObjectName("mutedLabel")
        self.call_preview_label.setWordWrap(True)

        object_row = QHBoxLayout()
        object_row.addWidget(QLabel("Object", self))
        object_row.addWidget(self.object_edit, 1)
        object_row.addWidget(QLabel("Method", self))
        object_row.addWidget(self.method_edit, 1)

        call_row = QHBoxLayout()
        call_row.addWidget(self.arguments_edit, 1)
        call_row.addWidget(self.call_preview_button)
        call_row.addWidget(self.call_button)

        call_box = QGroupBox("Method call", self)
        call_layout = QVBoxLayout(call_box)
        call_layout.addLayout(object_row)
        call_layout.addLayout(call_row)
        call_layout.addWidget(self.call_preview_label)

        # -- metadata write -----------------------------------------------
        self.metadata_node_edit = QLineEdit(self)
        self.metadata_node_edit.setPlaceholderText("Node whose metadata to write")
        self.metadata_attribute_combo = QComboBox(self)
        self.metadata_attribute_combo.addItems(METADATA_ATTRIBUTES)
        self.metadata_value_edit = QLineEdit(self)
        self.metadata_value_edit.setPlaceholderText("New Description/DisplayName text, or Name / ns:Name")
        self.metadata_preview_button = QPushButton("Read preview", self)
        self.metadata_preview_button.clicked.connect(self.preview_metadata)
        self.metadata_write_button = QPushButton("Write once…", self)
        self.metadata_write_button.clicked.connect(self.write_metadata)
        self.metadata_preview_label = QLabel("No preview yet.", self)
        self.metadata_preview_label.setObjectName("mutedLabel")
        self.metadata_preview_label.setWordWrap(True)

        metadata_row = QHBoxLayout()
        metadata_row.addWidget(QLabel("Node", self))
        metadata_row.addWidget(self.metadata_node_edit, 1)
        metadata_row.addWidget(QLabel("Attribute", self))
        metadata_row.addWidget(self.metadata_attribute_combo)
        metadata_row.addWidget(QLabel("New value", self))
        metadata_row.addWidget(self.metadata_value_edit, 1)
        metadata_row.addWidget(self.metadata_preview_button)
        metadata_row.addWidget(self.metadata_write_button)
        metadata_box = QGroupBox("Metadata write", self)
        metadata_layout = QVBoxLayout(metadata_box)
        metadata_layout.addLayout(metadata_row)
        metadata_layout.addWidget(self.metadata_preview_label)

        # -- device file (OPC UA Part 20 FileType) -------------------------
        self.file_node_edit = QLineEdit(self)
        self.file_node_edit.setPlaceholderText("FileType object, e.g. ns=2;s=DeviceFile")
        self.file_read_button = QPushButton("Read file", self)
        self.file_read_button.clicked.connect(self.read_file)
        self.file_content_edit = QPlainTextEdit(self)
        self.file_content_edit.setPlaceholderText(
            "File content to write; a read fills this with what the device answered"
        )
        self.file_content_edit.setMinimumHeight(80)
        self.file_preview_button = QPushButton("Read preview", self)
        self.file_preview_button.clicked.connect(self.preview_file)
        self.file_write_button = QPushButton("Write once…", self)
        self.file_write_button.clicked.connect(self.write_file)
        self.file_preview_label = QLabel("No preview yet.", self)
        self.file_preview_label.setObjectName("mutedLabel")
        self.file_preview_label.setWordWrap(True)

        file_row = QHBoxLayout()
        file_row.addWidget(QLabel("Object", self))
        file_row.addWidget(self.file_node_edit, 1)
        file_row.addWidget(self.file_read_button)
        file_row.addWidget(self.file_preview_button)
        file_row.addWidget(self.file_write_button)
        file_box = QGroupBox("Device file (FileType)", self)
        file_layout = QVBoxLayout(file_box)
        file_layout.addLayout(file_row)
        file_layout.addWidget(self.file_content_edit)
        file_layout.addWidget(self.file_preview_label)

        self.status_label = QLabel("Pick a node, read a preview, then send.", self)
        self.status_label.setObjectName("mutedLabel")
        self.status_label.setWordWrap(True)

        content = QWidget(self)
        layout = QVBoxLayout(content)
        layout.addWidget(notice)
        layout.addWidget(self.guard_label)
        layout.addWidget(value_box)
        layout.addWidget(metadata_box)
        layout.addWidget(call_box)
        layout.addWidget(file_box)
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
        self.refresh_master_enable()

    # -- facts -------------------------------------------------------------
    def preview_state(self) -> WritePreview | None:
        return self._preview

    def metadata_preview_state(self) -> MetadataPreview | None:
        return self._metadata_preview

    def call_preview_state(self) -> CallPreview | None:
        return self._call_preview

    def file_preview_state(self) -> DeviceFileWritePreview | None:
        return self._file_preview

    def file_read_state(self) -> DeviceFileRead | None:
        return self._file_read

    def restore_preview_state(self) -> RestorePreview | None:
        return self._restore_preview

    def restore_candidate(self) -> tuple[str, str, str] | None:
        return self._restore_candidate

    def master_enabled(self) -> bool:
        return bool(self._settings.guarded_operations_enabled)

    def set_context(self, context: SessionContext | None) -> None:
        self._context = context

    # -- the guard ----------------------------------------------------------
    def refresh_master_enable(self) -> None:
        """Follow the setting: previews always work, sends only when it is on."""
        enabled = self.master_enabled()
        self.send_button.setEnabled(enabled)
        self.metadata_write_button.setEnabled(enabled)
        self.call_button.setEnabled(enabled)
        self.file_write_button.setEnabled(enabled)
        self._refresh_restore_button()
        self.guard_label.setVisible(not enabled)
        if enabled:
            self.guard_label.setText("")
        else:
            self.guard_label.setText(operator_text.guarded_operations_disabled_text())

    def _refresh_restore_button(self) -> None:
        """A restore needs the master enable and a previous value that was recorded."""
        self.restore_send_button.setEnabled(
            self.master_enabled() and self._restore_candidate is not None
        )

    def _connected(self) -> bool:
        context = self._manager.active
        return context is not None and context.is_connected

    def _audit(self, operation: str, outcome: str, detail: str = "") -> None:
        """Record the operator action on this session's recording, if one is open."""
        tap = self._tap_provider() if self._tap_provider is not None else None
        if tap is not None:
            tap.note_audit(operation, outcome, detail)

    def _submit(self, factory, on_done, on_error) -> None:
        self._handle = self._runner.submit(factory, on_done=on_done, on_error=on_error)

    # -- value write --------------------------------------------------------
    def preview(self) -> bool:
        node_id = self.node_edit.text().strip()
        if not node_id:
            self._set_status("Name the node to write before previewing.")
            return False
        if not self._connected():
            self._set_status("Connect a session before previewing a write.")
            return False
        context = self._manager.active
        assert context is not None
        text = self.value_edit.text()

        async def factory() -> WritePreview:
            return await context.service.write_preview(node_id, text)

        self._submit(factory, on_done=self._on_preview, on_error=self._on_error)
        return True

    def _on_preview(self, preview: WritePreview) -> None:
        self._preview = preview
        self.preview_label.setText(preview.describe())
        if preview.problem:
            self._set_status(f"The value cannot be sent: {preview.problem}")
        else:
            self._set_status("Preview ready; nothing has been sent.")

    def send(self) -> bool:
        if not self.master_enabled():
            self._refuse_guarded("write")
            return False
        preview = self._preview
        if preview is None:
            self._set_status("Read a preview first; this page never sends an untyped value.")
            return False
        if not preview.can_send:
            self._set_status(f"The value cannot be sent: {preview.problem}")
            return False
        if not ask_confirmation(
            self,
            "Write this value?",
            operator_text.write_value_confirmation(
                preview.node_id, preview.current_text, preview.new_text
            ),
        ):
            self._set_status("Nothing was sent: the write was not confirmed.")
            return False
        context = self._manager.active
        assert context is not None
        authority = WriteAuthority("operator-dialog", "Write & call page")
        self._pending_restore = self._restore_record(preview)

        async def factory() -> WriteResult:
            return await context.service.write_node_value(preview, authorization=authority)

        self._submit(factory, on_done=self._on_written, on_error=self._on_error)
        return True

    @staticmethod
    def _restore_record(preview: WritePreview) -> tuple[str, str, str] | None:
        """What a restore would write back, or ``None`` when the value cannot be typed."""
        if not preview.restorable_text:
            return None
        return (preview.node_id, preview.restorable_text, isoformat(utc_now()) or "")

    def _on_written(self, result: WriteResult) -> None:
        self.result_view.setPlainText(result.describe())
        self._audit("write", result.outcome.value, result.describe())
        self._set_status(f"{result.outcome.text}.")
        self._preview = None
        pending = self._pending_restore
        self._pending_restore = None
        if result.wrote and pending is not None:
            self._restore_candidate = pending
            node_id, previous_text, read_at = pending
            self.restore_label.setText(
                f"Previous value of {node_id}: {previous_text!r} (read {read_at})."
            )
        else:
            self._restore_candidate = None
            self.restore_label.setText(
                "No previous value yet: a confirmed value write records what the node held "
                "before it."
            )
        self._restore_preview = None
        self.restore_preview_label.setText("No restore preview yet.")
        self._refresh_restore_button()

    # -- explicit restore ---------------------------------------------------
    def preview_restore(self) -> bool:
        """Read the node again and type the value the last confirmed write replaced."""
        candidate = self._restore_candidate
        if candidate is None:
            self._set_status(
                "No previous value is known yet; a confirmed value write records what the "
                "node held before it."
            )
            return False
        if not self._connected():
            self._set_status("Connect a session before previewing a restore.")
            return False
        node_id, previous_text, read_at = candidate
        context = self._manager.active
        assert context is not None

        async def factory() -> RestorePreview:
            return await context.service.restore_preview(
                node_id, previous_text, previous_source=read_at
            )

        self._submit(factory, on_done=self._on_restore_preview, on_error=self._on_error)
        return True

    def _on_restore_preview(self, preview: RestorePreview) -> None:
        self._restore_preview = preview
        text = preview.describe()
        if preview.write.warnings:
            text += "\n" + "\n".join(f"Note: {warning}" for warning in preview.write.warnings)
        self.restore_preview_label.setText(text)
        if preview.problem:
            self._set_status(f"The value cannot be restored: {preview.problem}")
        else:
            self._set_status("Restore preview ready; nothing has been sent.")

    def restore(self) -> bool:
        """Write the recorded previous value back once, after its own confirmation."""
        if not self.master_enabled():
            self._refuse_guarded("restore")
            return False
        preview = self._restore_preview
        if preview is None:
            self._set_status("Read a restore preview first; this page never sends an untyped value.")
            return False
        if not preview.can_send:
            self._set_status(f"The value cannot be restored: {preview.problem}")
            return False
        if not ask_confirmation(
            self,
            "Restore the previous value?",
            operator_text.restore_confirmation(
                preview.node_id,
                preview.previous_text,
                preview.write.current_text,
                preview.previous_source,
            ),
        ):
            self._set_status("Nothing was sent: the restore was not confirmed.")
            return False
        context = self._manager.active
        assert context is not None
        authority = WriteAuthority("operator-dialog", "Write & call page (restore)")

        async def factory() -> WriteResult:
            return await context.service.restore_node_value(preview, authorization=authority)

        self._submit(factory, on_done=self._on_restored, on_error=self._on_error)
        return True

    def _on_restored(self, result: WriteResult) -> None:
        self.result_view.setPlainText(result.describe())
        self._audit("restore", result.outcome.value, result.describe())
        self._set_status(f"{result.outcome.text}.")
        self._restore_preview = None
        self._restore_candidate = None
        self.restore_preview_label.setText("No restore preview yet.")
        self.restore_label.setText(
            "No previous value yet: a confirmed value write records what the node held before it."
        )
        self._refresh_restore_button()

    # -- metadata write -----------------------------------------------------
    def preview_metadata(self) -> bool:
        node_id = self.metadata_node_edit.text().strip()
        if not node_id:
            self._set_status("Name the node whose metadata to write before previewing.")
            return False
        if not self._connected():
            self._set_status("Connect a session before previewing a metadata write.")
            return False
        context = self._manager.active
        assert context is not None
        attribute = self.metadata_attribute_combo.currentText()
        text = self.metadata_value_edit.text()

        async def factory() -> MetadataPreview:
            return await context.service.metadata_write_preview(node_id, attribute, text)

        self._submit(factory, on_done=self._on_metadata_preview, on_error=self._on_error)
        return True

    def _on_metadata_preview(self, preview: MetadataPreview) -> None:
        self._metadata_preview = preview
        text = preview.describe()
        if preview.warnings:
            text += "\n" + "\n".join(f"Note: {warning}" for warning in preview.warnings)
        self.metadata_preview_label.setText(text)
        if preview.problem:
            self._set_status(f"The metadata cannot be sent: {preview.problem}")
        else:
            self._set_status("Preview ready; nothing has been sent.")

    def write_metadata(self) -> bool:
        if not self.master_enabled():
            self._refuse_guarded("metadata write")
            return False
        preview = self._metadata_preview
        if preview is None:
            self._set_status("Read a preview first; this page never writes unchecked metadata.")
            return False
        if not preview.can_send:
            self._set_status(f"The metadata cannot be sent: {preview.problem}")
            return False
        if not ask_confirmation(
            self,
            "Write this metadata?",
            operator_text.metadata_write_confirmation(
                preview.node_id, preview.attribute, preview.current_text, preview.new_text
            ),
        ):
            self._set_status("Nothing was sent: the metadata write was not confirmed.")
            return False
        context = self._manager.active
        assert context is not None
        authority = WriteAuthority("operator-dialog", "Write & call page")

        async def factory() -> MetadataResult:
            return await context.service.write_node_metadata(preview, authorization=authority)

        self._submit(factory, on_done=self._on_metadata_written, on_error=self._on_error)
        return True

    def _on_metadata_written(self, result: MetadataResult) -> None:
        self.result_view.setPlainText(result.describe())
        self._audit("metadata-write", result.outcome.value, result.describe())
        self._set_status(f"{result.outcome.text}.")
        self._metadata_preview = None

    # -- method call --------------------------------------------------------
    def preview_call(self) -> bool:
        object_id = self.object_edit.text().strip()
        method_id = self.method_edit.text().strip()
        if not object_id or not method_id:
            self._set_status("Name both the object and the method before previewing.")
            return False
        if not self._connected():
            self._set_status("Connect a session before previewing a call.")
            return False
        arguments = [
            line for line in self.arguments_edit.toPlainText().splitlines() if line.strip()
        ]
        context = self._manager.active
        assert context is not None

        async def factory() -> CallPreview:
            return await context.service.call_preview(object_id, method_id, arguments)

        self._submit(factory, on_done=self._on_call_preview, on_error=self._on_error)
        return True

    def _on_call_preview(self, preview: CallPreview) -> None:
        self._call_preview = preview
        self.call_preview_label.setText(preview.describe())
        if preview.problem:
            self._set_status(f"The call cannot be sent: {preview.problem}")
            return
        notes = " ".join(preview.warnings)
        self._set_status("Preview ready; nothing has been sent." + (f" {notes}" if notes else ""))

    def call(self) -> bool:
        if not self.master_enabled():
            self._refuse_guarded("method call")
            return False
        preview = self._call_preview
        if preview is None:
            self._set_status("Read a preview first; this page never calls an untyped method.")
            return False
        if not preview.can_send:
            self._set_status(f"The call cannot be sent: {preview.problem}")
            return False
        arguments = ", ".join(preview.argument_texts)
        if not ask_confirmation(
            self,
            "Call this method?",
            operator_text.method_call_confirmation(preview.object_id, preview.method_id, arguments),
        ):
            self._set_status("Nothing was sent: the call was not confirmed.")
            return False
        context = self._manager.active
        assert context is not None
        authority = WriteAuthority("operator-dialog", "Write & call page")

        async def factory() -> CallResult:
            return await context.service.invoke_method(preview, authorization=authority)

        self._submit(factory, on_done=self._on_called, on_error=self._on_error)
        return True

    def _on_called(self, result: CallResult) -> None:
        self.result_view.setPlainText(result.describe())
        self._audit("method-call", result.outcome.value, result.describe())
        self._set_status(f"{result.outcome.text}.")
        self._call_preview = None

    # -- device file --------------------------------------------------------
    def read_file(self) -> bool:
        """Read the FileType object once; a read stores nothing, so it is not guarded."""
        object_id = self.file_node_edit.text().strip()
        if not object_id:
            self._set_status("Name the FileType object to read before reading.")
            return False
        if not self._connected():
            self._set_status("Connect a session before reading a device file.")
            return False
        context = self._manager.active
        assert context is not None

        async def factory() -> DeviceFileRead:
            return await context.service.read_device_file(object_id)

        self._submit(factory, on_done=self._on_file_read, on_error=self._on_error)
        return True

    def _on_file_read(self, result: DeviceFileRead) -> None:
        self._file_read = result
        self.result_view.setPlainText(result.describe())
        if result.read:
            self.file_content_edit.setPlainText(result.text())
        self._audit("file-read", result.outcome.value, result.describe())
        self._set_status(f"{result.outcome.text}.")

    def preview_file(self) -> bool:
        object_id = self.file_node_edit.text().strip()
        if not object_id:
            self._set_status("Name the FileType object to write before previewing.")
            return False
        if not self._connected():
            self._set_status("Connect a session before previewing a device-file write.")
            return False
        context = self._manager.active
        assert context is not None
        text = self.file_content_edit.toPlainText()

        async def factory() -> DeviceFileWritePreview:
            return await context.service.file_write_preview(object_id, text)

        self._submit(factory, on_done=self._on_file_preview, on_error=self._on_error)
        return True

    def _on_file_preview(self, preview: DeviceFileWritePreview) -> None:
        self._file_preview = preview
        text = preview.describe()
        if preview.warnings:
            text += "\n" + "\n".join(f"Note: {warning}" for warning in preview.warnings)
        self.file_preview_label.setText(text)
        if preview.problem:
            self._set_status(f"The file cannot be written: {preview.problem}")
        else:
            self._set_status("Preview ready; nothing has been sent.")

    def write_file(self) -> bool:
        if not self.master_enabled():
            self._refuse_guarded("device-file write")
            return False
        preview = self._file_preview
        if preview is None:
            self._set_status("Read a preview first; this page never writes unchecked content.")
            return False
        if not preview.can_send:
            self._set_status(f"The file cannot be written: {preview.problem}")
            return False
        if not ask_confirmation(
            self,
            "Write this device file?",
            operator_text.file_write_confirmation(
                preview.node_id, preview.size, preview.sha256, preview.read_back_bytes
            ),
        ):
            self._set_status("Nothing was sent: the device-file write was not confirmed.")
            return False
        context = self._manager.active
        assert context is not None
        authority = WriteAuthority("operator-dialog", "Write & call page")

        async def factory() -> DeviceFileWriteResult:
            return await context.service.write_device_file(preview, authorization=authority)

        self._submit(factory, on_done=self._on_file_written, on_error=self._on_error)
        return True

    def _on_file_written(self, result: DeviceFileWriteResult) -> None:
        self.result_view.setPlainText(result.describe())
        self._audit("file-write", result.outcome.value, result.describe())
        self._set_status(f"{result.outcome.text}.")
        self._file_preview = None

    # -- helpers ------------------------------------------------------------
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


__all__ = ["WritePage", "ask_confirmation"]
