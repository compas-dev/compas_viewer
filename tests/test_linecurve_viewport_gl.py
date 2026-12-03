import json
import subprocess
import sys
from pathlib import Path

import pytest


def test_linecurve_picks_after_save_and_reopen(tmp_path):
    report_path = tmp_path / "linecurve-viewport.json"
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), str(report_path)], cwd=tmp_path, capture_output=True, text=True, timeout=30, check=False)
    report = json.loads(report_path.read_text()) if report_path.exists() else {}
    output = result.stdout + result.stderr
    if report.get("status") == "unavailable" or (not report and "no qt platform plugin could be initialized" in output.lower()):
        pytest.skip(f"A native Qt/OpenGL context is unavailable: {report or output.strip()}")
    assert result.returncode == 0, output
    assert report.get("status") == "passed", report
    print(report)


def _run_native(report_path: Path) -> None:
    from unittest.mock import patch

    from OpenGL import GL
    from PySide6.QtCore import QPoint
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QMessageBox

    from compas.colors import Color
    from compas.data import json_dump
    from compas.geometry import LineCurve
    from compas.geometry import Translation
    from compas.scene import Scene
    from compas_viewer import Viewer
    from compas_viewer.commands import load_from_file
    from compas_viewer.config import Config

    config = Config()
    config.window.width = 1080
    config.window.height = 650
    viewer = Viewer(config, _standalone_viewport=True)
    display = viewer._scene_display
    assert display is not None
    viewport = viewer._drawing_widget
    window = viewer.ui.window.widget
    viewer.running = True
    viewer.ui.init()
    viewer.app.processEvents()

    try:
        if not viewport.isValid():
            report_path.write_text(json.dumps({"status": "unavailable", "platform": viewer.app.platformName()}))
            return

        scene = Scene()
        group = scene.add_group("Placement", transformation=Translation.from_vector((0, -0.9, 0)))
        curve = LineCurve((-3, 0, 0), (-0.6, 0.6, 0))
        collapsed = LineCurve((1.8, -0.75, 0), (1.8, -0.75, 0))
        entry = scene.add(curve, parent=group, linecolor=Color.red(), linewidth=5)
        marker = scene.add(collapsed, parent=group, show_points=True, pointcolor=Color.green(), pointsize=12)
        path = report_path.parent / "LineCurves.scene" / "scene.json"
        data = path.parent / "data"
        data.mkdir(parents=True)
        for item in scene.item_store.values():
            json_dump(item, data / f"{item.guid}.json")
        json_dump(scene, path)

        def click(point, expected):
            projected = viewport.project_point(point)
            assert projected is not None
            pixel = QPoint(round(projected.x), round(projected.y))
            assert viewport.rect().contains(pixel)
            QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=pixel)
            assert viewer.state.selection.objects == ((expected,) if expected is not None else ())
            tree = viewer.ui.sidebar.sceneform.widget
            assert [row.node for row in tree.selectedItems()] == ([expected] if expected is not None else [])

        assert load_from_file(viewer, path)
        opened = viewer._document
        original_start = curve.start.transformed(entry.worldtransformation)
        click(original_start, opened.object(entry.guid))
        shift = Translation.from_vector((0, 1.6, 0.1))
        viewer.transform_objects((opened.object(group.guid),), shift)
        (save_action,) = viewer.ui.menubar._command_actions["viewer.save_scene"]
        with patch.object(QMessageBox, "warning", side_effect=lambda *args: pytest.fail(str(args[-1]))):
            save_action.trigger()
        assert (path.parent / "current.json").is_file()
        assert load_from_file(viewer, path)
        reopened = viewer._document
        assert reopened is not opened and reopened.guid == scene.guid
        saved_curve, saved_marker = reopened.object(entry.guid), reopened.object(marker.guid)
        for source, restored, expected_segments in ((curve, saved_curve, [(0, 1)]), (collapsed, saved_marker, [])):
            assert isinstance(restored.item, LineCurve) and restored.item.guid == source.guid and restored.item.__data__ == source.__data__
            drawing = display._drawings[restored.guid]
            positions, _, segments = drawing._lines_data
            assert positions == [list(source.start), list(source.end)] and segments == expected_segments
            assert not drawing._measurement_points and not drawing.show_faces
        markers, _, _ = display._drawings[saved_marker.guid]._points_data
        assert markers == [list(collapsed.start)]

        assert not saved_curve.show_points and saved_marker.show_points
        click(original_start, None)
        for parameter in (0, 0.5, 1):
            click(curve.point_at(parameter).transformed(entry.worldtransformation).transformed(shift), saved_curve)
        zero_point = collapsed.start.transformed(marker.worldtransformation).transformed(shift)
        click(zero_point, saved_marker)
        panel = viewer.ui.sidebar.object_setting
        for visible, expected in ((False, None), (True, saved_marker)):
            viewer.state.selection.replace((saved_marker,))
            show_points = next(child.checkbox for child in panel.children if getattr(child, "label", None) is not None and child.label.text() == "Show points")
            show_points.setChecked(visible)
            click(zero_point, expected)

        viewport.makeCurrent()
        version = GL.glGetString(GL.GL_VERSION).decode()
        viewport.doneCurrent()
        report_path.write_text(json.dumps({"status": "passed", "platform": viewer.app.platformName(), "gl_version": version}))
    finally:
        viewport.close()
        window.close()


if __name__ == "__main__":
    _run_native(Path(sys.argv[1]))
