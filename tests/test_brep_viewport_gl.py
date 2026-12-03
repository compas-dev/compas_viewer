import json
import subprocess
import sys
from pathlib import Path

import pytest


def test_shared_brep_drawings_use_the_settings_of_each_occurrence():
    pytest.importorskip("compas_occ")
    pytest.importorskip("OCC.Core.BRep")

    from compas.colors import Color
    from compas.geometry import Translation
    from compas_viewer.renderer._drawing import scene_drawings

    scene, _, _, first, _ = _fixture()
    second = scene.add(
        first.item,
        transformation=Translation.from_vector((0, 4, 0)),
        surfacecolor=Color.red(),
        linecolor=Color.blue(),
        pointcolor=Color.green(),
        show_surfaces=False,
    )
    drawings = scene_drawings(scene)
    first_drawing = drawings[first.guid]
    second_drawing = drawings[second.guid]

    assert first.item is second.item
    assert first_drawing.transformation == first.worldtransformation
    assert second_drawing.transformation == second.worldtransformation
    assert first_drawing.show_faces and not second_drawing.show_faces
    for channel, color in (("_frontfaces_data", "surfacecolor"), ("_lines_data", "linecolor"), ("_points_data", "pointcolor")):
        for occurrence, drawing in ((first, first_drawing), (second, second_drawing)):
            data = getattr(drawing, channel)
            assert data is not None and len(data[1])
            assert all(value == getattr(occurrence, color) for value in data[1])


def test_occ_brep_faces_and_topology_display_and_pick_in_the_native_viewport(tmp_path):
    pytest.importorskip("compas_occ")
    pytest.importorskip("OCC.Core.BRep")
    report_path = tmp_path / "brep-viewport.json"
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), str(report_path)], cwd=tmp_path, capture_output=True, text=True, timeout=45, check=False)
    report = json.loads(report_path.read_text()) if report_path.exists() else {}
    output = result.stdout + result.stderr
    if report.get("status") == "unavailable" or (not report and "no qt platform plugin could be initialized" in output.lower()):
        pytest.skip(f"A native Qt/OpenGL context is unavailable: {report or output.strip()}")
    assert result.returncode == 0, output
    assert report.get("status") == "passed", report
    print(report)


def _fixture():
    from math import sqrt

    from compas.colors import Color
    from compas.geometry import Brep
    from compas.geometry import Circle
    from compas.geometry import Cylinder
    from compas.geometry import Frame
    from compas.geometry import Plane
    from compas.geometry import Point
    from compas.geometry import Translation
    from compas.scene import Scene
    from compas_occ.brep import OCCBrepEdge
    from compas_occ.brep import OCCBrepFace
    from compas_occ.brep import OCCBrepLoop

    direction = sqrt(0.5)
    cylinder = Cylinder(1.35, 4, frame=Frame((0, 0, 0), (direction, 0, direction), (0, 1, 0)))
    solid = Brep.from_cylinder(cylinder)
    solid.units = "mm"

    outer_loop = OCCBrepLoop.from_edges([OCCBrepEdge.from_circle(Circle(1.85))])
    inner_loop = OCCBrepLoop.from_edges([OCCBrepEdge.from_circle(Circle(0.65))])
    annulus = OCCBrepFace.from_plane(Plane.worldXY(), boundary=outer_loop, holes=[inner_loop])
    trimmed = Brep(annulus.native_face)
    trimmed.units = "mm"

    scene = Scene(name="OCC BReps")
    solid_object = scene.add(solid, name="Tilted cylinder BRep", transformation=Translation.from_vector((-3.1, 0, 0)), surfacecolor=Color.from_hex("#F1AB59"))
    trimmed_object = scene.add(
        trimmed,
        name="Trimmed planar face BRep",
        transformation=Translation.from_vector((3.1, 0, 0)),
        surfacecolor=Color.from_hex("#48B39C"),
        linecolor=Color.from_hex("#283A65"),
        pointcolor=Color.from_hex("#D5414C"),
        linewidth=3,
        pointsize=9,
    )
    landmarks = {
        solid_object.guid: {
            "cap": (cylinder.end, True),
            "side": (cylinder.frame.point + cylinder.frame.xaxis * cylinder.radius, True),
        },
        trimmed_object.guid: {
            "material": (Point(1.22, 0.38, 0), True),
            "inside rim": (Point(0.78, 0, 0), True),
            "hole": (Point(0, 0, 0), False),
            "outside face": (Point(2.05, 0, 0), False),
        },
    }
    return scene, cylinder, solid_object, trimmed_object, landmarks


def _check_topology(viewer, entry):
    from math import sqrt

    import numpy as np
    from PySide6.QtCore import QPoint
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from compas.geometry import Point
    from compas_viewer.components.booleantoggle import BooleanToggle

    viewport = viewer._drawing_widget
    window = viewer.ui.window.widget
    display = viewer._scene_display
    panel = viewer.ui.sidebar.object_setting
    drawing = display._drawings[entry.guid]
    vertices = entry.item.points
    assert len(vertices) == 2
    assert drawing._points_data is not None
    positions, _, indices = drawing._points_data
    np.testing.assert_array_equal(np.asarray(positions)[list(indices)], [list(point) for point in vertices])
    assert not drawing._measurement_points
    assert drawing._lines_data is not None
    edge_points, _, segments = drawing._lines_data
    # Each segment is part of one of the two circular trims.
    radii = np.linalg.norm(np.asarray(edge_points)[:, :2], axis=1)
    assert set(np.round(radii, 2)) == {0.65, 1.85}
    segment_radii = radii[segments]
    np.testing.assert_allclose(segment_radii[:, 0], segment_radii[:, 1])

    def controls():
        viewer.state.selection.replace((entry,))
        return {child.label.text(): child for child in panel.children if isinstance(child, BooleanToggle)}

    def toggle(label):
        control = controls()[label]
        panel.widget.ensureWidgetVisible(control.widget)
        QTest.mouseClick(control.checkbox, Qt.MouseButton.LeftButton, pos=QPoint(8, control.checkbox.height() // 2))

    def pick(point, expected):
        projected = viewport.project_point(point.transformed(entry.worldtransformation))
        assert projected is not None
        pos = QPoint(round(projected.x), round(projected.y))
        assert viewport.rect().contains(pos)
        QTest.mouseClick(window.windowHandle(), Qt.MouseButton.LeftButton, pos=viewport.mapTo(window, pos))
        assert viewer.state.selection.objects == expected, (point, expected, viewer.state.selection.objects)
        assert [row.node for row in viewer.ui.sidebar.sceneform.widget.selectedItems()] == list(expected)

    assert all(not controls()[label].checkbox.isChecked() for label in ("Show edges", "Show vertices"))
    toggle("Show surfaces")
    assert not drawing.show_faces
    rims = [Point(radius / sqrt(2), radius / sqrt(2), 0) for radius in (1.85, 0.65)]
    pick(rims[0], ())
    pick(vertices[0], ())
    toggle("Show edges")
    assert drawing.show_lines and not drawing.show_points
    for point in rims:
        pick(point, (entry,))
    pick(Point(0, 0, 0), ())
    pick(Point(1.22, 0.38, 0), ())

    toggle("Show edges")
    toggle("Show vertices")
    assert drawing.show_points and not drawing.show_lines
    for point in vertices:
        pick(point, (entry,))
    for point in rims:
        pick(point, ())

    toggle("Show edges")
    toggle("Show surfaces")
    assert display._drawings[entry.guid] is drawing and drawing.show_faces
    viewer.refresh_geometry((entry,))
    refreshed = display._drawings[entry.guid]
    assert refreshed.show_points and refreshed.show_lines and refreshed.show_faces
    assert all(not other.show_points and not other.show_lines for guid, other in display._drawings.items() if guid != entry.guid)
    assert all(controls()[label].checkbox.isChecked() for label in ("Show edges", "Show vertices"))
    return {"outer rim": rims[0], "inner rim": rims[1], **{f"vertex {i}": point for i, point in enumerate(vertices, 1)}}


def _run_native(report_path: Path) -> None:
    from dataclasses import replace
    from unittest.mock import patch

    import numpy as np
    from OpenGL import GL
    from PySide6.QtCore import QPoint
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QMessageBox

    from compas.data import json_dump
    from compas.geometry import Brep
    from compas.geometry import Translation
    from compas.geometry import brep_json_context
    from compas_viewer import Viewer
    from compas_viewer.commands import load_from_file
    from compas_viewer.config import Config

    config = Config()
    config.window.title = "COMPAS Viewer | OCC BRep Verification"
    config.window.width = 1100
    config.window.height = 670
    config.renderer.rendermode = "lighted"
    viewer = Viewer(config, _standalone_viewport=True)
    viewport = viewer._drawing_widget
    display = viewer._scene_display
    window = viewer.ui.window.widget
    assert display is not None
    viewer.running = True
    viewer.ui.init()
    viewer.app.processEvents()

    def check_picks(document):
        viewport.zoom_extents()
        for guid, points in landmarks.items():
            entry = document.object(guid)
            for label, (point, is_inside) in points.items():
                world = point.transformed(entry.worldtransformation)
                projected = viewport.project_point(world)
                assert projected is not None, (label, world)
                pos = QPoint(round(projected.x), round(projected.y))
                assert viewport.rect().contains(pos), (label, projected)
                QTest.mouseClick(window.windowHandle(), Qt.MouseButton.LeftButton, pos=viewport.mapTo(window, pos))
                expected = (entry,) if is_inside else ()
                assert viewer.state.selection.objects == expected, (label, world, viewer.state.selection.objects)
                assert [row.node for row in viewer.ui.sidebar.sceneform.widget.selectedItems()] == list(expected)

    def capture(name):
        image = viewport.grabFramebuffer().convertToFormat(QImage.Format.Format_RGBA8888)
        assert not image.isNull()
        assert image.save(str(report_path.parent / f"{name}.png"))
        pixels = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(image.height(), image.width(), 4)
        return pixels[:, :, :3].copy()

    def check_shading_and_rim():
        smooth = display._drawings[solid_object.guid]
        trimmed = display._drawings[trimmed_object.guid]
        assert smooth._frontfaces_data is not None and smooth._frontfaces_normals is not None
        assert smooth._backfaces_normals is not None and trimmed._frontfaces_data is not None
        positions = np.asarray(smooth._frontfaces_data[0])
        axis = np.asarray(list(cylinder.frame.zaxis))
        axial = positions @ axis
        radius = np.linalg.norm(positions - axial[:, None] * axis, axis=1)
        rim = np.isclose(axial, cylinder.height / 2) & np.isclose(radius, cylinder.radius)
        alignment = np.abs(smooth._frontfaces_normals[rim] @ axis)
        assert np.any(alignment < 1e-5) and np.any(alignment > 1 - 1e-5)

        viewer.state.selection.clear()
        analytic = capture("smooth-breps")
        flat = replace(smooth, _frontfaces_normals=None, _backfaces_normals=None)
        viewport.set_drawings(display._source, [flat, trimmed])
        control = capture("flat-brep-control")
        analytic_left, analytic_right = np.split(analytic, [analytic.shape[1] // 2], axis=1)
        control_left, control_right = np.split(control, [control.shape[1] // 2], axis=1)
        changed_pixels = int(np.count_nonzero(np.any(analytic_left != control_left, axis=2)))
        assert changed_pixels > 500, changed_pixels
        np.testing.assert_array_equal(analytic_right, control_right)
        viewport.set_drawings(display._source, [smooth, trimmed])
        return changed_pixels

    try:
        if not viewport.isValid():
            report_path.write_text(json.dumps({"status": "unavailable", "platform": viewer.app.platformName()}))
            return
        assert QTest.qWaitForWindowExposed(window, 3000) and viewport.view == "top"

        scene, cylinder, solid_object, trimmed_object, landmarks = _fixture()
        path = report_path.parent / "BReps.scene" / "scene.json"
        data = path.parent / "data"
        data.mkdir(parents=True)
        for item in scene.item_store.values():
            json_dump(item, data / f"{item.guid}.json")
        json_dump(scene, path)
        payloads = {payload: payload.read_bytes() for payload in data.glob("*.json")}

        with brep_json_context(backend="occ"), patch.object(QMessageBox, "warning", side_effect=lambda *args: pytest.fail(str(args[-1]))):
            assert load_from_file(viewer, path)
            opened = viewer._document
            check_picks(opened)
            trimmed_open = opened.object(trimmed_object.guid)
            viewer.transform_objects((trimmed_open,), Translation.from_vector((0.28, 0.34, 0)))
            (save_action,) = viewer.ui.menubar._command_actions["viewer.save_scene"]
            save_action.trigger()
            assert "scene.json" in json.loads((path.parent / "current.json").read_text())
            assert all(payload.read_bytes() == original for payload, original in payloads.items())

            assert load_from_file(viewer, path)
            reopened = viewer._document
            assert reopened is not opened and reopened.guid == scene.guid
            trimmed_saved = reopened.object(trimmed_object.guid)
            assert trimmed_saved.worldtransformation == trimmed_open.worldtransformation
            assert isinstance(trimmed_saved.item, Brep)
            assert len(trimmed_saved.item.faces) == 1 and len(trimmed_saved.item.faces[0].innerloops) == 1
            assert trimmed_saved.item.area == pytest.approx(trimmed_object.item.area)
            assert reopened.object(solid_object.guid).item.is_solid
            check_picks(reopened)

            entries = {}
            for original in (solid_object, trimmed_object):
                entry = reopened.object(original.guid)
                assert entry.guid == original.guid and entry.item.guid == original.item.guid
                assert isinstance(entry.item, Brep) and entry.item.units == "mm"
                drawing = display._drawings[entry.guid]
                assert drawing.show_faces and not drawing.show_lines and not drawing.show_points
                viewer.state.selection.replace((entry,))
                panel = viewer.ui.sidebar.object_setting
                settings = {child.label.text().lower() for child in panel.children if getattr(child, "label", None) is not None}
                assert {"show surfaces", "show edges", "show vertices"} <= settings
                assert not settings.intersection({"show wireframe", "show lines", "show points"})
                entries[entry.name] = {
                    "object_guid": str(entry.guid),
                    "item_guid": str(entry.item.guid),
                    "points": {
                        label: {"local": list(point), "world": list(point.transformed(entry.worldtransformation)), "hit": hit}
                        for label, (point, hit) in landmarks[entry.guid].items()
                    },
                }
            smooth_pixels = check_shading_and_rim()
            scene_before = reopened.__data__
            topology = _check_topology(viewer, trimmed_saved)
            assert reopened.__data__ == scene_before
            assert load_from_file(viewer, path)
            drawing = display._drawings[trimmed_saved.guid]
            assert drawing.show_faces and not drawing.show_lines and not drawing.show_points

        viewport.makeCurrent()
        version = GL.glGetString(GL.GL_VERSION).decode()
        viewport.doneCurrent()
        report = {
            "status": "passed",
            "platform": viewer.app.platformName(),
            "gl_version": version,
            "scene_guid": str(scene.guid),
            "scene": str(path),
            "entries": entries,
            "smooth_pixels": smooth_pixels,
            "topology": {label: list(point) for label, point in topology.items()},
        }
        report_path.write_text(json.dumps(report))
    finally:
        viewport.close()
        window.close()


if __name__ == "__main__":
    _run_native(Path(sys.argv[1]))
