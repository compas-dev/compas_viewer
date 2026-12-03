import json
import subprocess
import sys
from pathlib import Path

import pytest


def test_parametric_surfaces_pick_and_round_trip_in_visible_viewport(tmp_path):
    report_path = tmp_path / "parametric-viewport.json"
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), str(report_path)], cwd=tmp_path, capture_output=True, text=True, timeout=45, check=False)
    report = json.loads(report_path.read_text()) if report_path.exists() else {}
    output = result.stdout + result.stderr
    if report.get("status") == "unavailable" or (not report and "no qt platform plugin could be initialized" in output.lower()):
        pytest.skip(f"A native Qt/OpenGL context is unavailable: {report or output.strip()}")
    assert result.returncode == 0, output
    assert report.get("status") == "passed", report
    print(report)


def _fixture(*, with_occ):
    from math import cos
    from math import pi
    from math import sin
    from math import sqrt

    from compas.colors import Color
    from compas.geometry import Capsule
    from compas.geometry import ConicalSurface
    from compas.geometry import CylindricalSurface
    from compas.geometry import Frame
    from compas.geometry import NurbsSurface
    from compas.geometry import PlanarSurface
    from compas.geometry import Point
    from compas.geometry import SphericalSurface
    from compas.geometry import ToroidalSurface
    from compas.geometry import Torus
    from compas.geometry import Transformation
    from compas.geometry import Translation
    from compas.scene import Scene

    tilt = Frame((0, 0, 0), (sqrt(0.75), 0, 0.5), (0, 1, 0))
    shallower = Frame((0, 0, 0), (cos(pi / 12), 0, sin(pi / 12)), (0, 1, 0))
    steeper = Frame((0, 0, 0), (0.5, 0, sqrt(0.75)), (0, 1, 0))
    capsule = Capsule(0.82, 1.85, frame=tilt)
    torus = Torus(1.08, 0.43, frame=tilt)
    torus_evaluator = ToroidalSurface(torus.radius_axis, torus.radius_pipe, frame=tilt)
    planar = PlanarSurface(2.2, 1.65, frame=Frame((-0.95, -0.8, 0), tilt.xaxis, tilt.yaxis))
    cylindrical = CylindricalSurface(0.92, frame=steeper)
    conical = ConicalSurface(1.07, 1.58, frame=shallower)
    spherical = SphericalSurface(1.13, frame=tilt)
    toroidal = ToroidalSurface(1.06, 0.41, frame=tilt)

    cases = [
        (
            capsule,
            (-5.4, 1.9),
            "#55B9AE",
            {"body seam": capsule.frame.point + capsule.frame.xaxis * capsule.radius, "north pole": capsule.end + capsule.frame.zaxis * capsule.radius},
            {"south pole": capsule.start + capsule.frame.zaxis * -capsule.radius},
        ),
        (torus, (-1.85, 1.9), "#D9A45E", {"U seam": torus_evaluator.point_at(0, 0.25), "V seam": torus_evaluator.point_at(0.125, 0)}, {}),
        (planar, (1.7, 1.9), "#8298D8", {"interior": planar.point_at(0.5, 0.5)}, {}),
        (cylindrical, (5.25, 1.9), "#C77FAC", {"U seam": cylindrical.point_at(0, 0.5), "interior": cylindrical.point_at(0.125, 0.5)}, {}),
        (conical, (-5.4, -1.9), "#E39D65", {"U seam": conical.point_at(0, 0.5), "apex": conical.point_at(0, 1)}, {}),
        (spherical, (-1.85, -1.9), "#709FDC", {"U seam": spherical.point_at(0, 0.5), "north pole": spherical.point_at(0, 0)}, {"south pole": spherical.point_at(0, 1)}),
        (toroidal, (1.7, -1.9), "#69B980", {"U seam": toroidal.point_at(0, 0.25), "V seam": toroidal.point_at(0.125, 0)}, {}),
    ]
    if with_occ:
        from OCC.Core.Geom import Geom_BSplineSurface

        pose = Transformation.from_frame(steeper)
        points = [[Point((1 + 0.16 * j) * cos(i * pi / 2), (1 + 0.16 * j) * sin(i * pi / 2), (j - 1) * 0.62).transformed(pose) for i in range(4)] for j in range(3)]
        nurbs = NurbsSurface.from_parameters(points, [[1.1, 1.0, 1.0, 1.0] for _ in points], [0, 1, 2, 3, 4], [2, 5], [1] * 5, [3, 3], 2, 2, is_periodic_u=True)
        assert isinstance(nurbs.native_surface, Geom_BSplineSurface)
        assert nurbs.domain_u == (0, 4) and nurbs.domain_v == (2, 5) and nurbs.is_periodic_u
        cases.append((nurbs, (5.25, -1.9), "#D08982", {"U seam start": nurbs.point_at(0, 3.5), "U seam end": nurbs.point_at(4, 3.5), "interior": nurbs.point_at(3.5, 3.5)}, {}))

    scene = Scene(name="Parametric shapes and surfaces")
    shapes = scene.add_group("Shapes")
    surfaces = scene.add_group("Untrimmed Surfaces")
    landmarks = {}
    for index, (item, (x, y), color, top, bottom) in enumerate(cases):
        entry = scene.add(
            item,
            parent=shapes if index < 2 else surfaces,
            name=type(item).__name__,
            surfacecolor=Color.from_hex(color),
            transformation=Translation.from_vector((x, y, 0)),
            show_lines=True,
        )
        landmarks[entry.guid] = {"top": top, "bottom": bottom}
    return scene, landmarks


def _run_native(report_path: Path) -> None:
    from math import pi
    from unittest.mock import patch

    import numpy as np
    from OpenGL import GL
    from PySide6.QtCore import QPoint
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QMessageBox

    from compas.data import json_dump
    from compas.geometry import NurbsSurface
    from compas.geometry import Point
    from compas_viewer import Viewer
    from compas_viewer.commands import load_from_file
    from compas_viewer.config import Config

    config = Config()
    config.window.title = "COMPAS Viewer | Parametric Surface Verification"
    config.window.width = 1250
    config.window.height = 730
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

        try:
            import OCC.Core.Geom  # noqa: F401
            import compas_occ  # noqa: F401
        except ImportError:
            with_occ = False
        else:
            with_occ = True
        scene, landmarks = _fixture(with_occ=with_occ)
        path = report_path.parent / "Parametric.scene" / "scene.json"
        data = path.parent / "data"
        data.mkdir(parents=True)
        for item in scene.item_store.values():
            json_dump(item, data / f"{item.guid}.json")
        json_dump(scene, path)
        payloads = {payload: payload.read_bytes() for payload in data.glob("*.json")}

        def click(world, expected, label):
            projected = viewport.project_point(world)
            assert projected is not None, (label, world)
            pos = QPoint(round(projected.x), round(projected.y))
            assert viewport.rect().contains(pos), (label, projected)
            QTest.mouseClick(window.windowHandle(), Qt.MouseButton.LeftButton, pos=viewport.mapTo(window, pos))
            selection = (expected,) if expected is not None else ()
            assert viewer.state.selection.objects == selection, (label, world, viewer.state.selection.objects)
            assert [row.node for row in viewer.ui.sidebar.sceneform.widget.selectedItems()] == list(selection)

        def check_picks(document):
            for rotation, side in ((0, "top"), (pi, "bottom")):
                viewport.camera.rotation.set(rotation, 0, 0)
                viewport.zoom_extents()
                for guid, sides in landmarks.items():
                    entry = document.object(guid)
                    for label, point in sides[side].items():
                        click(point.transformed(entry.worldtransformation), entry, f"{entry.name} {label}")
                    if side == "top" and entry.name in {"Torus", "ToroidalSurface"}:
                        click(Point(0, 0, 0).transformed(entry.worldtransformation), None, f"{entry.name} hole")
            viewport.camera.rotation.set(0, 0, 0)
            viewport.zoom_extents()

        def controls():
            panel = viewer.ui.sidebar.object_setting
            return {child.label.text(): child for child in panel.children if getattr(child, "label", None) is not None}

        def check_drawing(entry):
            drawing = display._drawings[entry.guid]
            assert entry.show_lines and not drawing.show_lines and drawing._lines_data is None
            assert drawing.show_faces and drawing._frontfaces_data is not None
            positions, _, triangles = drawing._frontfaces_data
            assert drawing._frontfaces_normals is not None and drawing._backfaces_normals is not None
            assert len(positions) == len(drawing._frontfaces_normals)
            assert np.isfinite(drawing._frontfaces_normals).all()
            vertices = np.asarray(positions)[np.asarray(triangles)]
            areas = np.linalg.norm(np.cross(vertices[:, 1] - vertices[:, 0], vertices[:, 2] - vertices[:, 0]), axis=1)
            assert np.min(areas) > 1e-8, entry.name
            return drawing

        assert load_from_file(viewer, path)
        opened = viewer._document
        check_picks(opened)
        requested = {"U Resolution": ("u", 24), "V Resolution": ("v", 20)}
        for guid in landmarks:
            entry = opened.object(guid)
            viewer.state.selection.replace((entry,))
            form = controls()
            assert not any("wireframe" in label.lower() for label in form), (entry.name, list(form))
            previous = check_drawing(entry)
            for label, (attribute, value) in requested.items():
                spinbox = controls()[label].spinbox
                assert spinbox.value() == getattr(entry, attribute) == 16
                spinbox.setFocus()
                spinbox.selectAll()
                QTest.keyClicks(spinbox, str(value))
                assert getattr(entry, attribute) == 16
                QTest.keyClick(spinbox, Qt.Key.Key_Return)
                viewer.app.processEvents()
                assert getattr(entry, attribute) == value and viewer.state.selection.objects == (entry,)
            drawing = check_drawing(entry)
            assert len(drawing._frontfaces_data[2]) > len(previous._frontfaces_data[2])

        (save_action,) = viewer.ui.menubar._command_actions["viewer.save_scene"]
        with patch.object(QMessageBox, "warning", side_effect=lambda *args: pytest.fail(str(args[-1]))):
            save_action.trigger()
        assert (path.parent / "current.json").is_file()
        assert all(payload.read_bytes() == original for payload, original in payloads.items())
        assert load_from_file(viewer, path)
        reopened = viewer._document
        assert reopened is not opened and reopened.guid == scene.guid
        entries = {}
        for guid, views in landmarks.items():
            original = scene.object(guid)
            entry = reopened.object(guid)
            assert entry.guid == original.guid and entry.item.guid == original.item.guid
            assert type(entry.item) is type(original.item) and entry.item.__data__ == original.item.__data__
            if isinstance(entry.item, NurbsSurface):
                assert type(entry.item.native_surface) is type(original.item.native_surface)
                assert entry.item.is_periodic_u and entry.item.domain_u == (0, 4) and entry.item.domain_v == (2, 5)
            check_drawing(entry)
            viewer.state.selection.replace((entry,))
            form = controls()
            for label, (attribute, value) in requested.items():
                assert form[label].spinbox.value() == getattr(entry, attribute) == value, (entry.name, label)
            entries[entry.name] = {
                "object_guid": str(entry.guid),
                "item_guid": str(entry.item.guid),
                "u": entry.u,
                "v": entry.v,
                "points": {view: {label: list(point) for label, point in points.items()} for view, points in views.items()},
            }
        check_picks(reopened)

        viewport.makeCurrent()
        version = GL.glGetString(GL.GL_VERSION).decode()
        viewport.doneCurrent()
        report = {"status": "passed", "platform": viewer.app.platformName(), "gl_version": version, "entries": entries}
        report_path.write_text(json.dumps(report))
    finally:
        viewport.close()
        window.close()


if __name__ == "__main__":
    _run_native(Path(sys.argv[1]))
