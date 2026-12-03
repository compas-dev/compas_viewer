import json
import subprocess
import sys
from pathlib import Path

import pytest


def test_core_arc_draws_and_picks_after_reopening(tmp_path):
    report_path = tmp_path / "arc-viewport.json"
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), str(report_path)], cwd=tmp_path, capture_output=True, text=True, timeout=30, check=False)
    report = json.loads(report_path.read_text()) if report_path.exists() else {}
    output = result.stdout + result.stderr
    if report.get("status") == "unavailable" or (not report and "no qt platform plugin could be initialized" in output.lower()):
        pytest.skip(f"A native Qt/OpenGL context is unavailable: {report or output.strip()}")
    assert result.returncode == 0, output
    assert report.get("status") == "passed", report
    print(report)


def _run_native(report_path: Path) -> None:
    from math import pi

    from OpenGL import GL
    from PySide6.QtCore import QPoint
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from compas.colors import Color
    from compas.data import json_dump
    from compas.datastructures import Mesh
    from compas.geometry import Arc
    from compas.geometry import Frame
    from compas.geometry import Point
    from compas.geometry import Translation
    from compas.scene import Scene
    from compas_viewer import Viewer
    from compas_viewer._scene_document import save_scene_document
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
        placement = Translation.from_vector((-2, 0, 0))
        group = scene.add_group("Placement", transformation=placement)
        arc = Arc(1, pi, 0)
        entry = scene.add(arc, parent=group, linecolor=Color.red(), linewidth=5)
        loop = Arc(0.8, 0, 2 * pi, frame=Frame((2, 0, 0), (1, 0, 0), (0, 1, 0)))
        loop_entry = scene.add(loop, linecolor=Color.green(), linewidth=5)
        collapsed = Arc(0.5, 1, 1, frame=Frame((0, -2, 0), (1, 0, 0), (0, 1, 0)))
        collapsed_entry = scene.add(collapsed, show_points=True, pointcolor=Color.blue(), pointsize=12)
        x, y, _ = arc.point_at(0.75).transformed(placement)
        cover = Mesh.from_vertices_and_faces([(x - 0.2, y - 0.2, 0.5), (x + 0.2, y - 0.2, 0.5), (x + 0.2, y + 0.2, 0.5), (x - 0.2, y + 0.2, 0.5)], [[0, 1, 2, 3]])
        cover_entry = scene.add(cover, show_edges=False)
        path = report_path.parent / "Arcs.scene" / "scene.json"
        data = path.parent / "data"
        data.mkdir(parents=True)
        for item in scene.item_store.values():
            json_dump(item, data / f"{item.guid}.json")
        json_dump(scene, path)

        def pixel(point):
            projected = viewport.project_point(point)
            assert projected is not None
            return QPoint(round(projected.x), round(projected.y))

        def click(point, expected):
            QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=pixel(point))
            assert viewer.state.selection.objects == ((expected,) if expected is not None else ())
            tree = viewer.ui.sidebar.sceneform.widget
            assert [row.node for row in tree.selectedItems()] == ([expected] if expected is not None else [])

        assert load_from_file(viewer, path)
        reopened = viewer._document
        assert reopened.guid == scene.guid
        for source, obj in ((arc, entry), (loop, loop_entry), (collapsed, collapsed_entry)):
            restored = reopened.object(obj.guid)
            assert isinstance(restored.item, Arc) and restored.item.guid == source.guid and restored.item.__data__ == source.__data__
            drawing = display._drawings[obj.guid]
            positions, _, segments = drawing._lines_data
            expected = list(source.to_polyline()) if source.angle else []
            assert positions == [list(point) for point in expected]
            assert len(segments) == len(expected[1:])
            assert not drawing.show_faces and not drawing._measurement_points

        sample = arc.point_at(0.25).transformed(placement)
        click(sample, reopened.object(entry.guid))
        click(Point(-2, 0, 0), None)
        click(Point(-2, -1, 0), None)
        click(Point(x, y, 0), reopened.object(cover_entry.guid))
        click(loop.point_at(0), reopened.object(loop_entry.guid))
        click(collapsed.center, reopened.object(collapsed_entry.guid))
        click(collapsed.point_at(0), None)
        screen = pixel(sample)
        snaps = display.query_snap_context_at((screen.x(), screen.y()), 18)
        assert snaps.winner is None and not snaps.points

        opened_arc = reopened.object(entry.guid)
        panel = viewer.ui.sidebar.object_setting
        for visible, expected_pick in ((False, None), (True, opened_arc)):
            viewer.state.selection.replace((opened_arc,))
            show = next(child.checkbox for child in panel.children if getattr(child, "label", None) is not None and child.label.text() == "Visible")
            show.setChecked(visible)
            click(sample, expected_pick)

        payload = data / f"{arc.guid}.json"
        original_payload = payload.read_bytes()
        opened_arc.show_points = True
        save_scene_document(path, reopened)
        assert payload.read_bytes() == original_payload and load_from_file(viewer, path)
        saved_arc = viewer._document.object(entry.guid)
        assert saved_arc.show_points and saved_arc.item.guid == arc.guid
        click(sample, saved_arc)
        click(Point(-2, 0, 0), saved_arc)

        viewport.makeCurrent()
        version = GL.glGetString(GL.GL_VERSION).decode()
        viewport.doneCurrent()
        report_path.write_text(json.dumps({"status": "passed", "platform": viewer.app.platformName(), "gl_version": version}))
    finally:
        viewport.close()
        window.close()


if __name__ == "__main__":
    _run_native(Path(sys.argv[1]))
