import json
import subprocess
import sys
from pathlib import Path

import pytest


def _run_native(report: Path) -> None:
    import numpy as np
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    from PySide6.QtGui import QSurfaceFormat
    from PySide6.QtWidgets import QApplication

    from compas.colors import Color
    from compas.geometry import Point
    from compas.scene import Scene
    from compas_viewer.config import Config
    from compas_viewer.renderer._viewport import SceneDisplay
    from compas_viewer.renderer._viewport import Viewport
    from compas_viewer.renderer._viewport import _viewport_surface_format
    from compas_viewer.state import ViewerState

    config = Config()
    config.renderer.gridsize = (2.0, 2, 2.0, 2)
    config.renderer.gridcolor = Color.cyan()
    state = ViewerState(config)
    QSurfaceFormat.setDefaultFormat(_viewport_surface_format())
    app = QApplication([])
    viewport = Viewport(state=state)
    viewport.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    viewport.resize(480, 360)
    viewport.show()
    app.processEvents()
    try:
        if not viewport.isValid():
            report.write_text(json.dumps({"status": "unavailable", "platform": app.platformName()}))
            return

        display = SceneDisplay(viewport)
        scene = Scene()
        point = scene.add(Point(0.6, 0.6, 0), show_points=True, pointsize=9)
        display.attach(scene)
        scene_before = scene.to_jsonstring()

        def grid_pixels(world_point):
            projected = viewport.project_point(world_point)
            assert projected is not None
            image = viewport.grabFramebuffer().convertToFormat(QImage.Format.Format_RGBA8888)
            assert not image.isNull()
            scale = viewport.devicePixelRatioF()
            x, y = round(projected.x * scale), round(projected.y * scale)
            pixels = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.width(), 4)
            return pixels[y - 2 : y + 3, x - 2 : x + 3, :3].copy()

        grid_point = Point(-1, 0.4, 0)
        viewport.zoom_extents()
        target = tuple(viewport.camera.target)
        cyan = grid_pixels(grid_point)
        assert (cyan[..., 1:] > 0).any() and not cyan[..., 0].any()

        projected = viewport.project_point(grid_point)
        assert projected is not None
        assert display.pick(round(projected.x), round(projected.y)) is None
        assert display.query_snap_context_at((projected.x, projected.y), 8).winner is None
        projected = viewport.project_point(point.item)
        assert projected is not None
        assert display.pick(round(projected.x), round(projected.y)) is point

        state.set("renderer.show_grid", False)
        viewport.zoom_extents()
        assert tuple(viewport.camera.target) == target == (0.6, 0.6, 0.0)
        assert not grid_pixels(grid_point).any()
        state.set("renderer.show_grid", True)
        state.set("renderer.gridmode", "quadrant")
        assert not grid_pixels(grid_point).any()
        state.set("renderer.gridmode", "full")
        state.set("renderer.gridcolor", Color.magenta())
        magenta = grid_pixels(grid_point)
        assert (magenta[..., 0] > 0).any() and (magenta[..., 2] > 0).any() and not magenta[..., 1].any()
        assert scene.to_jsonstring() == scene_before
        report.write_text(json.dumps({"status": "passed", "platform": app.platformName()}))
    finally:
        viewport.close()


def test_native_core_viewport_grid_is_visible_but_outside_the_scene(tmp_path):
    report = tmp_path / "grid.json"
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), str(report)], capture_output=True, text=True, timeout=30)
    if report.exists() and json.loads(report.read_text())["status"] == "unavailable":
        pytest.skip("A native OpenGL widget is unavailable")
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(report.read_text())["status"] == "passed"


if __name__ == "__main__":
    _run_native(Path(sys.argv[1]))
