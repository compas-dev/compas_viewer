import json
import subprocess
import sys
from pathlib import Path

import pytest


def test_tilted_cylinder_picks_and_preserves_edited_resolution(tmp_path):
    report_path = tmp_path / "cylinder-viewport.json"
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

    import numpy as np
    from OpenGL import GL
    from PySide6.QtCore import QPoint
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QMessageBox

    from compas.colors import Color
    from compas.data import json_dump
    from compas.datastructures import Mesh
    from compas.geometry import Cylinder
    from compas.geometry import Frame
    from compas.geometry import LineCurve
    from compas.geometry import Point
    from compas.geometry import Translation
    from compas.geometry import centroid_points
    from compas.scene import Scene
    from compas_viewer import Viewer
    from compas_viewer.commands import load_from_file
    from compas_viewer.config import Config

    config = Config()
    config.window.width = 1080
    config.window.height = 650
    config.renderer.rendermode = "lighted"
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
        group = scene.add_group("Placement", transformation=Translation.from_vector((-0.3, 0.65, 0)))
        cylinder = Cylinder(0.85, 2.8, frame=Frame((0.6, 0.2, 0.4), (0.8, 0, -0.6), (0, 1, 0)))
        entry = scene.add(cylinder, parent=group, surfacecolor=Color.blue(), pointcolor=Color.red(), pointsize=14)
        converted = scene.add(
            cylinder.to_polygonal_surface(nu=8),
            transformation=Translation.from_vector((-3.5, -1.6, 0)),
            show_surfaces=False,
            show_lines=True,
            show_points=True,
        )
        point = Point(-2.8, 2, 0)
        vertex = Point(-1.5, -2, 0)
        zero = Point(3.2, 1.7, 0)
        markers = (
            (point, scene.add(point, show_points=True, pointsize=14, pointcolor=Color.red()), (255, 0, 0)),
            (
                vertex,
                scene.add(
                    Mesh.from_vertices_and_faces([vertex, (-0.6, -2, 0), (-1, -2.7, 0)], [[0, 1, 2]]),
                    show_faces=False,
                    show_edges=False,
                    show_vertices=True,
                    vertexsize=14,
                    vertexcolor=Color.green(),
                ),
                (0, 255, 0),
            ),
            (zero, scene.add(LineCurve(zero, zero), show_points=True, pointsize=14, pointcolor=Color.yellow()), (255, 255, 0)),
        )
        path = report_path.parent / "Cylinder.scene" / "scene.json"
        data = path.parent / "data"
        data.mkdir(parents=True)
        for item in scene.item_store.values():
            json_dump(item, data / f"{item.guid}.json")
        json_dump(scene, path)
        item_payload = data / f"{cylinder.guid}.json"
        original_payload = item_payload.read_bytes()

        def click_visible(point, expected, color=None):
            projected = viewport.project_point(point.transformed(expected.worldtransformation))
            assert projected is not None
            pixel = QPoint(round(projected.x), round(projected.y))
            image = viewport.grabFramebuffer()
            ratio = viewport.devicePixelRatioF()
            actual = image.pixelColor(round(pixel.x() * ratio), round(pixel.y() * ratio)).getRgb()[:3]
            if color is None:
                assert max(actual) > 0
            else:
                assert actual == color, (actual, color)
            QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=pixel)
            assert viewer.state.selection.objects == (expected,)
            tree = viewer.ui.sidebar.sceneform.widget
            assert [row.node for row in tree.selectedItems()] == [expected]

        def check_cylinder(obj, resolution):
            assert obj.u == resolution and obj.v == 16
            draw = display._drawings[obj.guid]
            assert obj.show_lines and not obj.show_points
            assert not draw.show_lines and draw._lines_data is None and not draw.show_points
            assert draw._points_data is not None and draw._points_data[0] == [list(cylinder.start), list(cylinder.end)]
            assert draw._frontfaces_data is not None
            positions, _, triangles = draw._frontfaces_data
            vertex_count = 2 * resolution + 2
            assert len(positions) == 2 * vertex_count and len(triangles) == 4 * resolution
            normals = draw._frontfaces_normals
            assert normals is not None
            normal, axis = list(cylinder.frame.xaxis), np.asarray(list(cylinder.frame.zaxis))
            np.testing.assert_allclose(normals[:2], [normal, normal], atol=1e-6)
            np.testing.assert_allclose(normals[vertex_count : vertex_count + 2], [axis, -axis], atol=1e-6)

            surface = cylinder.to_polygonal_surface(nu=resolution)
            near_face = surface.faces[resolution // 2]
            side = Point(*centroid_points([surface.vertices[index] for index in near_face]))
            click_visible(cylinder.end, obj)
            click_visible(side, obj)
            return draw

        assert load_from_file(viewer, path)
        opened = viewer._document
        for position, marker, color in markers:
            click_visible(position, opened.object(marker.guid), color)
        opened_cylinder = opened.object(entry.guid)
        other_drawing = display._drawings[converted.guid]
        assert other_drawing._lines_data is not None and other_drawing.show_lines
        assert other_drawing._points_data is not None and other_drawing.show_points
        original = check_cylinder(opened_cylinder, 16)
        colors = display._pick_colors.copy()
        panel = viewer.ui.sidebar.object_setting
        controls = {child.label.text(): child for child in panel.children if getattr(child, "label", None) is not None}
        assert "V Resolution" not in controls and all("wireframe" not in label.lower() for label in controls)
        assert {"Show points", "Pointcolor", "Pointsize"} <= controls.keys()
        resolution = controls["U Resolution"].spinbox
        assert resolution.value() == 16
        resolution.setFocus()
        resolution.selectAll()
        QTest.keyClicks(resolution, "40")
        assert opened_cylinder.u == 16
        QTest.keyClick(resolution, Qt.Key.Key_Return)
        viewer.app.processEvents()
        assert opened_cylinder.u == 40 and viewer.state.selection.objects == (opened_cylinder,)
        assert display._drawings[converted.guid] is other_drawing and display._pick_colors == colors
        assert check_cylinder(opened_cylinder, 40) is not original

        (save_action,) = viewer.ui.menubar._command_actions["viewer.save_scene"]
        with patch.object(QMessageBox, "warning", side_effect=lambda *args: pytest.fail(str(args[-1]))):
            save_action.trigger()
        assert (path.parent / "current.json").is_file() and item_payload.read_bytes() == original_payload
        assert load_from_file(viewer, path)
        saved = viewer._document
        restored = saved.object(entry.guid)
        assert saved is not opened and saved.guid == scene.guid
        assert isinstance(restored.item, Cylinder) and restored.item.guid == cylinder.guid and restored.item.__data__ == cylinder.__data__
        check_cylinder(restored, 40)
        controls = {child.label.text(): child for child in panel.children if getattr(child, "label", None) is not None}
        assert controls["U Resolution"].spinbox.value() == 40
        controls["Show points"].checkbox.setChecked(True)
        # With the opaque surface hidden, both cap centers are exposed.
        controls["Show surfaces"].checkbox.setChecked(False)
        viewer.state.selection.clear()
        click_visible(cylinder.start, restored, (255, 0, 0))
        viewer.state.selection.clear()
        click_visible(cylinder.end, restored, (255, 0, 0))

        viewport.makeCurrent()
        version = GL.glGetString(GL.GL_VERSION).decode()
        viewport.doneCurrent()
        report_path.write_text(json.dumps({"status": "passed", "platform": viewer.app.platformName(), "gl_version": version}))
    finally:
        viewport.close()
        window.close()


if __name__ == "__main__":
    _run_native(Path(sys.argv[1]))
