import json
import subprocess
import sys
from pathlib import Path

import pytest


def test_tilted_cone_base_and_side_pick_after_save_and_reopen(tmp_path):
    report_path = tmp_path / "cone-viewport.json"
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), str(report_path)], cwd=tmp_path, capture_output=True, text=True, timeout=30, check=False)
    report = json.loads(report_path.read_text()) if report_path.exists() else {}
    output = result.stdout + result.stderr
    if report.get("status") == "unavailable" or (not report and "no qt platform plugin could be initialized" in output.lower()):
        pytest.skip(f"A native Qt/OpenGL context is unavailable: {report or output.strip()}")
    assert result.returncode == 0, output
    assert report.get("status") == "passed", report
    print(report)


def _run_native(report_path: Path) -> None:
    from math import sqrt
    from unittest.mock import patch

    import numpy as np
    from OpenGL import GL
    from PySide6.QtCore import QPoint
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QMessageBox

    from compas.colors import Color
    from compas.data import json_dump
    from compas.geometry import Cone
    from compas.geometry import Frame
    from compas.geometry import Point
    from compas.geometry import Translation
    from compas.scene import Scene
    from compas_viewer import Viewer
    from compas_viewer.commands import load_from_file
    from compas_viewer.config import Config

    config = Config()
    config.window.title = "COMPAS Viewer | Tilted Cone Verification"
    config.window.width = 1080
    config.window.height = 700
    config.renderer.rendermode = "lighted"
    viewer = Viewer(config, _standalone_viewport=True)
    viewport = viewer._drawing_widget
    display = viewer._scene_display
    assert display is not None
    window = viewer.ui.window.widget
    viewer.running = True
    viewer.ui.init()
    viewer.app.processEvents()

    try:
        if not viewport.isValid():
            report_path.write_text(json.dumps({"status": "unavailable", "platform": viewer.app.platformName()}))
            return
        assert QTest.qWaitForWindowExposed(window, 3000) and viewport.view == "top"

        scene = Scene()
        group = scene.add_group("Placement", transformation=Translation.from_vector((0.8, 0.25, 0.3)))
        cone = Cone(1.1, 2.8, frame=Frame((0.5, 0, 0), (0.5, 0, -sqrt(0.75)), (0, -1, 0)))
        entry = scene.add(cone, name="Tilted Cone", parent=group, surfacecolor=Color.from_rgb255(237, 176, 76), pointcolor=Color.magenta(), pointsize=13)
        converted = scene.add(
            cone.to_polygonal_surface(nu=8),
            name="Polygonal Cone",
            transformation=Translation.from_vector((4.5, -0.3, 0)),
            linecolor=Color.from_rgb255(108, 169, 216),
            linewidth=2,
            show_surfaces=False,
        )
        path = report_path.parent / "Cone.scene" / "scene.json"
        data = path.parent / "data"
        data.mkdir(parents=True)
        for item in scene.item_store.values():
            json_dump(item, data / f"{item.guid}.json")
        json_dump(scene, path)
        item_payload = data / f"{cone.guid}.json"
        original_payload = item_payload.read_bytes()

        def click(point, expected):
            projected = viewport.project_point(point.transformed(expected.worldtransformation))
            assert projected is not None
            pos = QPoint(round(projected.x), round(projected.y))
            assert viewport.rect().contains(pos)
            QTest.mouseClick(window.windowHandle(), Qt.MouseButton.LeftButton, pos=viewport.mapTo(window, pos))
            assert viewer.state.selection.objects == (expected,)
            assert [row.node for row in viewer.ui.sidebar.sceneform.widget.selectedItems()] == [expected]
            return pos

        def check_cone(obj, resolution):
            assert obj.u == resolution and obj.v == 16
            drawing = display._drawings[obj.guid]
            assert not drawing.show_lines and drawing._lines_data is None and not drawing.show_points
            assert drawing._points_data is not None and drawing._points_data[0] == [list(cone.frame.point), list(cone.axis.end)]
            assert drawing._frontfaces_data is not None and drawing._frontfaces_normals is not None
            positions, _, triangles = drawing._frontfaces_data
            normals = drawing._frontfaces_normals
            assert len(triangles) == 2 * resolution
            assert len(positions) == len(normals)
            axis = np.array(list(cone.frame.zaxis))
            indices = np.asarray(triangles)
            faces = np.asarray(positions)[indices]
            base = np.any(np.all(np.isclose(faces, list(cone.frame.point)), axis=2), axis=1)
            assert np.count_nonzero(base) == resolution
            np.testing.assert_allclose(normals[indices[base]], np.broadcast_to(-axis, (resolution, 3, 3)), atol=1e-6)
            sides = faces[~base]
            side_indices = indices[~base]
            ends = np.all(np.isclose(sides, list(cone.axis.end)), axis=2)
            assert np.all(np.sum(ends, axis=1) == 1)
            assert len(np.unique(side_indices[ends])) == 1
            np.testing.assert_equal(normals[side_indices[ends]], 0)
            side_normals_at_rim = normals[side_indices[~ends]]
            np.testing.assert_allclose(np.linalg.norm(side_normals_at_rim, axis=1), 1, atol=1e-6)
            np.testing.assert_allclose(side_normals_at_rim @ axis, cone.radius / np.hypot(cone.radius, cone.height), atol=1e-6)

            # The tilted fixture exposes both the base and a front-facing side.
            side_normals = np.cross(sides[:, 1] - sides[:, 0], sides[:, 2] - sides[:, 0])
            visible = int(side_normals[:, 2].argmax())
            assert axis[2] < 0 < side_normals[visible, 2]
            click(cone.frame.point, obj)
            click(Point(*sides[visible].mean(axis=0)), obj)
            return drawing

        def controls():
            panel = viewer.ui.sidebar.object_setting
            return {child.label.text(): child for child in panel.children if getattr(child, "label", None) is not None}

        assert load_from_file(viewer, path)
        viewer.commands["viewer.zoom_extents"]()
        opened = viewer._document
        opened_cone = opened.object(entry.guid)
        polygonal = display._drawings[converted.guid]
        assert polygonal.show_lines and polygonal._lines_data is not None
        initial = check_cone(opened_cone, 16)
        form = controls()
        assert "V Resolution" not in form and all("wireframe" not in title.lower() for title in form)
        assert {"Show points", "Pointcolor", "Pointsize"} <= form.keys()
        resolution = form["U Resolution"].spinbox
        assert resolution.value() == 16
        resolution.setFocus()
        resolution.selectAll()
        QTest.keyClicks(resolution, "40")
        assert opened_cone.u == 16
        QTest.keyClick(resolution, Qt.Key.Key_Return)
        viewer.app.processEvents()
        assert opened_cone.u == 40 and viewer.state.selection.objects == (opened_cone,)
        assert display._drawings[converted.guid] is polygonal
        assert check_cone(opened_cone, 40) is not initial

        (save_action,) = viewer.ui.menubar._command_actions["viewer.save_scene"]
        with patch.object(QMessageBox, "warning", side_effect=lambda *args: pytest.fail(str(args[-1]))):
            save_action.trigger()
        assert (path.parent / "current.json").is_file() and item_payload.read_bytes() == original_payload
        assert load_from_file(viewer, path)
        viewer.commands["viewer.zoom_extents"]()
        saved = viewer._document
        restored = saved.object(entry.guid)
        assert saved is not opened and saved.guid == scene.guid
        assert restored.guid == entry.guid and isinstance(restored.item, Cone)
        assert restored.item.guid == cone.guid and restored.item.__data__ == cone.__data__
        check_cone(restored, 40)
        form = controls()
        assert form["U Resolution"].spinbox.value() == 40
        form["Show points"].checkbox.setChecked(True)
        form["Show surfaces"].checkbox.setChecked(False)
        for point in (cone.frame.point, cone.axis.end):
            viewer.state.selection.clear()
            frame = viewport.grabFramebuffer()
            pos = click(point, restored)
            ratio = viewport.devicePixelRatioF()
            assert frame.pixelColor(round(pos.x() * ratio), round(pos.y() * ratio)).getRgb()[:3] == (255, 0, 255)

        viewport.makeCurrent()
        version = GL.glGetString(GL.GL_VERSION).decode()
        viewport.doneCurrent()
        report = {"status": "passed", "platform": viewer.app.platformName(), "gl_version": version, "u_resolution": restored.u, "object_guid": str(restored.guid)}
        report_path.write_text(json.dumps(report))
    finally:
        viewport.close()
        window.close()


if __name__ == "__main__":
    _run_native(Path(sys.argv[1]))
