from collections.abc import Callable
from typing import Any
from typing import TypedDict
from typing import cast

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractItemView
from PySide6.QtWidgets import QTreeWidget
from PySide6.QtWidgets import QTreeWidgetItem

from compas.scene import SceneItemNotBoundError
from compas.scene import SceneNode
from compas.scene import SceneObject

from .component import Component


class SceneColumn(TypedDict, total=False):
    """Configuration for a scene-tree column."""

    title: str
    type: str
    action: Callable[[Any, bool], None]
    checked: Callable[[Any], bool]
    text: Callable[[Any], object]


class CheckboxColumn(TypedDict):
    """Callbacks used by a checkbox scene-tree column."""

    action: Callable[[Any, bool], None]
    checked: Callable[[Any], bool]


class SceneTreeItem(QTreeWidgetItem):
    """Qt tree item carrying its owning COMPAS scene node."""

    node: Any


class Sceneform(Component):
    """Display and edit the viewer scene tree.

    Parameters
    ----------
    columns
        A dictionary of column names and their corresponding attributes.
        Example: {"Name": lambda o: o.name, "Object": lambda o: o}
    column_editable
        A list of booleans indicating whether the corresponding column is editable. Defaults to [False].
    show_headers
        Show the header of the tree. Defaults to True.
    action
        action function to execute when an item is clicked or selected.

    """

    def __init__(
        self,
        columns: list[SceneColumn],
        column_editable: list[bool] | None = None,
        show_headers: bool = True,
        action: Callable[[Component, Any], None] | None = None,
    ) -> None:
        super().__init__()

        self.widget = QTreeWidget()
        self.columns = columns
        self.checkbox_columns: dict[int, CheckboxColumn] = {}
        self.column_editable = (column_editable or [False]) + [False] * (len(columns) - len(column_editable or [False]))
        self.widget.setColumnCount(len(columns))
        self.widget.setHeaderLabels([cast(str, col.get("title")) for col in self.columns])
        self.widget.setHeaderHidden(not show_headers)
        self.widget.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._hierarchy: list[tuple[SceneObject, SceneNode | None]] = []
        self._widgets: dict[object, SceneTreeItem] = {}
        self._refreshing = False

        self.action = action

        self.widget.itemClicked.connect(self.on_item_clicked)
        self.widget.itemSelectionChanged.connect(self.on_item_selection_changed)

    def update(self, refresh: bool = False) -> None:
        """Synchronize the tree with the scene.

        Parameters
        ----------
        refresh
            Force a full tree rebuild even when scene objects are unchanged.

        """
        scene = self.scene
        hierarchy = [(scene.object(node), node.parent) for node in scene.tree.nodes if not node.is_root]
        self._refreshing = True
        if hierarchy == self._hierarchy and not refresh:
            for sceneobject, _parent in hierarchy:
                widget = self._widgets.get(sceneobject.guid)
                if widget:
                    for col, callbacks in self.checkbox_columns.items():
                        widget.setCheckState(col, Qt.CheckState.Checked if callbacks["checked"](sceneobject) else Qt.CheckState.Unchecked)
                    selected = sceneobject in self.viewer.state.selection
                    widget.setSelected(selected)
                    if selected:
                        self.expand(widget.parent())
                        self.widget.scrollToItem(widget)

        else:
            self._hierarchy = hierarchy

            self.widget.clear()
            self.checkbox_columns = {}
            self._widgets = {}

            for sceneobject, parent in hierarchy:
                strings = []

                for i, column in enumerate(self.columns):
                    type = column.get("type", None)
                    if type == "checkbox":
                        action = column.get("action")
                        checked = column.get("checked")
                        if not action or not checked:
                            raise ValueError("Both action and checked must be provided for checkbox")
                        self.checkbox_columns[i] = {"action": action, "checked": checked}
                        strings.append("")
                    elif type == "label":
                        text = column.get("text")
                        if not text:
                            raise ValueError("Text must be provided for label")
                        strings.append(text(sceneobject))

                parent_widget = self.widget if parent is None or parent.is_root else self._widgets[parent.object_guid]
                widget = SceneTreeItem(parent_widget, strings)
                widget.node = sceneobject
                self._widgets[sceneobject.guid] = widget
                selected = sceneobject in self.viewer.state.selection
                widget.setSelected(selected)
                if selected and isinstance(parent_widget, SceneTreeItem):
                    self.expand(parent_widget)

                flags = widget.flags() | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
                if getattr(self.viewer, "_viewing_revision", False):
                    flags &= ~Qt.ItemFlag.ItemIsUserCheckable
                else:
                    flags |= Qt.ItemFlag.ItemIsUserCheckable
                widget.setFlags(flags)

                for col, col_data in self.checkbox_columns.items():
                    widget.setCheckState(
                        col,
                        Qt.CheckState.Checked if col_data["checked"](sceneobject) else Qt.CheckState.Unchecked,
                    )

            self.adjust_column_widths()
            self.widget.expandToDepth(0)
        self._refreshing = False

    def expand(self, node: Any) -> None:
        """Expand the widget hierarchy containing a scene node.

        Parameters
        ----------
        node
            Scene-tree node whose ancestors should be expanded.

        """
        if isinstance(node, QTreeWidgetItem):
            node.setExpanded(True)
            self.expand(node.parent())

    def on_item_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        """Apply checkbox and selection changes from a clicked item.

        Parameters
        ----------
        item
            Clicked tree item.
        column
            Index of the clicked column.

        """
        if column in self.checkbox_columns and not getattr(self.viewer, "_viewing_revision", False):
            callbacks = self.checkbox_columns[column]
            node = cast(SceneTreeItem, item).node
            show = node.show
            callbacks["action"](node, item.checkState(column) == Qt.CheckState.Checked)
            if node.show != show and getattr(self.viewer, "_scene_display", None) is not None:
                try:
                    self.viewer._refresh_core_object_setting(node, "show", settings_only=True)
                except SceneItemNotBoundError:
                    node.show = show
                    item.setCheckState(column, Qt.CheckState.Checked if callbacks["checked"](node) else Qt.CheckState.Unchecked)

        self._sync_selection_from_widget()

    def on_item_selection_changed(self) -> None:
        """Synchronize tree selection with viewer scene objects."""
        if not self._refreshing:
            self._sync_selection_from_widget()

    def _sync_selection_from_widget(self) -> None:
        """Apply the widget selection to scene objects and refresh the viewer."""
        selected_objects = [sceneobject for sceneobject, _parent in self._hierarchy if self._widgets[sceneobject.guid].isSelected()]
        self.viewer.state.selection.replace(selected_objects)
        if self.action:
            for sceneobject in selected_objects:
                self.action(self, sceneobject)

    def adjust_column_widths(self) -> None:
        """Use a compact width for checkbox columns."""
        for i in range(self.widget.columnCount()):
            if i in self.checkbox_columns:
                self.widget.setColumnWidth(i, 50)


class SceneTree(Sceneform):
    """Hierarchy-aware scene-object tree used by the default sidebar."""
