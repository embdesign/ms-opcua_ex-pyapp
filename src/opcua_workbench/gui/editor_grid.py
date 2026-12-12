"""The central editor grid: tabbed areas that can be split horizontally or vertically.

Phase 1 keeps the grid in memory. Phase 3 adds serialisation of which editors are
open; the split operation and the per-editor session tag already exist so that
restoring does not need a redesign.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QSplitter, QTabWidget, QWidget

EDITOR_KEY_PROPERTY = "workbench_editor_key"


class EditorArea(QTabWidget):
    """One tabbed area of the grid."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setTabsClosable(True)
        self.setMovable(True)
        self.setDocumentMode(True)
        self.setObjectName("editorArea")


class EditorGrid(QSplitter):
    """A splitter tree with at least one editor area."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setObjectName("editorGrid")
        self.setChildrenCollapsible(False)
        self._editors: dict[str, QWidget] = {}
        self._areas: list[EditorArea] = []
        self._add_area()

    # -- facts ------------------------------------------------------------
    @property
    def areas(self) -> list[EditorArea]:
        return list(self._areas)

    @property
    def active_area(self) -> EditorArea:
        widget = self.focusWidget()
        while widget is not None:
            if isinstance(widget, EditorArea):
                return widget
            widget = widget.parentWidget()
        if self._areas:
            return self._areas[0]
        return self._add_area()

    def has_editor(self, key: str) -> bool:
        return key in self._editors

    def widget_for(self, key: str) -> QWidget | None:
        return self._editors.get(key)

    def editor_keys(self) -> list[str]:
        return list(self._editors)

    # -- mutation ---------------------------------------------------------
    def _add_area(self) -> EditorArea:
        area = EditorArea(self)
        area.tabCloseRequested.connect(self._on_tab_close_requested)
        self.addWidget(area)
        self._areas.append(area)
        return area

    def open_editor(
        self, key: str, title: str, widget: QWidget, *, activate: bool = True
    ) -> QWidget:
        existing = self._editors.get(key)
        if existing is not None:
            if activate:
                self.activate(key)
            return existing
        widget.setProperty(EDITOR_KEY_PROPERTY, key)
        area = self.active_area
        index = area.addTab(widget, title)
        area.setTabToolTip(index, title)
        self._editors[key] = widget
        if activate:
            area.setCurrentIndex(index)
        return widget

    def activate(self, key: str) -> bool:
        widget = self._editors.get(key)
        if widget is None:
            return False
        area = self._area_of(widget)
        if area is None:
            return False
        area.setCurrentWidget(widget)
        area.setFocus()
        return True

    def close_editor(self, key: str) -> bool:
        widget = self._editors.get(key)
        if widget is None:
            return False
        area = self._area_of(widget)
        if area is not None:
            area.removeTab(area.indexOf(widget))
        self._editors.pop(key, None)
        widget.setParent(None)
        widget.deleteLater()
        self._prune_empty_areas()
        return True

    def split(self, orientation: Qt.Orientation) -> EditorArea:
        """Split the active area, returning the new area."""
        active = self.active_area
        if orientation == Qt.Orientation.Horizontal and active.parent() is self:
            area = EditorArea(self)
            area.tabCloseRequested.connect(self._on_tab_close_requested)
            index = self.indexOf(active)
            self.insertWidget(index + 1, area)
            self._areas.append(area)
            self.setSizes([1] * len(self._areas))
            return area

        container = QSplitter(Qt.Orientation.Vertical)
        index = self.indexOf(active) if active.parent() is self else -1
        if index >= 0:
            self.replaceWidget(index, container)
        else:
            parent = active.parentWidget()
            if isinstance(parent, QSplitter):
                parent.replaceWidget(parent.indexOf(active), container)
        container.addWidget(active)
        area = EditorArea(container)
        area.tabCloseRequested.connect(self._on_tab_close_requested)
        container.addWidget(area)
        container.setSizes([1, 1])
        self._areas.append(area)
        return area

    def close_all(self) -> None:
        for key in list(self._editors):
            self.close_editor(key)

    # -- internals --------------------------------------------------------
    def _area_of(self, widget: QWidget) -> EditorArea | None:
        parent = widget.parentWidget()
        while parent is not None:
            if isinstance(parent, EditorArea):
                return parent
            parent = parent.parentWidget()
        return None

    def _on_tab_close_requested(self, index: int) -> None:
        area = self.sender()
        if not isinstance(area, QTabWidget):
            return
        widget = area.widget(index)
        key = widget.property(EDITOR_KEY_PROPERTY) if widget is not None else None
        if key:
            self.close_editor(str(key))

    def _prune_empty_areas(self) -> None:
        if len(self._areas) <= 1:
            return
        for area in list(self._areas):
            if area.count() == 0:
                self._areas.remove(area)
                area.setParent(None)
                area.deleteLater()
