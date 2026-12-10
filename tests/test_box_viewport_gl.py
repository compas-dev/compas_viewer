import json
import subprocess
import sys
from pathlib import Path

import pytest


def test_box_picks_after_saving_and_reopening_a_mixed_scene(tmp_path):
    report_path = tmp_path / "box-viewport.json"
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), str(report_path)], cwd=tmp_path, capture_output=True, text=True, timeout=30, check=False)
    report = json.loads(report_path.read_text()) if report_path.exists() else {}
    output = result.stdout + result.stderr
    if report.get("status") == "unavailable" or (not report and "no qt platform plugin could be initialized" in output.lower()):
        pytest.skip(f"A native Qt/OpenGL context is unavailable: {report or output.strip()}")
    assert result.returncode == 0, output
    assert report.get("status") == "passed", report


def _run_native(report_path: Path) -> None:
    from unittest.mock import patch

    from PySide6.QtCore import QPoint
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QFileDialog
    from PySide6.QtWidgets import QMessageBox

    from compas.colors import Color
    from compas.data import json_dump
    from compas.data import json_load
    from compas.geometry import Box
    from compas.geometry import Frame
    from compas.geometry import Point
    from compas.geometry import Translation
    from compas.scene import Scene
    from compas_viewer import Viewer
    from compas_viewer.config import Config

    config = Config()
    config.renderer.show_grid = False
    viewer = Viewer(config, _standalone_viewport=True)
    viewport = viewer._drawing_widget
    display = viewer._scene_display
    assert display is not None
    viewport.setFixedSize(720, 540)
    window = viewer.ui.window.widget
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    viewer.running = True
    viewer.ui.init()
    viewer.app.processEvents()

    try:
        if not viewport.isValid():
            report_path.write_text(json.dumps({"status": "unavailable", "platform": viewer.app.platformName()}))
            return
        viewport.camera.reset_position(view="top")
        viewport.camera.distance = 5.0

        scene = Scene()
        placement = Translation.from_vector((-2, 0, 0))
        group = scene.add_group("Box placement", transformation=placement)
        box = Box(1.6, 1.1, 0.8, frame=Frame((0.2, 0.15, 0), (0, 1, 0), (-1, 0, 0)))
        entry = scene.add(box, parent=group, surfacecolor=Color.blue(), linecolor=Color.green(), linewidth=2, show_points=False)
        point = Point(0, 1.5, 0)
        point_entry = scene.add(point, show_points=True, pointcolor=Color.red(), pointsize=12)
        flat_center = Point(0, -1.5, 0)
        flat_box = Box(0.8, 0.6, 0, frame=Frame(flat_center, (1, 0, 0), (0, 1, 0)))
        flat_entry = scene.add(flat_box, surfacecolor=Color.green(), show_lines=False)
        document = report_path.parent / "mixed.scene"
        scene_file = document / "scene.json"
        data_dir = document / "data"
        data_dir.mkdir(parents=True)
        json_dump(scene, scene_file)
        for item in (box, point, flat_box):
            json_dump(item, data_dir / f"{item.guid}.json")
        payloads = {path: path.read_bytes() for path in data_dir.glob("*.json")}

        def reopen():
            (action,) = viewer.ui.menubar._command_actions["viewer.load_scene"]
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(scene_file), "JSON files (*.json)")) as choose:
                action.trigger()
            choose.assert_called_once()
            opened = viewer._document
            assert opened.guid == scene.guid
            assert set(opened.item_store) == {box.guid, point.guid, flat_box.guid}
            return opened

        def screen(point):
            projected = viewport.project_point(point)
            assert projected is not None
            return QPoint(round(projected.x), round(projected.y))

        def assert_click(position, expected):
            QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=position)
            assert viewer.state.selection.objects == ((expected,) if expected is not None else ())
            tree = viewer.ui.sidebar.sceneform.widget
            assert [row.node for row in tree.selectedItems()] == ([expected] if expected is not None else [])

        def set_surfaces(visible):
            panel = viewer.ui.sidebar.object_setting
            control = next(child for child in panel.children if getattr(child, "label", None) is not None and child.label.text() == "Show surfaces")
            control.checkbox.setChecked(visible)

        opened = reopen()
        opened_box = opened.object(entry.guid)
        assert opened_box.item_guid == box.guid and isinstance(opened_box.item, Box)
        assert opened_box.item.__data__ == box.__data__
        drawing = display._drawings[entry.guid]
        assert drawing._frontfaces_normals is None and drawing._backfaces_normals is None
        assert drawing._frontfaces_data is not None and len(drawing._frontfaces_data[2]) == 12
        assert drawing._lines_data is not None and len(drawing._lines_data[2]) == 12
        face_point = Point(0.2, 0.15, 0.4).transformed(placement)
        edge_point = Point(0.75, 0.15, 0.4).transformed(placement)
        before = screen(face_point)
        frame = viewport.grabFramebuffer()
        ratio = viewport.devicePixelRatioF()
        assert frame.pixelColor(round(before.x() * ratio), round(before.y() * ratio)).getRgb()[:3] == (0, 0, 255)
        assert_click(before, opened_box)
        buffers = viewport._buffers[display._source]
        pick_ids = display._pick_colors.copy()
        set_surfaces(False)
        assert_click(before, None)
        assert_click(screen(edge_point), opened_box)
        set_surfaces(True)
        assert_click(before, opened_box)
        assert viewport._buffers[display._source] is buffers and display._pick_colors == pick_ids

        move = Translation.from_vector((3.0, 0, 0))
        viewer.transform_objects((opened.object(group.guid),), move)
        after = screen(face_point.transformed(move))
        assert_click(before, None)
        assert_click(after, opened_box)
        (save_action,) = viewer.ui.menubar._command_actions["viewer.save_scene"]
        with patch.object(QMessageBox, "warning", side_effect=lambda *args: pytest.fail(str(args[-1]))):
            save_action.trigger()
        assert set(json_load(document / "current.json")) == {"scene.json", "previous.json"}
        assert {path: path.read_bytes() for path in payloads} == payloads

        viewer._attach_core_scene(Scene())
        assert_click(after, None)
        reloaded = reopen()
        reloaded_box = reloaded.object(entry.guid)
        assert reloaded is not opened and reloaded_box is not opened_box
        assert reloaded_box.item_guid == box.guid and isinstance(reloaded_box.item, Box)
        assert reloaded_box.item.__data__ == box.__data__
        assert reloaded_box.parent is reloaded.object(group.guid)
        assert_click(before, None)
        assert_click(after, reloaded_box)
        assert_click(screen(point), reloaded.object(point_entry.guid))
        assert_click(screen(flat_center), reloaded.object(flat_entry.guid))
        report_path.write_text(json.dumps({"status": "passed", "platform": viewer.app.platformName()}))
    finally:
        viewport.close()
        window.close()


if __name__ == "__main__":
    _run_native(Path(sys.argv[1]))
