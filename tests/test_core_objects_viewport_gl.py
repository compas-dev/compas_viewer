import json
import subprocess
import sys
from pathlib import Path

import pytest

_VECTOR_SIZE = 0.22
_VECTOR_COLOR = "#D47550"
_FRAME_POINT_COLOR = "#D85BEA"


def test_core_polygons_and_reference_glyphs_pick_and_round_trip(tmp_path):
    report_path = tmp_path / "core-objects-viewport.json"
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), str(report_path)], cwd=tmp_path, capture_output=True, text=True, timeout=45, check=False)
    report = json.loads(report_path.read_text()) if report_path.exists() else {}
    output = result.stdout + result.stderr
    if report.get("status") == "unavailable" or (not report and "no qt platform plugin could be initialized" in output.lower()):
        pytest.skip(f"A native Qt/OpenGL context is unavailable: {report or output.strip()}")
    assert result.returncode == 0, output
    assert report.get("status") == "passed", report
    print(report)


def _fixture():
    from compas.colors import Color
    from compas.geometry import Frame
    from compas.geometry import PlanarRegion
    from compas.geometry import Plane
    from compas.geometry import Point
    from compas.geometry import Polygon
    from compas.geometry import Polyhedron
    from compas.geometry import Translation
    from compas.geometry import Vector
    from compas.scene import Scene

    scene = Scene(name="Core polygons and reference glyphs")
    geometry = scene.add_group("Polygonal geometry", transformation=Translation.from_vector((0.10, 0.07, 0)))
    references = scene.add_group("Reference glyphs")
    style = {"linecolor": Color.from_hex("#393D58"), "linewidth": 3.0}
    polygon = Polygon([(-1.2, -1, 0), (1.2, -1, 0), (1.2, -0.2, 0), (-0.2, -0.2, 0), (-0.2, 1, 0), (-1.2, 1, 0)])
    region = PlanarRegion(
        [(-1.15, -1, 0), (1.15, -1, 0), (1.15, 1, 0), (-1.15, 1, 0)],
        holes=[[(-0.43, -0.38, 0), (-0.43, 0.38, 0), (0.43, 0.38, 0), (0.43, -0.38, 0)]],
    )
    polyhedron = Polyhedron.from_platonicsolid(6)
    frame = Frame((-0.5, 0.1, 0.2), (1, 0, 0), (0, 0.6, 0.8))
    plane = Plane((0, 0, 0), (0.8, 0, 0.6))
    vector = Vector(1.80, 0, 0)
    anchor = Point(-0.95, -0.36, 0.15)
    cases = [
        (polygon, (-3.5, 1.55), geometry, "#DC9B5D", {"a filled arm": (Point(-0.65, 0.58, 0), True), "concave notch": (Point(0.60, 0.58, 0), False)}, {}),
        (region, (0, 1.55), geometry, "#59B8A5", {"material": (Point(0.81, 0.33, 0), True), "hole": (Point(0, 0, 0), False)}, {}),
        (polyhedron, (3.5, 1.55), geometry, "#8B9BCB", {"upper face": (Point(0.3, -0.35, max(vertex[2] for vertex in polyhedron.vertices)), True)}, {}),
        (frame, (-3.5, -1.7), references, "#718DB8", {}, {"size": 1.55, "show_surfaces": False, "pointsize": 10, "pointcolor": Color.from_hex(_FRAME_POINT_COLOR)}),
        (plane, (0, -1.7), references, "#DB93A4", {"surface": (Point(-0.22, 0.27, 0.22 * 0.8 / 0.6), True)}, {"size": 0.84}),
        (vector, (3.5, -1.7), references, _VECTOR_COLOR, {"anchored shaft": (anchor + vector * 0.32, True)}, {"anchor": anchor, "linecolor": Color.from_hex(_VECTOR_COLOR)}),
    ]
    landmarks = {}
    for item, (x, y), parent, surface, probes, options in cases:
        entry = scene.add(
            item,
            parent=parent,
            name=type(item).__name__,
            surfacecolor=Color.from_hex(surface),
            transformation=Translation.from_vector((x, y, 0)),
            **{**style, **options},
        )
        if item is frame:
            probes.update({f"{axis.upper()} axis at custom size": (frame.point + getattr(frame, f"{axis}axis") * (entry.size * 0.8), True) for axis in "xyz"})
        landmarks[entry.guid] = probes
    return scene, landmarks


def _check_channels(viewer, document):
    import numpy as np

    from compas.colors import Color
    from compas.geometry import PlanarRegion
    from compas.geometry import Polygon
    from compas.geometry import Polyhedron
    from compas.scene import FrameObject
    from compas.scene import PlaneObject
    from compas.scene import VectorObject

    def segments(data):
        positions, _, indices = data
        return {frozenset((tuple(positions[start]), tuple(positions[end]))) for start, end in indices}

    for entry in document.objects:
        item = entry.item
        if item is None:
            continue
        drawing = viewer._scene_display._drawings[entry.guid]
        if isinstance(item, (Polygon, PlanarRegion, Polyhedron)):
            if isinstance(item, Polyhedron):
                vertices = item.vertices
                expected = {frozenset((tuple(vertices[a]), tuple(vertices[b]))) for a, b in item.edges}
            else:
                boundaries = item.boundaries if isinstance(item, PlanarRegion) else [item]
                expected = {frozenset((tuple(a), tuple(b))) for boundary in boundaries for a, b in zip(boundary.points, boundary.points[1:] + boundary.points[:1], strict=True)}
            assert segments(drawing._lines_data) == expected
            positions, _, indices = drawing._points_data
            assert {tuple(positions[index]) for index in indices} == {tuple(vertex) for vertex in item.vertices}
            assert len(drawing._frontfaces_data[2]) == len(item.triangulated().triangles)
        elif isinstance(entry, FrameObject):
            coordinates, colors, indices = drawing._lines_data
            assert len(indices) == 3
            for (a, b), axis, color in zip(indices, (item.xaxis, item.yaxis, item.zaxis), (Color.red(), Color.green(), Color.blue()), strict=True):
                assert colors[a] == colors[b] == color
                np.testing.assert_allclose(list(coordinates[a]), list(item.point))
                np.testing.assert_allclose(list(coordinates[b]), list(item.point + axis * entry.size))
            positions, point_colors, elements = drawing._points_data
            assert [list(positions[index]) for index in elements] == [list(item.point)]
            assert point_colors[0] == entry.pointcolor
        elif isinstance(entry, PlaneObject):
            assert segments(drawing._lines_data) == {frozenset((tuple(item.point), tuple(item.point + item.normal * entry.size)))}
            face_positions, _, triangles = drawing._frontfaces_data
            assert len(triangles) == 2
            deltas = np.asarray([list(point) for point in face_positions]) - np.asarray(list(item.point))
            np.testing.assert_allclose(np.linalg.norm(deltas, axis=1), np.sqrt(2) * entry.size)
            np.testing.assert_allclose(deltas @ np.asarray(list(item.normal)), 0, atol=1e-12)
        elif isinstance(entry, VectorObject):
            shaft_end = entry.anchor + item * (1 - _VECTOR_SIZE)
            assert segments(drawing._lines_data) == {frozenset((tuple(entry.anchor), tuple(shaft_end)))}
            face_positions, colors, triangles = drawing._frontfaces_data
            (triangle,) = triangles
            assert [tuple(face_positions[index]) for index in triangle] == [tuple(entry.anchor + item), tuple(shaft_end), tuple(shaft_end)]
            assert all(colors[index] == entry.linecolor for index in triangle)


def _click(viewer, pos, expected, label, *, excluded=None):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    viewport = viewer._drawing_widget
    window = viewer.ui.window.widget
    assert viewport.rect().contains(pos), (label, pos)
    QTest.mouseClick(window.windowHandle(), Qt.MouseButton.LeftButton, pos=viewport.mapTo(window, pos))
    selected = viewer.state.selection.objects
    if excluded is None:
        assert selected == ((expected,) if expected is not None else ()), (label, selected)
    else:
        assert excluded not in selected, (label, selected)
    assert [row.node for row in viewer.ui.sidebar.sceneform.widget.selectedItems()] == list(selected)


def _check_picks(viewer, document, landmarks):
    from PySide6.QtCore import QPoint

    viewport = viewer._drawing_widget
    viewport.zoom_extents()
    for guid, probes in landmarks.items():
        entry = document.object(guid)
        for label, (local, hit) in probes.items():
            world = local.transformed(entry.worldtransformation)
            pixel = viewport.project_point(world)
            assert pixel is not None, (label, world)
            _click(viewer, QPoint(round(pixel.x), round(pixel.y)), entry if hit else None, label)
    viewer.state.selection.clear()


def _set_visibility(viewer, entry, label, checked):
    from compas_viewer.components.booleantoggle import BooleanToggle

    viewer.state.selection.replace((entry,))
    panel = viewer.ui.sidebar.object_setting
    toggle = next(child.checkbox for child in panel.children if isinstance(child, BooleanToggle) and child.label.text() == label)
    toggle.setChecked(checked)


def _check_frame_point(viewer, document, frame):
    from compas.colors import Color
    from compas.geometry import Vector
    from compas_viewer.renderer._drawing import Drawing

    viewport = viewer._drawing_widget
    _set_visibility(viewer, frame, "Show lines", False)
    _set_visibility(viewer, frame, "Show point", False)
    _check_picks(viewer, document, {frame.guid: {"hidden Frame origin": (frame.item.point, False)}})
    _set_visibility(viewer, frame, "Show point", True)
    _check_picks(viewer, document, {frame.guid: {"visible Frame origin": (frame.item.point, True)}})
    world = frame.item.point.transformed(frame.worldtransformation)
    origin = viewport.project_point(world)
    assert origin is not None
    scale = viewport.devicePixelRatioF()
    x, y = round(origin.x * scale), round(origin.y * scale)
    expected = Color.from_hex(_FRAME_POINT_COLOR).rgb255
    frame_image = viewport.grabFramebuffer()
    core = [(px, py) for px in range(x - 2, x + 3) for py in range(y - 2, y + 3) if frame_image.pixelColor(px, py).getRgb()[:3] == expected]
    assert len(core) == 25
    _set_visibility(viewer, frame, "Show lines", True)
    viewer.state.selection.clear()
    frame_image = viewport.grabFramebuffer()
    assert all(frame_image.pixelColor(px, py).getRgb()[:3] == expected for px, py in core)

    # A distinct foreground line still covers the point at the same pixel.
    source = object()
    crossing = Color.cyan()
    viewport.set_drawings(
        source,
        [Drawing(_lines_data=([world + Vector(-0.2, 0, 1), world + Vector(0.2, 0, 1)], [crossing] * 2, [(0, 1)]), show_lines=True, linewidth=6)],
    )
    try:
        assert viewport.grabFramebuffer().pixelColor(x, y).getRgb()[:3] == crossing.rgb255
    finally:
        viewport.set_drawings(source, [])


def _check_isolated_picks(viewer, document):
    from compas.geometry import Point

    entries = {entry.name: entry for entry in document.objects}
    region, plane, vector = (entries[name] for name in ("PlanarRegion", "Plane", "Vector"))
    for entry, probes in (
        (
            region,
            {
                "outer perimeter": (Point(0, -1, 0), True),
                "hole perimeter": (Point(0, 0.38, 0), True),
                "hole": (Point(0, 0, 0), False),
                "material with faces hidden": (Point(0.81, 0.33, 0), False),
            },
        ),
        (plane, {"isolated normal at custom size": (plane.item.point + plane.item.normal * (plane.size * 0.85), True)}),
    ):
        _set_visibility(viewer, entry, "Show surfaces", False)
        _check_picks(viewer, document, {entry.guid: probes})
        _set_visibility(viewer, entry, "Show surfaces", True)

    _check_frame_point(viewer, document, entries["Frame"])
    _check_arrowhead(viewer, document, vector)


def _check_arrowhead(viewer, document, vector):
    import numpy as np
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QImage

    from compas.colors import Color

    viewport = viewer._drawing_widget
    rgb = Color.from_hex(_VECTOR_COLOR).rgb255

    def project(local):
        pixel = viewport.project_point(local.transformed(vector.worldtransformation))
        assert pixel is not None
        return np.array((pixel.x, pixel.y))

    _set_visibility(viewer, vector, "Show lines", False)
    for view in ("top", "perspective", "right"):
        viewport._set_view(view)
        viewport.zoom_extents()
        viewer.state.selection.clear()
        start, tip = (project(point) for point in (vector.anchor, vector.anchor + vector.item))
        frame = viewport.grabFramebuffer().convertToFormat(QImage.Format.Format_RGB888)
        colors = np.frombuffer(frame.constBits(), dtype=np.uint8).reshape(frame.height(), frame.bytesPerLine())[:, : frame.width() * 3].reshape(frame.height(), frame.width(), 3)
        ys, xs = np.where(np.all(colors == rgb, axis=2))
        head_pixels = np.column_stack((xs, ys)) / viewport.devicePixelRatioF()
        assert len(head_pixels) > 30, (view, "missing filled head")
        assert np.linalg.norm(head_pixels - tip, axis=1).min() < 4, (view, "head detached from the vector tip")
        center = head_pixels.mean(axis=0)
        direction = tip - start
        if view == "right":
            # The vector points along the right camera's axis. Its projected
            # shaft collapses, yet the head must remain visibly filled.
            assert np.linalg.norm(direction) < 0.1
            along = np.array((0.0, -1.0))
        else:
            along = direction / np.linalg.norm(direction)
        normal = np.array((-along[1], along[0]))
        height = np.ptp(head_pixels @ along)
        width = np.ptp(head_pixels @ normal)
        assert 0.32 < width / height < 0.54, (view, width, height)
        head = QPoint(round(center[0]), round(center[1]))
        _click(viewer, head, vector, f"{view} filled head")
        _set_visibility(viewer, vector, "Show surfaces", False)
        _click(viewer, head, None, f"{view} hidden head", excluded=vector)
        _set_visibility(viewer, vector, "Show surfaces", True)

    viewport._set_view("top")
    shaft = vector.anchor + vector.item * 0.32
    _check_picks(viewer, document, {vector.guid: {"hidden shaft": (shaft, False)}})
    _set_visibility(viewer, vector, "Show surfaces", False)
    _set_visibility(viewer, vector, "Show lines", True)
    _check_picks(viewer, document, {vector.guid: {"anchored shaft": (shaft, True)}})
    _set_visibility(viewer, vector, "Show surfaces", True)
    viewer.state.selection.clear()


def _run_native(report_path: Path) -> None:
    from unittest.mock import patch

    from OpenGL import GL
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QMessageBox

    from compas.data import json_dump
    from compas.geometry import Translation
    from compas_viewer import Viewer
    from compas_viewer.commands import load_from_file
    from compas_viewer.config import Config

    config = Config(vectorsize=_VECTOR_SIZE)
    config.window.title = "COMPAS Viewer | Core geometry verification"
    config.window.width = 1150
    config.window.height = 690
    config.renderer.rendermode = "lighted"
    viewer = Viewer(config, _standalone_viewport=True)
    viewport = viewer._drawing_widget
    window = viewer.ui.window.widget
    viewer.running = True
    viewer.ui.init()
    viewer.app.processEvents()

    try:
        if not viewport.isValid():
            report_path.write_text(json.dumps({"status": "unavailable", "platform": viewer.app.platformName()}))
            return
        assert QTest.qWaitForWindowExposed(window, 3000) and viewport.view == "top"
        scene, landmarks = _fixture()
        path = report_path.parent / "CoreObjects.scene" / "scene.json"
        data = path.parent / "data"
        data.mkdir(parents=True)
        for item in scene.item_store.values():
            json_dump(item, data / f"{item.guid}.json")
        json_dump(scene, path)
        payloads = {filename: filename.read_bytes() for filename in data.glob("*.json")}

        with patch.object(QMessageBox, "warning", side_effect=lambda *args: pytest.fail(str(args[-1]))):
            assert load_from_file(viewer, path)
            opened = viewer._document
            _check_channels(viewer, opened)
            _check_picks(viewer, opened, landmarks)
            frame = next(obj for obj in opened.objects if obj.name == "Frame")
            assert not frame.show_points
            _check_frame_point(viewer, opened, frame)
            group = next(obj for obj in opened.objects if obj.name == "Polygonal geometry")
            viewer.transform_objects((group,), Translation.from_vector((0.24, -0.12, 0)))
            (save_action,) = viewer.ui.menubar._command_actions["viewer.save_scene"]
            save_action.trigger()
            assert json.loads((path.parent / "current.json").read_text())["scene.json"]
            assert {filename: filename.read_bytes() for filename in payloads} == payloads

            assert load_from_file(viewer, path)
            reopened = viewer._document
            assert reopened is not opened and reopened.guid == scene.guid
            assert reopened.object(group.guid).worldtransformation == group.worldtransformation
            assert reopened.object(frame.guid).show_points
            for guid in landmarks:
                original, restored = scene.object(guid), reopened.object(guid)
                assert type(restored.item) is type(original.item)
                assert restored.item_guid == original.item_guid and restored.item.__data__ == original.item.__data__
                assert restored.__data__ == opened.object(guid).__data__
            _check_channels(viewer, reopened)
            _check_picks(viewer, reopened, landmarks)
            _check_isolated_picks(viewer, reopened)

        viewport.makeCurrent()
        gl_version = GL.glGetString(GL.GL_VERSION).decode()
        viewport.doneCurrent()
        ratio = viewport.devicePixelRatioF()
        report = {
            "status": "passed",
            "platform": viewer.app.platformName(),
            "gl_version": gl_version,
            "scale": ratio,
            "scene": str(path),
            "scene_guid": str(scene.guid),
            "landmarks": {str(guid): {label: (list(point), hit) for label, (point, hit) in probes.items()} for guid, probes in landmarks.items()},
        }
        report_path.write_text(json.dumps(report))
    finally:
        viewport.close()
        window.close()


if __name__ == "__main__":
    _run_native(Path(sys.argv[1]))
