"""The editor grid: session editors arranged side by side.

The workbench's central area shows *session editors* — one :class:`SessionWorkspace`
per OPC UA session. The grid is a :class:`QSplitter` of :class:`EditorGroup` panes;
each group holds any number of editors as tabs and shows one at a time. That is
the whole "split editors / side-by-side sessions" story: the operator moves the
active editor into a second group (or closes one) and two sessions sit side by
side, each with its own pages, its own subscription and its own Inspector target.

The grid owns **arrangement only**. It never connects, disconnects, subscribes
or shuts anything down: closing a tab emits :attr:`EditorGridController.editor_close_requested`
and the window decides what closing a session means (it goes through
``MainWindow.close_session``, which releases exactly that session's client).
Reparenting an editor between groups moves the widget; it never touches its
service.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QSplitter,
    QStackedWidget,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from ..layouts import PaneState

_logger = logging.getLogger(__name__)


class EditorGroup(QWidget):
    """One pane of the grid: a tab bar over a stack of session editors."""

    #: Emitted with the editor when its tab's close button is pressed. The grid
    #: forwards it; the window decides what closing means.
    close_requested = Signal(QWidget)
    #: Emitted (with ``self``) when this group becomes the active one.
    activated = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.tab_bar = QTabBar(self)
        self.tab_bar.setTabsClosable(True)
        self.tab_bar.setMovable(True)
        self.tab_bar.setExpanding(False)
        self.tab_bar.setDocumentMode(True)
        self.tab_bar.setUsesScrollButtons(True)
        self.tab_bar.currentChanged.connect(self._on_tab_changed)
        self.tab_bar.tabCloseRequested.connect(self._on_close_requested)
        layout.addWidget(self.tab_bar)

        self.stack = QStackedWidget(self)
        layout.addWidget(self.stack, 1)

    # -- editors -------------------------------------------------------------
    def add_editor(self, widget: QWidget, label: str) -> None:
        self.stack.addWidget(widget)
        self.tab_bar.addTab(label)
        if self.stack.count() == 1:
            self.tab_bar.setCurrentIndex(0)

    def remove_editor(self, widget: QWidget) -> None:
        index = self.stack.indexOf(widget)
        if index < 0:
            return
        # The caller owns the widget's lifetime (the window closes the session);
        # removeWidget only detaches it from this layout.
        self.stack.removeWidget(widget)
        self.tab_bar.removeTab(index)

    def set_current(self, widget: QWidget) -> bool:
        index = self.stack.indexOf(widget)
        if index < 0:
            return False
        self.tab_bar.setCurrentIndex(index)
        return True

    def current_editor(self) -> QWidget | None:
        return self.stack.currentWidget()

    def editors(self) -> list[QWidget]:
        return [self.stack.widget(index) for index in range(self.stack.count())]

    def contains(self, widget: QWidget) -> bool:
        return self.stack.indexOf(widget) >= 0

    def set_label(self, widget: QWidget, label: str) -> None:
        index = self.stack.indexOf(widget)
        if index >= 0:
            self.tab_bar.setTabText(index, label)

    # -- signals ---------------------------------------------------------------
    def _on_tab_changed(self, index: int) -> None:
        if index >= 0:
            self.stack.setCurrentIndex(index)
            self.activated.emit(self)

    def _on_close_requested(self, index: int) -> None:
        widget = self.stack.widget(index)
        if widget is not None:
            self.close_requested.emit(widget)


class EditorGridController(QWidget):
    """The central area: splitter panes of tabbed session editors.

    The *active group* is the one the window acts on (and whose current editor
    is the window's active session). Clicking a tab or showing an editor
    activates its group; :meth:`focus_next_group` cycles without the mouse.
    """

    #: Forwarded from the groups: the operator asked to close this editor.
    editor_close_requested = Signal(QWidget)
    #: The editor the window should act on changed (a tab click, a split, a
    #: pane focus change, or an editor being added or removed). May be ``None``
    #: when the last editor left the grid.
    current_editor_changed = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._splitter = QSplitter(Qt.Horizontal, self)
        self._splitter.setChildrenCollapsible(False)
        self._splitter.setHandleWidth(6)
        layout.addWidget(self._splitter, 1)

        self._groups: list[EditorGroup] = []
        self._active_group: EditorGroup | None = None
        self._active_editor: QWidget | None = None

    # -- inspection ----------------------------------------------------------
    @property
    def groups(self) -> list[EditorGroup]:
        return list(self._groups)

    def group_count(self) -> int:
        return len(self._groups)

    def editors(self) -> list[QWidget]:
        return [editor for group in self._groups for editor in group.editors()]

    def current_editor(self) -> QWidget | None:
        return self._active_editor

    def group_of(self, widget: QWidget) -> EditorGroup | None:
        for group in self._groups:
            if group.contains(widget):
                return group
        return None

    # -- editing ---------------------------------------------------------------
    def add_editor(self, widget: QWidget, label: str) -> None:
        """Add an editor to the active group (creating the first group if needed)."""
        group = self._active_group if self._active_group in self._groups else None
        if group is None:
            group = self._new_group()
        group.add_editor(widget, label)
        group.set_current(widget)
        self._set_active(group)

    def remove_editor(self, widget: QWidget) -> None:
        """Detach an editor; drop the group when it becomes empty (never the last)."""
        group = self.group_of(widget)
        if group is None:
            return
        group.remove_editor(widget)
        if not group.editors():
            if len(self._groups) > 1:
                self._drop_group(group)
            else:
                self._set_active(group)

    def show_editor(self, widget: QWidget) -> bool:
        """Activate the editor's group and make it that group's visible editor."""
        group = self.group_of(widget)
        if group is None:
            return False
        group.set_current(widget)
        self._set_active(group)
        return True

    def set_editor_label(self, widget: QWidget, label: str) -> None:
        group = self.group_of(widget)
        if group is not None:
            group.set_label(widget, label)

    def split_right(self) -> bool:
        """Move the active editor into a new group to the right of its pane.

        Returns ``False`` when there is nothing to split (no editor, or the
        editor is already alone in its group — splitting an empty pane would
        only shuffle an empty tab bar).
        """
        group = self._active_group
        editor = group.current_editor() if group is not None else None
        if group is None or editor is None or len(group.editors()) < 2:
            return False
        position = self._groups.index(group)
        label = self._label_for(group, editor)
        new_group = self._new_group(at=position + 1)
        group.remove_editor(editor)
        new_group.add_editor(editor, label)
        new_group.set_current(editor)
        self._set_active(new_group)
        if not group.editors():  # pragma: no cover - guarded by len < 2 above
            self._drop_group(group)
        return True

    def set_orientation(self, horizontal: bool) -> None:
        self._splitter.setOrientation(Qt.Horizontal if horizontal else Qt.Vertical)

    def is_horizontal(self) -> bool:
        return self._splitter.orientation() == Qt.Horizontal

    def toggle_orientation(self) -> bool:
        self.set_orientation(not self.is_horizontal())
        return self.is_horizontal()

    def focus_next_group(self) -> bool:
        """Cycle the active group; returns ``False`` when there is only one."""
        if len(self._groups) < 2:
            return False
        position = self._groups.index(self._active_group) if self._active_group in self._groups else -1
        self._set_active(self._groups[(position + 1) % len(self._groups)])
        return True

    # -- layout state ----------------------------------------------------------
    def capture_panes(self) -> PaneState:
        """Snapshot the arrangement for a named layout (orientation + pane sizes)."""
        return PaneState(
            orientation="horizontal" if self.is_horizontal() else "vertical",
            sizes=[size for size in self._splitter.sizes() if size > 0],
        )

    def apply_panes(self, panes: PaneState | None) -> bool:
        """Restore a captured arrangement; ``False`` when the sizes do not fit.

        The orientation is always applied. The pane sizes only apply when the
        saved arrangement has exactly one size per current pane — a layout
        saved with three panes cannot resize a two-pane grid, and saying so is
        the window's job (the sizes are not silently stretched or padded).
        """
        if panes is None:
            return True
        self.set_orientation(panes.orientation != "vertical")
        if len(panes.sizes) != len(self._groups):
            return False
        self._splitter.setSizes(list(panes.sizes))
        return True

    # -- internals -----------------------------------------------------------
    def _new_group(self, at: int | None = None) -> EditorGroup:
        group = EditorGroup(self)
        group.close_requested.connect(self.editor_close_requested)
        group.activated.connect(self._on_group_activated)
        if at is None or at >= len(self._groups):
            self._splitter.addWidget(group)
            self._groups.append(group)
        else:
            self._splitter.insertWidget(at, group)
            self._groups.insert(at, group)
        return group

    def _drop_group(self, group: EditorGroup) -> None:
        self._groups.remove(group)
        # QSplitter has no removeWidget; reparenting detaches the pane.
        group.setParent(None)
        group.deleteLater()
        fallback = self._groups[-1] if self._groups else None
        if self._active_group is group:
            self._set_active(fallback)

    def _set_active(self, group: EditorGroup | None) -> None:
        editor = group.current_editor() if group is not None else None
        changed = group is not self._active_group or editor is not self._active_editor
        self._active_group = group
        self._active_editor = editor
        if changed:
            self.current_editor_changed.emit(editor)

    def _on_group_activated(self, group: object) -> None:
        if isinstance(group, EditorGroup):
            self._set_active(group)

    def _label_for(self, group: EditorGroup, editor: QWidget) -> str:
        index = group.stack.indexOf(editor)
        return group.tab_bar.tabText(index) if index >= 0 else ""
