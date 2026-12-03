import json
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("curve_name", ["circle", "ellipse"])
def test_core_closed_curve_draws_and_picks_as_the_bound_scene_object(tmp_path, curve_name):
    report_path = tmp_path / f"{curve_name}-viewport.json"
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), str(report_path), curve_name], cwd=tmp_path, capture_output=True, text=True, timeout=30, check=False)
    report = json.loads(report_path.read_text()) if report_path.exists() else {}
    output = result.stdout + result.stderr
    if report.get("status") == "unavailable" or (not report and "no qt platform plugin could be initialized" in output.lower()):
        pytest.skip(f"A native Qt/OpenGL context is unavailable: {report or output.strip()}")
    assert result.returncode == 0, output
    assert report.get("status") == "passed", report
    print(report)


def _run_native(report_path: Path, curve_name: str) -> None:
    from OpenGL import GL
    from PySide6.QtCore import QPoint
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from compas.colors import Color
    from compas.data import json_dump
    from compas.datastructures import Mesh
    from compas.geometry import Circle
    from compas.geometry import Ellipse
    from compas.geometry import Frame
    from compas.geometry import Translation
    from compas.scene import Scene
    from compas_viewer import Viewer
    from compas_viewer.commands import load_from_file
    from compas_viewer.config import Config

    config = Config()
    config.renderer.show_grid = False
    config.renderer.backgroundcolor = Color.black()
    config.renderer.selectioncolor = Color.from_hex("#FF6A00")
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

        def curve_in_frame(frame):
            return Circle(1.0, frame=frame) if curve_name == "circle" else Ellipse(1.0, 0.56, frame=frame)

        scene = Scene()
        placement = Translation.from_vector((-1.4, 0.55, 0.3))
        group = scene.add_group("Curve placement", transformation=placement)
        curve = curve_in_frame(Frame((0.2, 0.15, 0), (0, 1, 0), (-1, 0, 1)))
        entry = scene.add(curve, parent=group, linecolor=Color.red(), linewidth=4, pointcolor=Color.green(), pointsize=12)
        covered = curve.point_at(0.75).transformed(placement)
        x, y = covered.x, covered.y
        occluder = Mesh.from_vertices_and_faces([(x - 0.2, y - 0.2, 1.8), (x + 0.2, y - 0.2, 1.8), (x + 0.2, y + 0.2, 1.8), (x - 0.2, y + 0.2, 1.8)], [[0, 1, 2, 3]])
        blocker = scene.add(occluder, show_edges=False)
        saved = scene.to_jsonstring()
        viewer._attach_core_scene(scene)
        assert scene.object(entry.guid) is entry and entry.item is curve
        assert set(scene.item_store) == {curve.guid, occluder.guid}
        assert scene.to_jsonstring() == saved
        lines = display._drawings[entry.guid]._lines_data
        assert lines is not None
        positions, _, segments = lines
        assert positions == [list(point) for point in curve.to_polyline()]
        assert positions[0] == positions[-1]
        assert segments == [(index, index + 1) for index in range(128)]

        def screen(point):
            projected = viewport.project_point(point)
            assert projected is not None
            return QPoint(round(projected.x), round(projected.y))

        def click(position, expected):
            QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=position)
            assert viewer.state.selection.objects == ((expected,) if expected is not None else ())
            tree = viewer.ui.sidebar.sceneform.widget
            assert [row.node for row in tree.selectedItems()] == ([expected] if expected is not None else [])

        def show_channel(attribute, visible):
            viewer.state.selection.replace((entry,))
            panel = viewer.ui.sidebar.object_setting
            control = next(child for child in panel.children if getattr(getattr(child, "obj", None), "name", None) == attribute)
            control.checkbox.setChecked(visible)
            viewer.state.selection.replace(())

        def pixel(position):
            image = viewport.grabFramebuffer()
            ratio = viewport.devicePixelRatioF()
            return image.pixelColor(round(position.x() * ratio), round(position.y() * ratio)).getRgb()[:3]

        # Use the midpoint parameter of the closing segment to probe the seam.
        rim = screen(curve.point_at(1 - 0.5 / 128).transformed(placement))
        center = screen(curve.center.transformed(placement))
        assert pixel(rim) == (255, 0, 0)
        click(rim, entry)
        assert pixel(rim) == config.renderer.selectioncolor.rgb255
        panel = viewer.ui.sidebar.object_setting
        attributes = {child.obj.name for child in panel.children if hasattr(child, "obj")}
        assert {"show", "show_lines", "show_points", "linecolor", "linewidth"} <= attributes
        assert not {"show_surfaces", "surfacecolor"} & attributes
        click(center, None)
        click(screen(covered), blocker)
        snaps = display.query_snap_context_at((rim.x(), rim.y()), 18)
        assert snaps.winner is None and not snaps.points

        buffers = viewport._buffers[display._source]
        pick_ids = display._pick_colors.copy()
        show_channel("show_points", True)
        assert pixel(center) == (0, 255, 0)
        click(center, entry)
        assert pixel(center) == config.renderer.selectioncolor.rgb255
        click(rim, entry)
        show_channel("show_lines", False)
        assert not entry.show_lines and entry.show_points
        assert pixel(rim) == (0, 0, 0) and pixel(center) == (0, 255, 0)
        click(rim, None)
        click(center, entry)
        show_channel("show", False)
        assert pixel(rim) == pixel(center) == (0, 0, 0)
        click(rim, None)
        click(center, None)
        show_channel("show", True)
        click(rim, None)
        click(center, entry)
        show_channel("show_lines", True)
        click(rim, entry)
        show_channel("show_points", False)
        click(center, None)
        assert viewport._buffers[display._source] is buffers and display._pick_colors == pick_ids
        assert entry.item is curve and scene.to_jsonstring() == saved

        show_channel("show_points", True)
        show_channel("show_lines", False)
        path = report_path.parent / "Curve.scene" / "scene.json"
        data = path.parent / "data"
        data.mkdir(parents=True)
        for item in scene.item_store.values():
            json_dump(item, data / f"{item.guid}.json")
        json_dump(scene, path)
        assert load_from_file(viewer, path)
        reopened = viewer._document.object(entry.guid)
        assert type(reopened.item) is type(curve) and reopened.item.guid == curve.guid and reopened.item.__data__ == curve.__data__
        assert reopened.show_points and not reopened.show_lines
        click(rim, None)
        click(center, reopened)

        # Put the outer side of the closure on the clicked pixel's sample row.
        # The two independently rendered segment ends leave a gap there.
        pixels_per_unit = viewport.width() / (2 * viewport.camera.distance)
        flat = curve_in_frame(Frame((0, -0.4999 / pixels_per_unit, 0), (1, 0, 0), (0, 1, 0)))
        flat_scene = Scene()
        flat_entry = flat_scene.add(flat, linecolor=Color.red(), linewidth=3)
        viewer._attach_core_scene(flat_scene)
        seam = screen(flat.point_at(0))
        click(seam, flat_entry)
        click(screen(flat.center), None)

        x, y, _ = flat.point_at(0)
        cap = Mesh.from_vertices_and_faces([(x - 0.1, y - 0.1, 1), (x + 0.1, y - 0.1, 1), (x + 0.1, y + 0.1, 1), (x - 0.1, y + 0.1, 1)], [[0, 1, 2, 3]])
        front = flat_scene.add(cap, show_edges=False)
        viewer._attach_core_scene(flat_scene)
        click(seam, front)

        viewport.makeCurrent()
        version = GL.glGetString(GL.GL_VERSION).decode()
        viewport.doneCurrent()
        report_path.write_text(json.dumps({"status": "passed", "platform": viewer.app.platformName(), "gl_version": version}))
    finally:
        viewport.close()
        window.close()


if __name__ == "__main__":
    _run_native(Path(sys.argv[1]), sys.argv[2])
