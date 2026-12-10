from types import SimpleNamespace
from typing import Any
from typing import cast
from unittest.mock import Mock
from uuid import uuid4

import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtCore import QEvent
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from PySide6.QtWidgets import QLineEdit
from PySide6.QtWidgets import QPushButton
from PySide6.QtWidgets import QSplitter
from PySide6.QtWidgets import QTabWidget
from PySide6.QtWidgets import QTreeWidget
from PySide6.QtWidgets import QTreeWidgetItem
from PySide6.QtWidgets import QVBoxLayout
from PySide6.QtWidgets import QWidget

from compas.geometry import Sphere
from compas.scene import Scene
from compas.scene import SceneItemNotBoundError
from compas.scene import TextAnnotation
from compas_viewer._theme import application_stylesheet
from compas_viewer.base import Base
from compas_viewer.components import ObjectSetting
from compas_viewer.components import Sceneform
from compas_viewer.components import SceneTree
from compas_viewer.components import SideBarRight
from compas_viewer.config import Config
from compas_viewer.config import SidebarConfig
from compas_viewer.scene import ViewerScene
from compas_viewer.state import ViewerState
from compas_viewer.uidefinitions import default_sidebar_items


def test_sidebar_is_visible_with_scene_tree_by_default():
    config = SidebarConfig()
    items = default_sidebar_items()

    assert config.show
    assert config.width >= config.minimum_width
    assert items[0]["type"] == "SceneTree"
    assert [item["type"] for item in items] == [
        "SceneTree",
        "DataPanel",
        "AnnotationPanel",
        "ObjectSetting",
    ]
    assert items[-1]["type"] == "ObjectSetting"
    assert [column["title"] for column in items[0]["columns"]] == ["Name", "Type", "Show"]


def test_scene_tree_preserves_sceneform_compatibility():
    assert issubclass(SceneTree, Sceneform)


def test_sidebar_resolves_contextual_deletion_from_focus_and_active_tab():
    app = QApplication.instance() or QApplication([])
    sidebar = object.__new__(SideBarRight)
    sidebar.widget = QTabWidget()
    sidebar.pages = {}
    for name in sidebar.TABS:
        page = QWidget()
        page.setLayout(QVBoxLayout())
        sidebar.pages[name] = page
        sidebar.widget.addTab(page, name)
    renderer = QWidget()
    renderer.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    sidebar.viewport = SimpleNamespace(renderer=renderer)

    annotation_control = QPushButton("Annotation")
    annotation_editor = QLineEdit()
    sidebar.pages["Annotations"].layout().addWidget(annotation_control)
    sidebar.pages["Annotations"].layout().addWidget(annotation_editor)
    window = QWidget()
    layout = QVBoxLayout(window)
    layout.addWidget(renderer)
    layout.addWidget(sidebar.widget)
    window.show()

    sidebar.set_current_tab("Annotations")
    annotation_control.setFocus()
    app.processEvents()
    assert sidebar.deletion_domain(use_focus=True) == "annotations"

    annotation_editor.setFocus()
    app.processEvents()
    assert sidebar.deletion_domain(use_focus=True) is None

    renderer.setFocus()
    app.processEvents()
    assert sidebar.deletion_domain(use_focus=True) == "spatial"

    sidebar.set_current_tab("Scene")
    assert sidebar.deletion_domain(use_focus=False) == "spatial"
    sidebar.set_current_tab("Annotations")
    assert sidebar.deletion_domain(use_focus=False) == "annotations"
    sidebar.set_current_tab("Data")
    assert sidebar.deletion_domain(use_focus=False) is None
    window.hide()


def test_scene_tree_replaces_selection_in_scene_order(monkeypatch):
    app = QApplication.instance() or QApplication([])
    scene = ViewerScene()
    first = scene.add(Sphere(1.0), name="First")
    second = scene.add(Sphere(2.0), name="Second")
    state = ViewerState(Config(), scene.object)
    viewer = SimpleNamespace(scene=scene, state=state)
    monkeypatch.setattr(Sceneform, "viewer", property(lambda _self: viewer), raising=False)
    tree = Sceneform(columns=[{"title": "Name", "type": "label", "text": lambda obj: obj.name}])
    tree.update()
    changes = []
    state.changed.connect(lambda path, value: changes.append((path, value)))

    tree.widget.blockSignals(True)
    tree._widgets[second.guid].setSelected(True)
    tree._widgets[first.guid].setSelected(True)
    tree.widget.blockSignals(False)
    tree._sync_selection_from_widget()

    assert state.selection.objects == (first, second)
    assert changes == [("selection", (first.guid, second.guid))]
    assert app is not None


def test_core_scene_tree_shows_unbound_types_and_refreshes_visibility(monkeypatch):
    app = QApplication.instance() or QApplication([])
    scene = Scene()
    sphere = scene.add(Sphere(1.0))
    unresolved = scene.add_reference(uuid4(), name="Unbound", show=False)
    viewer = SimpleNamespace(
        scene=scene,
        state=ViewerState(Config(), scene.object),
        _scene_display=object(),
        _refresh_core_object_setting=Mock(),
    )
    monkeypatch.setattr(Sceneform, "viewer", property(lambda _self: viewer), raising=False)
    tree = SceneTree(columns=default_sidebar_items()[0]["columns"])
    tree.update()
    sphere_row = tree._widgets[sphere.guid]
    unresolved_row = tree._widgets[unresolved.guid]
    assert sphere_row.text(1) == "Sphere"
    assert unresolved_row.text(1) == "Unresolved"

    sphere_row.setCheckState(2, Qt.CheckState.Unchecked)
    tree.on_item_clicked(sphere_row, 2)
    assert not sphere.show
    viewer._refresh_core_object_setting.assert_called_once_with(sphere, "show", settings_only=True)

    viewer._refresh_core_object_setting.side_effect = SceneItemNotBoundError(unresolved.guid, unresolved.item_guid)
    unresolved_row.setCheckState(2, Qt.CheckState.Checked)
    tree.on_item_clicked(unresolved_row, 2)
    assert not unresolved.show
    assert unresolved_row.checkState(2) == Qt.CheckState.Unchecked
    assert app is not None


def test_sidebar_has_exactly_three_stable_domains_without_splitters(monkeypatch):
    app = QApplication.instance() or QApplication([])
    config = Config()
    viewer = SimpleNamespace(config=config, state=ViewerState(config), sidebar_items=[])
    monkeypatch.setattr(Base, "viewer", property(lambda _self: viewer))

    sidebar = SideBarRight(SimpleNamespace())

    assert [sidebar.widget.tabText(index) for index in range(sidebar.widget.count())] == ["Scene", "Data", "Annotations"]
    assert sidebar.widget.currentIndex() == 0
    assert sidebar.widget.findChildren(QSplitter) == []
    assert app is not None


def test_sidebar_navigation_accepts_only_closed_domain_names(monkeypatch):
    app = QApplication.instance() or QApplication([])
    config = Config()
    viewer = SimpleNamespace(
        config=config,
        state=ViewerState(config),
        sidebar_items=[],
    )
    monkeypatch.setattr(Base, "viewer", property(lambda _self: viewer))
    sidebar = SideBarRight(SimpleNamespace())

    sidebar.set_current_tab("Annotations")
    assert sidebar.widget.tabText(sidebar.widget.currentIndex()) == "Annotations"

    with pytest.raises(ValueError, match="Unsupported sidebar tab"):
        cast(Any, sidebar).set_current_tab("Other")
    assert app is not None


def test_data_sidebar_matches_scene_rows_as_font_and_content_change(monkeypatch):
    app = QApplication.instance() or QApplication([])
    config = Config()
    scene = Scene()
    annotation = scene.add_annotation(TextAnnotation("Note", [0, 0, 0]))
    viewer = SimpleNamespace(
        config=config,
        scene=scene,
        state=ViewerState(config, scene.object, scene.annotation),
        sidebar_items=default_sidebar_items()[:2],
    )
    monkeypatch.setattr(Base, "viewer", property(lambda _self: viewer))
    sidebar = SideBarRight(SimpleNamespace())
    sidebar.widget.setStyleSheet(application_stylesheet("light"))
    sidebar.widget.resize(480, 440)
    sidebar.widget.show()
    try:
        sidebar.set_current_tab("Data")
        table = sidebar.data_panel.table
        assert table.rowCount() == 1
        assert table.rowHeight(0) == table.sizeHintForRow(0)
        table.selectRow(0)

        scene.add(Sphere(1))
        scene.add(Sphere(2))
        sidebar.update()
        tree = sidebar.sceneform.widget
        row_height = tree.sizeHintForRow(0)
        assert table.rowCount() == 3
        assert all(table.rowHeight(row) == row_height for row in range(table.rowCount()))
        assert sidebar.data_panel.selected_guid == annotation.item_guid

        font = tree.font()
        font.setPixelSize(tree.fontMetrics().height() + 12)
        tree.setFont(font)
        app.processEvents()
        assert tree.sizeHintForRow(0) > row_height
        assert all(table.rowHeight(row) == tree.sizeHintForRow(0) for row in range(table.rowCount()))

        replacement = QWidget()
        replacement_tree = QTreeWidget(replacement)
        replacement_tree.addTopLevelItem(QTreeWidgetItem(["Model element"]))
        replacement_layout = QVBoxLayout(replacement)
        replacement_layout.addWidget(replacement_tree)
        layout = sidebar.pages["Scene"].layout()
        layout.replaceWidget(tree, replacement)
        sidebar.sceneform = SimpleNamespace(widget=replacement, update=lambda: None)
        tree.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        sidebar.update()

        assert all(table.rowHeight(row) == replacement_tree.sizeHintForRow(0) for row in range(table.rowCount()))
    finally:
        sidebar.widget.close()


def test_scene_domain_uses_stable_master_detail_and_routes_optional_attributes(monkeypatch):
    app = QApplication.instance() or QApplication([])
    config = Config()
    scene = ViewerScene()
    state = ViewerState(config, scene.object)
    viewer = SimpleNamespace(
        config=config,
        scene=scene,
        state=state,
        sidebar_items=[
            {
                "type": "SceneTree",
                "columns": [{"title": "Name", "type": "label", "text": lambda obj: obj.name}],
            },
            {"type": "ObjectSetting"},
            {"type": "DatastructureAttributes"},
        ],
    )
    monkeypatch.setattr(Base, "viewer", property(lambda _self: viewer))

    sidebar = SideBarRight(SimpleNamespace())
    layout = sidebar._page_layouts["Scene"]

    assert isinstance(sidebar.sceneform, SceneTree)
    assert isinstance(sidebar.object_setting, ObjectSetting)
    assert [sidebar.scene_details.tabText(index) for index in range(sidebar.scene_details.count())] == ["Object", "Attributes"]
    assert layout.itemAt(0).widget() is sidebar.scene_splitter
    assert sidebar.scene_splitter.count() == 2
    assert sidebar.scene_splitter.widget(0) is sidebar.sceneform.widget
    assert sidebar.scene_splitter.widget(1) is sidebar.scene_details
    assert not sidebar.scene_splitter.isCollapsible(0)
    assert not sidebar.scene_splitter.isCollapsible(1)
    assert "DatastructureAttributes" not in [item["type"] for item in default_sidebar_items()]
    assert app is not None


def test_scene_and_annotation_splitters_are_independent_and_preserve_user_sizes(monkeypatch):
    app = QApplication.instance() or QApplication([])
    config = Config()
    scene = ViewerScene()
    state = ViewerState(config, scene.object, scene.annotation)
    viewer = SimpleNamespace(
        config=config,
        scene=scene,
        state=state,
        sidebar_items=[
            {
                "type": "SceneTree",
                "columns": [{"title": "Name", "type": "label", "text": lambda obj: obj.name}],
            },
            {"type": "ObjectSetting"},
            {"type": "AnnotationPanel"},
        ],
    )
    monkeypatch.setattr(Base, "viewer", property(lambda _self: viewer))
    sidebar = SideBarRight(SimpleNamespace())
    sidebar.widget.resize(420, 700)
    sidebar.widget.show()
    app.processEvents()
    sidebar.scene_splitter.setSizes([180, 420])
    sidebar.annotation_panel.splitter.setSizes([400, 200])
    app.processEvents()
    scene_sizes = sidebar.scene_splitter.sizes()
    annotation_sizes = sidebar.annotation_panel.splitter.sizes()

    sidebar.update_spatial_selection()
    sidebar.update_annotation_selection()
    app.processEvents()

    assert sidebar.scene_splitter.sizes() == scene_sizes
    assert sidebar.annotation_panel.splitter.sizes() == annotation_sizes
    assert sidebar.scene_splitter is not sidebar.annotation_panel.splitter
    sidebar.widget.hide()


def test_selection_updates_are_scoped_to_their_sidebar_domain(monkeypatch):
    app = QApplication.instance() or QApplication([])
    config = Config()
    scene = ViewerScene()
    state = ViewerState(config, scene.object, scene.annotation)
    viewer = SimpleNamespace(
        config=config,
        scene=scene,
        state=state,
        sidebar_items=[
            {
                "type": "SceneTree",
                "columns": [{"title": "Name", "type": "label", "text": lambda obj: obj.name}],
            },
            {"type": "ObjectSetting"},
            {"type": "AnnotationPanel"},
        ],
    )
    monkeypatch.setattr(Base, "viewer", property(lambda _self: viewer))
    sidebar = SideBarRight(SimpleNamespace())
    sidebar.sceneform.update = Mock()
    sidebar.object_setting.update = Mock()
    sidebar.annotation_panel.update = Mock()

    sidebar.update_spatial_selection()

    sidebar.sceneform.update.assert_called_once_with()
    sidebar.object_setting.update.assert_called_once_with()
    sidebar.annotation_panel.update.assert_not_called()

    sidebar.update_annotation_selection()

    sidebar.annotation_panel.update.assert_called_once_with()
    sidebar.sceneform.update.assert_called_once_with()
    sidebar.object_setting.update.assert_called_once_with()
    assert app is not None
