import json
import subprocess
import sys
from pathlib import Path


def _run_native(mode: str, report: Path, *, benchmark_size: int | None) -> None:
    from math import hypot
    from math import isclose
    from statistics import median
    from time import perf_counter

    import numpy as np
    from OpenGL import GL
    from PySide6.QtCore import QEvent
    from PySide6.QtCore import QPointF
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtTest import QTest

    from compas.datastructures import Mesh
    from compas.geometry import Point
    from compas.geometry import Translation
    from compas.scene import ComponentAnchor
    from compas.scene import DistanceDimension
    from compas.scene import PointAnchor
    from compas.scene import Scene
    from compas_viewer import Viewer
    from compas_viewer.config import Config

    config = Config()
    config.window.width = 720
    config.window.height = 540
    config.renderer.view = "top"
    config.renderer.show_grid = False
    config.measurement.unit = "m"
    config.measurement.precision = 2
    config.ui.menubar.show = False
    config.ui.toolbar.show = False
    config.ui.sidebar.show = False
    config.ui.statusbar.show = False
    config.ui.sidedock.show = False
    replacement = mode == "replacement"
    viewer = Viewer(config, _standalone_viewport=replacement)
    widget = viewer._drawing_widget
    widget.setFixedSize(720, 540)
    window = viewer.ui.window.widget
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    overlay = viewer.ui.viewport._overlay_canvas
    viewer.running = True
    viewer.ui.init()
    viewer.app.processEvents()
    if not widget.isValid():
        report.write_text(json.dumps({"status": "unavailable", "platform": viewer.app.platformName()}))
        window.close()
        return
    widget.makeCurrent()
    gl_version = GL.glGetString(GL.GL_VERSION).decode()
    widget.doneCurrent()
    report.write_text(json.dumps({"status": "available", "gl_version": gl_version}))

    def attach(scene, entry):
        if replacement:
            viewer._attach_core_scene(scene)
        else:
            viewer.scene = scene
            viewer.refresh_geometry()
        widget.camera.reset_position(view="top")
        widget.camera.distance = 5.0
        widget.update()
        viewer.app.processEvents()
        viewer.start_distance_inspection()
        return viewer._document.object(entry.guid)

    def project(coords):
        projected = widget.project_point(Point(*coords))
        assert projected is not None
        return projected.x, projected.y

    def hover(cursor):
        viewer._update_measurement_hover(cursor)
        return viewer.state.measurement.hover_snap

    def guide_points():
        measurement = viewer.state.measurement
        display = viewer._scene_display
        if display is None:
            return measurement.available_points
        guid = measurement._guide_object_guid
        return display.snap_guides(guid) if guid is not None else ()

    def hover_event(cursor):
        local = QPointF(*cursor)
        event = QMouseEvent(QEvent.Type.MouseMove, local, widget.mapToGlobal(local), Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
        viewer.app.sendEvent(widget, event)
        return viewer.state.measurement.hover_snap

    def face_only(scene, vertices):
        mesh = Mesh.from_vertices_and_faces(vertices, [(0, 1, 2, 3)])
        return scene.add(mesh, show_vertices=False, show_edges=False, show_faces=True)

    def assert_anchor(snap, entry, key, coordinates):
        assert snap is not None and snap.object_guid == entry.guid and snap.component == key
        assert list(snap.point) == list(coordinates)

    timings = {}
    acquisition_elapsed = []
    acquire = widget._acquire_snap_buffers

    def timed_acquire(region):
        start = perf_counter()
        result = acquire(region)
        acquisition_elapsed.append(perf_counter() - start)
        return result

    def timed_hover(cursor):
        acquisition_elapsed.clear()
        start = perf_counter()
        snap = hover(cursor)
        query_elapsed = perf_counter() - start
        assert snap is not None and len(acquisition_elapsed) == 1
        start = perf_counter()
        image = overlay.grab()
        assert not image.isNull()
        overlay_elapsed = perf_counter() - start
        gpu_elapsed = acquisition_elapsed[0]
        return {
            "total": 1000 * (query_elapsed + overlay_elapsed),
            "gpu": 1000 * gpu_elapsed,
            "query_cpu": 1000 * (query_elapsed - gpu_elapsed),
            "overlay": 1000 * overlay_elapsed,
        }

    def write_result():
        report.write_text(
            json.dumps(
                {
                    "status": "passed",
                    "mode": mode,
                    "gl_version": gl_version,
                    "viewport": [widget.width(), widget.height()],
                    "device_pixel_ratio": widget.devicePixelRatioF(),
                    "timings_ms": timings,
                },
                indent=2,
            )
        )

    try:
        if benchmark_size is not None:
            widget._acquire_snap_buffers = timed_acquire
            side = benchmark_size
            coords = np.linspace(-3.5, 3.5, side)
            vertices = [(x, y, 0.0) for y in coords for x in coords]
            faces = [(i, i + 1, i + side + 1, i + side) for i in range(side * (side - 1)) if i % side != side - 1]
            scene = Scene()
            target = scene.add(Mesh.from_vertices_and_faces(vertices, faces), show_vertices=False, show_edges=False, show_faces=True)
            entry = attach(scene, target)
            center = (side * side) // 2
            initial = hover(project(vertices[center]))
            assert len(guide_points()) == side * side, (mode, side, len(guide_points()), initial)
            overlay.grab()
            samples = [timed_hover(project(vertices[center + side * (i // 5 - 2) + 3 * (i % 5 - 2)])) for i in range(25)]
            timings[str(side * side)] = {
                "median": {phase: round(median(sample[phase] for sample in samples), 2) for phase in samples[0]},
                "p95": {phase: round(float(np.percentile([sample[phase] for sample in samples], 95)), 2) for phase in samples[0]},
            }
            if replacement:
                widget.camera.distance = 4.0
                widget.update()
                timings[str(side * side)]["first_after_camera"] = timed_hover(project(vertices[center]))
                start_edit = perf_counter()
                viewer.set_mesh_vertex_position(entry, center, (0.0, 0.0, 0.08))
                timings[str(side * side)]["geometry_edit_ms"] = 1000 * (perf_counter() - start_edit)
                timings[str(side * side)]["first_after_geometry"] = timed_hover(project((0.0, 0.0, 0.08)))
                viewer.set_mesh_vertex_position(entry, center, (0.035, 0.0, 0.08))
                timings[str(side * side)]["first_after_screen_edit"] = timed_hover(project((0.035, 0.0, 0.08)))
            widget._acquire_snap_buffers = acquire

            if not replacement:
                write_result()
                return

        scene = Scene()
        xyz = (-2.0, -1.0, 0.0)
        behind_face = (-0.3, 0.0, -1.0)
        target = face_only(scene, [xyz, (1.0, -1.0, 0.0), (1.0, 1.0, 0.0), (-2.0, 1.0, 0.0), behind_face])
        occluder = face_only(scene, [(0.5, 0.5, 1.0), (1.5, 0.5, 1.0), (1.5, 1.5, 1.0), (0.5, 1.5, 1.0)])
        instance = scene.add(target.item, transformation=Translation.from_vector((4.0, 0.0, 0.0)), show_vertices=False, show_edges=True)
        entry = attach(scene, target)
        assert not entry.show_vertices
        cursor = project(xyz)
        assert_anchor(hover_event(cursor) if replacement else hover(cursor), entry, 0, xyz)
        guide_positions = guide_points()
        assert len(guide_positions) == 5
        guides = overlay.grab().toImage()
        guide_image = viewer._snap_guide_layer._image
        guide_x, guide_y = project((1.0, -1.0, 0.0))
        ratio = guides.devicePixelRatio()
        guide_color = guides.pixelColor(round(guide_x * ratio), round((guide_y - 5.0) * ratio))
        assert guide_color.alpha() > 0 and guide_color.blue() > guide_color.red()
        assert_anchor(hover((guide_x, guide_y)), entry, 1, (1.0, -1.0, 0.0))
        assert guide_points() is guide_positions
        overlay.grab()
        assert guide_image is not None and viewer._snap_guide_layer._image is guide_image
        assert hover(project(behind_face)) is None
        assert guide_points() is guide_positions
        assert hover(project((1.0, 1.0, 0.0))) is None
        assert viewer.state.measurement._guide_object_guid == occluder.guid
        assert hover((1.0, 1.0)) is None and guide_points() == ()

        display = viewer._scene_display
        assert display is not None
        manager = widget._buffers[display._source]
        buffer_ids = {channel: buffers.copy() for channel, buffers in manager.buffer_ids.items()}
        pick_ids = display._pick_colors.copy()
        hover(cursor)
        projection = display._snap_projection
        assert projection is not None
        retained_point = projection.points[1]

        widget.camera.distance = 3.5
        widget.update()
        viewer.app.processEvents()
        moved = project(xyz)
        assert abs(moved[0] - cursor[0]) > 18.0
        assert hover(cursor) is None
        assert_anchor(hover(moved), entry, 0, xyz)
        assert display._snap_projection is projection and projection.points[1] is retained_point

        edited_xyz = (-2.8, -1.9, 0.0)
        viewer.set_mesh_vertex_position(entry, 0, edited_xyz)
        viewer.app.processEvents()
        edited = project(edited_xyz)
        assert hover(moved) is None
        assert_anchor(hover(edited), entry, 0, edited_xyz)
        assert widget._buffers[display._source] is manager and manager.buffer_ids == buffer_ids
        assert display._pick_colors == pick_ids
        assert display._snap_projection is projection and projection.points[1] is retained_point
        translated = (edited_xyz[0] + 4.0, edited_xyz[1], edited_xyz[2])
        assert_anchor(hover(project(translated)), instance, 0, translated)
        assert viewer.undo()
        assert_anchor(hover(moved), entry, 0, xyz)
        assert viewer.redo()
        assert_anchor(hover(edited), entry, 0, edited_xyz)
        assert widget._buffers[display._source] is manager and manager.buffer_ids == buffer_ids
        if replacement:
            QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=QPointF(*edited).toPoint())
            first = viewer.state.measurement.first_snap
            assert_anchor(first, entry, 0, edited_xyz)
            QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=QPointF(*project((1.0, -1.0, 0.0))).toPoint())
            measurement = viewer.state.measurement.completed_inspection
            assert measurement is not None and isclose(measurement.distance, hypot(3.8, 0.9))

        scene = Scene()
        start, end, moved_end = (-2.0, -1.0, 0.0), (1.0, -1.0, 0.0), (2.0, -1.0, 0.0)
        mesh_object = attach(scene, face_only(scene, [start, end, (1.0, 1.0, 0.0), (-2.0, 1.0, 0.0)]))
        widget.grabFramebuffer()
        mesh_buffers = widget._buffers[display._source]
        pick_ids = display._pick_colors.copy()
        actions = viewer.ui.menubar._command_actions

        for count, mode in enumerate(("fixed", "associative")):
            (action,) = actions[f"viewer.add_{mode}_distance_dimension"]
            action.trigger()
            assert viewer.state.measurement.mode == mode
            assert_anchor(hover_event(project(start)), mesh_object, 0, start)
            QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=QPointF(*project(start)).toPoint())
            assert_anchor(viewer.state.measurement.first_snap, mesh_object, 0, start)
            assert len(scene.annotations) == count
            assert_anchor(hover_event(project(end)), mesh_object, 1, end)
            QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=QPointF(*project(end)).toPoint())
            assert len(scene.annotations) == count + 1
            assert not viewer.state.measurement.active and not guide_points()
            assert viewer.state.annotation_selection.objects == (scene.annotations[-1],)
            widget.grabFramebuffer()
            assert widget._buffers[display._source] is mesh_buffers and display._pick_colors == pick_ids

        fixed_entry, associative_entry = scene.annotations
        fixed, associative = fixed_entry.item, associative_entry.item
        assert isinstance(fixed, DistanceDimension) and isinstance(associative, DistanceDimension)
        assert isinstance(fixed.start, PointAnchor) and isinstance(fixed.end, PointAnchor)
        for vertex, anchor in enumerate((associative.start, associative.end)):
            assert isinstance(anchor, ComponentAnchor)
            assert anchor.object_guid == mesh_object.guid and anchor.component_type == "vertex" and anchor.component == vertex

        fixed_render, associative_render = widget._world_annotations[display._source]
        fixed_label = fixed_render._text_buffer

        def assert_dimensions(associative_end, label):
            assert scene.annotations == (fixed_entry, associative_entry)
            assert widget._world_annotations[display._source] == (fixed_render, associative_render)
            assert widget._buffers[display._source] is mesh_buffers and display._pick_colors == pick_ids
            np.testing.assert_allclose(fixed_render.resolved_points, [start, end])
            np.testing.assert_allclose(associative_render.resolved_points, [start, associative_end])
            assert fixed_render._label == "3.00 m" and fixed_render._text_buffer is fixed_label
            assert associative_render._label == label

        before_edit = widget.grabFramebuffer()
        assert_dimensions(end, "3.00 m")
        viewer.set_mesh_vertex_position(mesh_object, 1, moved_end)
        assert widget.grabFramebuffer() != before_edit
        assert_dimensions(moved_end, "4.00 m")
        (undo_action,) = actions["viewer.undo"]
        undo_action.trigger()
        assert widget.grabFramebuffer() == before_edit
        assert_dimensions(end, "3.00 m")

        write_result()
    finally:
        window.close()


def test_nearby_vertices_preserve_radius_depth_and_mesh_order(monkeypatch):
    import numpy as np

    from compas.datastructures import Mesh
    from compas.geometry import Transformation
    from compas.scene import MeshObject
    from compas.scene import Scene
    from compas_viewer.renderer._mesh_snapping import MeshSnapProjection

    def world(x, y, z=0.0):
        return x / 128.0 - 1.0, 1.0 - y / 128.0, z

    mesh = Mesh.from_vertices_and_faces([world(70, 64), world(58, 64), world(63, 64, 0.5), world(70, 70)], [])
    entry = Scene().add(mesh)
    assert isinstance(entry, MeshObject)
    projection = MeshSnapProjection(entry, np.eye(4), (256, 256))
    depths = np.full((256, 256), 0.5, dtype=np.float32)
    object_pixels = np.ones_like(depths, dtype=bool)
    original = projection._is_visible
    checked = []

    def visible(row, *args):
        checked.append(row)
        return original(row, *args)

    monkeypatch.setattr(projection, "_is_visible", visible)
    winner = projection.nearest((64.0, 64.0), 6.0, (0, 0), depths, object_pixels)
    assert winner is not None and winner.component == 0 and winner.screen_distance == 6.0
    assert checked == [2, 0]

    depths.fill(0.25)
    checked.clear()
    assert projection.nearest((64.0, 64.0), 6.0, (0, 0), depths, object_pixels) is None
    assert checked == [2, 0, 1]
    depths.fill(0.5)

    projection.move_vertex(0, world(110, 64), Transformation())
    checked.clear()
    winner = projection.nearest((64.0, 64.0), 6.0, (0, 0), depths, object_pixels)
    assert winner is not None and winner.component == 1
    assert checked == [2, 1]
    winner = projection.nearest((110.0, 64.0), 6.0, (0, 0), depths, object_pixels)
    assert winner is not None and winner.component == 0


def test_replacement_mesh_snapping_uses_visibility_and_refreshes_after_edits(tmp_path):
    import pytest

    report_path = tmp_path / "mesh-snapping.json"
    result = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "replacement", str(report_path)], cwd=tmp_path, capture_output=True, text=True, timeout=30, check=False
    )
    report = json.loads(report_path.read_text()) if report_path.exists() else {}
    output = result.stdout + result.stderr
    if report.get("status") == "unavailable" or (not report and "no qt platform plugin could be initialized" in output.lower()):
        pytest.skip(f"A native Qt/OpenGL context is unavailable: {report or output.strip()}")
    assert result.returncode == 0, output
    assert report.get("status") == "passed", report


if __name__ == "__main__":
    _run_native(sys.argv[1], Path(sys.argv[2]), benchmark_size=int(sys.argv[3]) if len(sys.argv) > 3 else None)
