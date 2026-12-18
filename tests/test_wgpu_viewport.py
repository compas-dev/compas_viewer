import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("pygfx")


def _viewport_contract(report: Path) -> None:
    """Exercise drawing, picking and snapping on a hidden wgpu widget."""
    from PySide6.QtCore import QPoint
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from compas.colors import Color
    from compas.datastructures import Mesh
    from compas.geometry import Box
    from compas.geometry import Frame
    from compas.geometry import Point
    from compas.geometry import Translation
    from compas.scene import Scene
    from compas_viewer.config import Config
    from compas_viewer.renderer._viewport import SceneDisplay
    from compas_viewer.renderer._wgpu_viewport import WgpuViewport
    from compas_viewer.state import ViewerState

    config = Config()
    config.renderer.rendermode = "shaded"
    config.renderer.show_grid = False
    config.renderer.backgroundcolor = Color.black()
    config.renderer.selectioncolor = Color.from_hex("#FF6A00")
    state = ViewerState(config)
    app = QApplication([])
    viewport = WgpuViewport(state=state)
    viewport.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    viewport.resize(480, 360)
    viewport.show()
    app.processEvents()

    def pixel(point: Point) -> tuple[int, int]:
        projected = viewport.project_point(point)
        assert projected is not None
        return int(projected.x), int(projected.y)

    def check(expected: dict[tuple[float, float, float], Color]) -> None:
        image = viewport.grabFramebuffer()
        scale = viewport.devicePixelRatioF()
        for point, color in expected.items():
            x, y = pixel(Point(*point))
            assert image.pixelColor(round(x * scale), round(y * scale)).getRgb()[:3] == pytest.approx(color.rgb255, abs=2), point

    display = SceneDisplay(viewport)
    scene = Scene()
    quad = Mesh.from_vertices_and_faces([(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)], [(0, 1, 2, 3)])
    mesh = scene.add(quad, show_edges=True, show_vertices=True, facecolor=Color.blue(), edgecolor=Color.green(), vertexcolor=Color.red(), edgewidth=6, vertexsize=14)
    box = scene.add(Box(1, 1, 1, frame=Frame([3, 0, 0], [1, 0, 0], [0, 1, 0])), surfacecolor=Color.yellow(), show_lines=False)
    ghost = scene.add(Box(1, 1, 1, frame=Frame([-3, 0, 0], [1, 0, 0], [0, 1, 0])), surfacecolor=Color.cyan(), show_lines=False, opacity=0.4)
    display.attach(scene)
    viewport.camera.distance = 5

    face, edge, vertex = (0, 0, 0), (0, -1, 0), (-1, -1, 0)
    check({face: Color.blue(), edge: Color.green(), vertex: Color.red(), (3, 0, 0.5): Color.yellow(), (0, 3, 0): Color.black()})

    # Two layers at 40% cover 64%. Blending uses display colors, as in OpenGL, not linear light.
    check({(-3, 0, 0.5): Color(0.0, 0.64, 0.64)})

    def pick(*point: float):
        return display.pick(*pixel(Point(*point)))

    assert pick(0, 0, 0) is mesh
    assert pick(3, 0, 0.5) is box
    assert pick(-3, 0, 0.5) is ghost
    assert pick(0, 3, 0) is None
    # Picking widens the 6 pixel edge to 8, so one pixel beside it still hits.
    x, y = pixel(Point(0, -1, 0))
    assert display.pick(x, y + 3) is mesh
    assert display.pick(x, y + 6) is None

    everything = QPoint(0, 0), QPoint(479, 359)
    assert display.pick_box(*everything) == (mesh, box, ghost)

    x, y = pixel(Point(1, 1, 0))
    snap = display.query_snap_context_at((x + 4, y + 2), 12).winner
    assert snap is not None and tuple(snap.point) == pytest.approx((1, 1, 0))

    highlight = config.renderer.selectioncolor
    display.set_selected((mesh.guid,))
    check({face: highlight, edge: highlight.contrast, vertex: highlight.contrast})
    state.set("renderer.rendermode", "wireframe")
    check({face: Color.black(), edge: highlight, vertex: highlight, (3, 0, 0.5): Color.black()})
    state.set("renderer.rendermode", "shaded")
    display.set_selected(())

    # The pygfx and realistic looks light faces with pygfx's own shading. Picking stays the same.
    looks = {}
    for mode in ("lighted", "pygfx", "realistic"):
        state.set("renderer.rendermode", mode)
        looks[mode] = viewport.grabFramebuffer()
        assert pick(3, 0, 0.5) is box, mode
    assert looks["lighted"] != looks["pygfx"] != looks["realistic"] != looks["lighted"]
    # The key light comes from the upper left of the camera, so the box's shadow falls to its lower right.
    viewport.backgroundcolor = Color.white()
    image, scale = viewport.grabFramebuffer(), viewport.devicePixelRatioF()
    viewport.backgroundcolor = Color.black()

    def brightness(point: tuple[float, float, float]) -> int:
        x, y = pixel(Point(*point))
        return sum(image.pixelColor(round(x * scale), round(y * scale)).getRgb()[:3])

    assert brightness((3.8, -0.6, -0.5)) < brightness((3.8, 1.5, -0.5)) - 30
    state.set("renderer.rendermode", "shaded")

    # Moving or hiding an object updates its row, not the batch.
    batch = viewport._buffers[display._source]
    box.transformation = Translation.from_vector([0, 2, 0])
    display.refresh_transforms((box,))
    check({(3, 2, 0.5): Color.yellow(), (3, 0, 0.5): Color.black()})
    assert pick(3, 2, 0.5) is box
    mesh.show = False
    display.refresh_object_settings(mesh, "show", settings_only=True)
    check({face: Color.black()})
    assert pick(0, 0, 0) is None
    assert viewport._buffers[display._source] is batch

    display.attach(None)
    check({(3, 2, 0.5): Color.black()})
    assert not viewport._groups

    viewport.close()
    assert not viewport.isValid()
    report.write_text(json.dumps({"status": "passed"}))


def _viewer_contract(report: Path) -> None:
    """Select, edit and export in the complete Viewer, then close its window."""
    from PySide6.QtCore import QPoint
    from PySide6.QtCore import QRect
    from PySide6.QtCore import Qt
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QImage
    from PySide6.QtTest import QTest

    from compas.geometry import Box
    from compas.geometry import Point
    from compas_viewer import Viewer
    from compas_viewer.commands import delete_selected
    from compas_viewer.renderer._wgpu_viewport import WgpuViewport
    from compas_viewer.renderer._wgpu_viewport import _present_method

    viewer = Viewer(_standalone_viewport=True, _viewport_backend="wgpu")
    box = viewer.scene.add(Box(2, 2, 2))
    viewport = viewer.renderer
    assert isinstance(viewport, WgpuViewport)
    frames = []
    viewport.frameSwapped.connect(lambda: frames.append(None))
    selected = []
    edited = []

    def pick():
        QTest.qWait(50)
        return viewer._scene_display.pick(viewport.width() // 2, viewport.height() // 2)

    def interact() -> None:
        try:
            projected = viewport.project_point(Point(0.2, 0.2, 1))
            assert projected is not None
            QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=QPoint(round(projected.x), round(projected.y)))
            selected.extend(viewer.state.selection.guids)
            # The selection rectangle covers the dragged area, wherever it is parented.
            start, end = QPoint(40, 30), QPoint(140, 90)
            QTest.mousePress(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, start)
            QTest.mouseMove(viewport, end)
            box_widget = viewport._selection_box
            assert box_widget.isVisible()
            corner = box_widget.mapTo(viewport.window(), QPoint(0, 0)) - viewport.mapTo(viewport.window(), QPoint(0, 0))
            assert QRect(corner, box_widget.size()) == QRect(start, end).normalized()
            QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, end)
            viewer.state.selection.replace(())
            # A taller box in front of the first is drawn, then deleted.
            tower = viewer.scene.add(Box(1, 1, 6))
            assert pick() is tower
            viewer.state.selection.replace((tower,))
            delete_selected(viewer)
            assert pick() is box
            assert not viewport.grabFramebuffer().isNull()
            if _present_method() == "bitmap":
                # What reaches the screen matches the offscreen render, colors included.
                viewport.force_draw()
                presented = viewport.grab().toImage().convertToFormat(QImage.Format.Format_RGB32)
                assert presented == viewport.grabFramebuffer()
            viewer.scene.clear()
            QTest.qWait(50)
            edited.append(True)
        finally:
            viewer.ui.window.widget.close()

    QTimer.singleShot(1000, interact)
    viewer.show()
    assert selected == [box.guid] and edited
    assert frames and not viewport.isValid()
    report.write_text(json.dumps({"status": "passed"}))


def _instances_contract(report: Path) -> None:
    """Draw, pick, hide and move instances from the arrays the user owns."""
    import numpy as np
    from PySide6.QtCore import QTimer
    from PySide6.QtTest import QTest

    from compas.geometry import Box
    from compas_viewer import Viewer
    from compas_viewer.scene import Instances

    viewer = Viewer(_standalone_viewport=True, _viewport_backend="wgpu")
    matrices = np.tile(np.eye(4, dtype=np.float32), (9, 1, 1))
    grid = np.indices((3, 3)).reshape(2, -1).T
    matrices[:, :2, 3] = (grid - 1) * 2.0
    instances = Instances(Box(1), matrices, colors=[(1.0, 0.0, 0.0)] * 9)
    obj = viewer.scene.add(instances)
    results = []

    def check() -> None:
        try:
            viewport = viewer.renderer
            display = viewer._scene_display
            QTest.qWait(50)
            center = viewport.width() // 2, viewport.height() // 2
            # The middle instance is the fifth, and its pixels have its color.
            assert display.pick_instance(*center) == (obj, 4)
            assert display.pick(*center) is obj
            image = viewport.grabFramebuffer()
            ratio = viewport.devicePixelRatioF()
            pixel = image.pixelColor(round(center[0] * ratio), round(center[1] * ratio))
            assert (pixel.red(), pixel.green(), pixel.blue()) == (255, 0, 0)
            # The viewport draws from the user's arrays: change a row, then upload it.
            instances.visible[4] = 0
            instances.update(np.array([4]))
            QTest.qWait(50)
            assert display.pick_instance(*center) is None
            instances.visible[4] = 1
            instances.transformations[0, :3, 3] = 0
            instances.colors[0] = (0.0, 0.0, 1.0, 1.0)
            instances.transformations[4, 2, 3] = -10
            instances.update(slice(0, 5))
            QTest.qWait(50)
            assert display.pick_instance(*center) == (obj, 0)
            pixel = viewport.grabFramebuffer().pixelColor(round(center[0] * ratio), round(center[1] * ratio))
            assert (pixel.red(), pixel.green(), pixel.blue()) == (0, 0, 255)
            # Removing the object removes its instances.
            viewer.scene.remove(obj)
            QTest.qWait(50)
            assert display.pick_instance(*center) is None
            results.append(True)
        finally:
            viewer.ui.window.widget.close()

    QTimer.singleShot(500, check)
    viewer.show()
    assert results == [True]
    report.write_text(json.dumps({"status": "passed"}))


@pytest.mark.parametrize(("contract", "present"), [("viewport", None), ("viewer", None), ("viewer", "screen"), ("instances", None)])
def test_wgpu_viewport(tmp_path, contract, present):
    from wgpu import gpu

    if not gpu.enumerate_adapters_sync():
        pytest.skip("No wgpu adapter is available")
    if present == "screen" and os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        pytest.skip("The offscreen Qt platform has no native windows to present to")
    report = tmp_path / "wgpu-viewport.json"
    env = os.environ.copy()
    if present is not None:
        env["COMPAS_VIEWER_WGPU_PRESENT"] = present
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), contract, str(report)], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=90, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(report.read_text()) == {"status": "passed"}


def test_unknown_viewport_backend_is_rejected():
    from compas_viewer.viewer import _viewport_class

    with pytest.raises(ValueError, match="Unknown viewport backend 'vulkan'"):
        _viewport_class("vulkan")


def test_platforms_without_windows_present_bitmaps(monkeypatch):
    from PySide6.QtGui import QGuiApplication

    from compas_viewer.renderer import _wgpu_viewport

    monkeypatch.delenv("COMPAS_VIEWER_WGPU_PRESENT", raising=False)
    monkeypatch.setattr(_wgpu_viewport.sys, "platform", "darwin")
    monkeypatch.setattr(QGuiApplication, "platformName", staticmethod(lambda: "offscreen"))
    assert _wgpu_viewport._present_method() == "bitmap"
    monkeypatch.setattr(QGuiApplication, "platformName", staticmethod(lambda: "cocoa"))
    assert _wgpu_viewport._present_method() == "screen"


if __name__ == "__main__":
    {"viewport": _viewport_contract, "viewer": _viewer_contract, "instances": _instances_contract}[sys.argv[1]](Path(sys.argv[2]))
