import json
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("family", ["bezier", "nurbs_occ"])
def test_spline_endpoints_and_seam_pick_after_save_and_reopen(tmp_path, family):
    if family == "nurbs_occ":
        pytest.importorskip("compas_occ")
        pytest.importorskip("OCC.Core.Geom")
    report_path = tmp_path / f"{family}-viewport.json"
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), str(report_path), family], cwd=tmp_path, capture_output=True, text=True, timeout=30, check=False)
    report = json.loads(report_path.read_text()) if report_path.exists() else {}
    output = result.stdout + result.stderr
    if report.get("status") == "unavailable" or (not report and "no qt platform plugin could be initialized" in output.lower()):
        pytest.skip(f"A native Qt/OpenGL context is unavailable: {report or output.strip()}")
    assert result.returncode == 0, output
    assert report.get("status") == "passed", report
    print(report)


def _run_native(report_path: Path, family: str) -> None:
    from unittest.mock import patch

    from OpenGL import GL
    from PySide6.QtCore import QPoint
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QMessageBox

    from compas.colors import Color
    from compas.data import json_dump
    from compas.geometry import Bezier
    from compas.geometry import NurbsCurve
    from compas.geometry import Translation
    from compas.scene import Scene
    from compas_viewer import Viewer
    from compas_viewer.commands import load_from_file
    from compas_viewer.config import Config

    config = Config()
    config.window.width = 1080
    config.window.height = 650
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

        scene = Scene()
        group = scene.add_group("Placement", transformation=Translation.from_vector((0, -0.9, 0)))
        if family == "nurbs_occ":
            from OCC.Core.Geom import Geom_BSplineCurve

            open_curve = NurbsCurve.from_parameters([(-4, -1, 0), (-3.2, 1.5, 0), (-1.2, -1.5, 0), (0, 0.5, 0)], [1, 1.6, 0.7, 1], list(range(7)), [1] * 7, 2)
            closed_curve = NurbsCurve.from_parameters([(1.4, -1, 0), (3.8, -1, 0), (3.6, 1.4, 0), (1.2, 1.4, 0)], [1] * 4, list(range(5)), [1] * 5, 2, is_periodic=True)
            assert open_curve.is_rational and open_curve.domain == (2, 4) and open_curve.knots == list(range(7))
            assert closed_curve.is_periodic and closed_curve.domain == (0, 4)
            assert open_curve.point_at(2) != open_curve.points[0] and open_curve.point_at(4) != open_curve.points[-1]
            assert isinstance(open_curve.native_curve, Geom_BSplineCurve) and isinstance(closed_curve.native_curve, Geom_BSplineCurve)
        else:
            open_curve = Bezier([(-3, 0, 0), (-2.3, 1.8, 0), (-1.4, -1.5, 0), (-0.6, 0.1, 0)])
            closed_curve = Bezier([(2, -0.75, 0), (4.1, 1.5, 0), (0.1, 1.5, 0), (2, -0.75, 0)])

        open_entry = scene.add(open_curve, parent=group, linecolor=Color.red(), linewidth=5, pointcolor=Color.blue(), pointsize=12)
        closed_entry = scene.add(closed_curve, parent=group, linecolor=Color.green(), linewidth=5, pointcolor=Color.blue(), pointsize=12)
        path = report_path.parent / "Splines.scene" / "scene.json"
        data = path.parent / "data"
        data.mkdir(parents=True)
        for item in scene.item_store.values():
            json_dump(item, data / f"{item.guid}.json")
        json_dump(scene, path)
        original_payloads = {file: file.read_bytes() for file in data.glob("*.json")}

        def click(world_point, expected):
            projected = viewport.project_point(world_point)
            assert projected is not None
            pixel = QPoint(round(projected.x), round(projected.y))
            assert viewport.rect().contains(pixel)
            QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=pixel)
            assert viewer.state.selection.objects == ((expected,) if expected is not None else ())
            tree = viewer.ui.sidebar.sceneform.widget
            assert [row.node for row in tree.selectedItems()] == ([expected] if expected is not None else [])

        assert load_from_file(viewer, path)
        opened = viewer._document
        original_start = open_curve.point_at(open_curve.domain[0]).transformed(opened.object(open_entry.guid).worldtransformation)
        click(original_start, opened.object(open_entry.guid))

        shift = Translation.from_vector((0, 1.7, 0.1))
        viewer.transform_objects((opened.object(group.guid),), shift)
        moved_start = original_start.transformed(shift)
        click(moved_start, opened.object(open_entry.guid))
        (save_action,) = viewer.ui.menubar._command_actions["viewer.save_scene"]
        with patch.object(QMessageBox, "warning", side_effect=lambda *args: pytest.fail(str(args[-1]))):
            save_action.trigger()
        assert (path.parent / "current.json").is_file()
        assert all(file.read_bytes() == content for file, content in original_payloads.items())

        assert load_from_file(viewer, path)
        saved = viewer._document
        assert saved is not opened and saved.guid == scene.guid
        saved_open = saved.object(open_entry.guid)
        saved_closed = saved.object(closed_entry.guid)
        for source, restored in ((open_curve, saved_open), (closed_curve, saved_closed)):
            assert type(restored.item) is type(source) and restored.item.guid == source.guid and restored.item.__data__ == source.__data__
            if isinstance(source, NurbsCurve):
                assert isinstance(restored.item.native_curve, type(source.native_curve)) and restored.item.domain == source.domain
            drawing = display._drawings[restored.guid]
            position, _, segments = drawing._lines_data
            assert position == [list(point) for point in source.to_polyline()]
            assert segments == [(index, index + 1) for index in range(128)]
            assert not drawing.show_points and not drawing._measurement_points and not drawing.show_faces
            markers, _, _ = drawing._points_data
            expected_markers = [position[0], position[-1]] if source is open_curve else [position[0]]
            assert markers == expected_markers
            if source is closed_curve:
                assert position[0] == position[-1]

        end = open_curve.point_at(open_curve.domain[1]).transformed(open_entry.worldtransformation).transformed(shift)
        seam = closed_curve.point_at(closed_curve.domain[0]).transformed(closed_entry.worldtransformation).transformed(shift)
        click(original_start, None)
        click(moved_start, saved_open)
        click(end, saved_open)
        click(seam, saved_closed)
        control_point = open_curve.points[1].transformed(saved_open.worldtransformation)
        click(control_point, None)
        panel = viewer.ui.sidebar.object_setting
        for entry, endpoints in ((saved_open, (moved_start, end)), (saved_closed, (seam,))):
            viewer.state.selection.replace((entry,))
            show_points = next(child.checkbox for child in panel.children if getattr(child, "label", None) is not None and child.label.text() == "Show points")
            show_points.setChecked(True)
            viewer.state.selection.clear()
            frame = viewport.grabFramebuffer()
            ratio = viewport.devicePixelRatioF()
            for endpoint in endpoints:
                projected = viewport.project_point(endpoint)
                assert projected is not None
                assert frame.pixelColor(round(projected.x * ratio), round(projected.y * ratio)).getRgb()[:3] == (0, 0, 255)
                assert display.query_snap_context_at((projected.x, projected.y), 18).winner is None
                click(endpoint, entry)
        click(control_point, None)

        viewport.makeCurrent()
        version = GL.glGetString(GL.GL_VERSION).decode()
        viewport.doneCurrent()
        report_path.write_text(json.dumps({"status": "passed", "platform": viewer.app.platformName(), "gl_version": version}))
    finally:
        viewport.close()
        window.close()


if __name__ == "__main__":
    _run_native(Path(sys.argv[1]), sys.argv[2])
