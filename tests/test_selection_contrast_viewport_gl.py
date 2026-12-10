import json
import subprocess
import sys
from pathlib import Path

import pytest


def test_native_viewport_contrasts_selected_edges_and_vertices_against_faces(tmp_path):
    report = tmp_path / "selection-contrast.json"
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), str(report)], capture_output=True, text=True, timeout=30)
    output = result.stdout + result.stderr
    if (report.exists() and json.loads(report.read_text())["status"] == "unavailable") or "no qt platform plugin could be initialized" in output.lower():
        pytest.skip("A native Qt/OpenGL widget is unavailable")
    assert result.returncode == 0, output
    assert json.loads(report.read_text())["status"] == "passed"


def _run_native(report: Path) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QSurfaceFormat
    from PySide6.QtWidgets import QApplication

    from compas.colors import Color
    from compas.datastructures import Mesh
    from compas.geometry import Point
    from compas.scene import Scene
    from compas_viewer.config import Config
    from compas_viewer.renderer._viewport import SceneDisplay
    from compas_viewer.renderer._viewport import Viewport
    from compas_viewer.renderer._viewport import _viewport_surface_format
    from compas_viewer.state import ViewerState

    config = Config()
    config.renderer.rendermode = "shaded"
    config.renderer.show_grid = False
    config.renderer.selectioncolor = Color.from_hex("#FF6A00")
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
        mesh = Mesh.from_vertices_and_faces([(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)], [(0, 1, 2, 3)])
        authored = Color.blue(), Color.green(), Color.red()
        entry = scene.add(mesh, show_edges=True, show_vertices=True, facecolor=authored[0], edgecolor=authored[1], vertexcolor=authored[2], edgewidth=4, vertexsize=10)
        display.attach(scene)

        def check_colors(face, edge, vertex):
            image = viewport.grabFramebuffer()
            scale = viewport.devicePixelRatioF()
            for point, color in zip((Point(0, 0, 0), Point(0, -1, 0), Point(-1, -1, 0)), (face, edge, vertex), strict=True):
                projected = viewport.project_point(point)
                assert projected is not None
                x, y = round(projected.x * scale), round(projected.y * scale)
                assert image.pixelColor(x, y).getRgb()[:3] == pytest.approx(color.rgb255, abs=1)

        check_colors(*authored)
        highlight = config.renderer.selectioncolor
        contrast = highlight.contrast
        assert contrast.rgb255 != highlight.rgb255
        display.set_selected((entry.guid,))
        check_colors(highlight, contrast, contrast)

        state.set("renderer.rendermode", "wireframe")
        check_colors(Color.black(), highlight, highlight)
        state.set("renderer.rendermode", "shaded")
        entry.show_faces = False
        display.refresh_object_settings(entry, "show_faces", settings_only=True)
        check_colors(Color.black(), highlight, highlight)

        for point in (Point(0, -1, 0), Point(-1, -1, 0)):
            projected = viewport.project_point(point)
            assert projected is not None and display.pick(round(projected.x), round(projected.y)) is entry
        report.write_text(json.dumps({"status": "passed", "platform": app.platformName()}))
    finally:
        viewport.close()


if __name__ == "__main__":
    _run_native(Path(sys.argv[1]))
