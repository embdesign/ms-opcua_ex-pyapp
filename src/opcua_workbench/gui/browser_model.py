"""Lazy tree model for the address space.

The model holds structure only; it never performs I/O. A page connects
``browse_requested`` to a service call and feeds the answer back with
``add_children(..., epoch=model.epoch)``, so a result for a previous root is
dropped instead of mutating an unrelated tree.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtCore import QAbstractItemModel, QModelIndex, Qt, Signal

from ..models import ChildEntry

NODE_ID_ROLE = int(Qt.ItemDataRole.UserRole) + 1
NODE_CLASS_ROLE = NODE_ID_ROLE + 1


def _invisible_root() -> TreeNode:
    """The model's own root: it holds the visible top-level rows and is never browsed."""
    return TreeNode(node_id="", loaded=True)


@dataclass(slots=True)
class TreeNode:
    node_id: str
    display_name: str = ""
    node_class: str = ""
    browse_name: str = ""
    parent: TreeNode | None = None
    children: list[TreeNode] = field(default_factory=list)
    loaded: bool = False
    error: str = ""

    def row(self) -> int:
        if self.parent is None:
            return 0
        return self.parent.children.index(self)


class NodeTreeModel(QAbstractItemModel):
    """One column of lazily loaded nodes."""

    browse_requested = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._root = _invisible_root()
        self._nodes: dict[str, TreeNode] = {}
        self._epoch = 0

    # -- facts ------------------------------------------------------------
    @property
    def epoch(self) -> int:
        return self._epoch

    def node_id_at(self, index: QModelIndex) -> str:
        node = self._node(index)
        return node.node_id if node else ""

    def index_for_node_id(self, node_id: str) -> QModelIndex:
        node = self._nodes.get(node_id)
        if node is None or node is self._root:
            return QModelIndex()
        return self.createIndex(node.row(), 0, node)

    # -- Qt model API -----------------------------------------------------
    def index(self, row: int, column: int, parent: QModelIndex = QModelIndex()) -> QModelIndex:
        parent_node = self._node(parent)
        if parent_node is None or row < 0 or row >= len(parent_node.children) or column != 0:
            return QModelIndex()
        return self.createIndex(row, column, parent_node.children[row])

    def parent(self, index: QModelIndex) -> QModelIndex:  # type: ignore[override]
        node = self._node(index)
        if node is None or node.parent is None or node.parent is self._root:
            return QModelIndex()
        return self.createIndex(node.parent.row(), 0, node.parent)

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        node = self._node(parent)
        return 0 if node is None else len(node.children)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        del parent
        return 1

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        node = self._node(index)
        if node is None:
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return node.display_name or node.browse_name or node.node_id
        if role == NODE_ID_ROLE:
            return node.node_id
        if role == NODE_CLASS_ROLE:
            return node.node_class
        if role == Qt.ItemDataRole.ToolTipRole:
            if node.error:
                return f"{node.node_id}\n{node.error}"
            return f"{node.node_id}" + (f" · {node.node_class}" if node.node_class else "")
        return None

    def flags(self, index: QModelIndex) -> Qt.ItemFlag:
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    def hasChildren(self, parent: QModelIndex = QModelIndex()) -> bool:
        node = self._node(parent)
        if node is None:
            return False
        return not node.loaded or bool(node.children)

    def canFetchMore(self, parent: QModelIndex) -> bool:
        node = self._node(parent)
        return bool(node is not None and node.node_id and not node.loaded)

    def fetchMore(self, parent: QModelIndex) -> None:
        node = self._node(parent)
        if node is None or not node.node_id or node.loaded:
            return
        self.browse_requested.emit(node.node_id)

    # -- feeding results --------------------------------------------------
    def set_root(self, node_id: str, display_name: str = "") -> None:
        """Replace the tree with one root node (unloaded)."""
        self.beginResetModel()
        self._epoch += 1
        self._nodes.clear()
        self._root = _invisible_root()
        root = TreeNode(node_id=node_id, display_name=display_name or node_id, node_class="Root")
        root.parent = self._root
        self._root.children = [root]
        self._nodes[node_id] = root
        self.endResetModel()

    def clear(self) -> None:
        self.beginResetModel()
        self._epoch += 1
        self._nodes.clear()
        self._root = _invisible_root()
        self.endResetModel()

    def add_children(
        self, node_id: str, entries: list[ChildEntry], *, epoch: int | None = None
    ) -> bool:
        """Attach children; returns ``False`` when the answer is stale."""
        if epoch is not None and epoch != self._epoch:
            return False
        node = self._nodes.get(node_id)
        if node is None:
            return False
        existing = {child.node_id for child in node.children}
        fresh = [entry for entry in entries if entry.node_id not in existing]
        if fresh:
            index = self.index_for_node_id(node_id)
            self.beginInsertRows(index, len(node.children), len(node.children) + len(fresh) - 1)
            for entry in fresh:
                child = TreeNode(
                    node_id=entry.node_id,
                    display_name=entry.display_name,
                    node_class=entry.node_class,
                    browse_name=entry.browse_name,
                    parent=node,
                )
                node.children.append(child)
                self._nodes[entry.node_id] = child
            self.endInsertRows()
        node.loaded = True
        node.error = ""
        return True

    def note_error(self, node_id: str, message: str, *, epoch: int | None = None) -> bool:
        if epoch is not None and epoch != self._epoch:
            return False
        node = self._nodes.get(node_id)
        if node is None:
            return False
        node.error = message
        node.loaded = True
        index = self.index_for_node_id(node_id)
        if index.isValid():
            self.dataChanged.emit(index, index, [Qt.ItemDataRole.ToolTipRole])
        return True

    # -- internals --------------------------------------------------------
    def _node(self, index: QModelIndex) -> TreeNode | None:
        if not index.isValid():
            return self._root
        node = index.internalPointer()
        return node if isinstance(node, TreeNode) else None
