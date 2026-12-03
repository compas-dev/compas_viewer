import json
import runpy
import subprocess
import sys
from pathlib import Path
from traceback import print_exc
from unittest.mock import patch

import pytest


def test_opt_in_buffergeometry_example_draws_and_picks_indexed_objects(tmp_path):
    report_path = tmp_path / "buffergeometry.json"
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), str(report_path)], capture_output=True, text=True, timeout=30, check=False)
    output = result.stdout + result.stderr
    report = json.loads(report_path.read_text()) if report_path.exists() else {}
    if report.get("status") == "unavailable" or (not report and "no qt platform plugin could be initialized" in output.lower()):
        pytest.skip(f"A native Qt/OpenGL context is unavailable: {report or output.strip()}")
    assert result.returncode == 0, output
    assert report.get("status") == "passed", output


def _run_native(report_path):
    from PySide6.QtCore import Qt
    from PySide6.QtCore import QTimer

    from compas.colors import Color
    from compas.geometry import Point
    from compas_viewer import Viewer

    init = Viewer.__init__
    show = Viewer.show

    def opt_in(viewer, *args, **kwargs):
        kwargs["_standalone_viewport"] = True
        init(viewer, *args, **kwargs)

    def check_example(viewer):
        viewport = viewer._drawing_widget
        display = viewer._scene_display
        assert display is not None
        window = viewer.ui.window.widget
        window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)

        def verify():
            try:
                if not viewport.isValid():
                    report_path.write_text(json.dumps({"status": "unavailable", "platform": viewer.app.platformName()}))
                    return
                viewport._set_view("top")
                viewer.state.set("renderer.rendermode", "shaded")
                viewer.state.set("renderer.show_grid", False)
                viewer.state.set("renderer.backgroundcolor", Color.black())
                viewport.zoom_extents()
                image = viewport.grabFramebuffer()
                scale = viewport.devicePixelRatioF()
                for name, point, expected_rgb in [
                    ("Indexed edges", Point(1, 0, 0), (26, 102, 230)),
                    ("Indexed triangles", Point(4, 1, 0), (230, 102, 26)),
                ]:
                    position = viewport.project_point(point)
                    assert position is not None
                    assert display.pick(round(position.x), round(position.y)) is viewer.scene.find_by_name(name)
                    x = round(position.x * scale)
                    y = round(position.y * scale)
                    pixels = [image.pixelColor(x + dx, y + dy).getRgb()[:3] for dx in range(-1, 2) for dy in range(-1, 2)]
                    if name == "Indexed edges":
                        # The example's thin line is antialiased over black.
                        strongest = max(pixels, key=lambda pixel: pixel[2])
                        coverage = strongest[2] / expected_rgb[2]
                        assert coverage > 0.5, pixels
                        assert strongest == pytest.approx(tuple(channel * coverage for channel in expected_rgb), abs=2)
                    else:
                        assert any(pixel == pytest.approx(expected_rgb, abs=1) for pixel in pixels), (name, pixels)
                inside_edges = viewport.project_point(Point(1, 1, 0))
                assert inside_edges is not None
                assert display.pick(round(inside_edges.x), round(inside_edges.y)) is None
                report_path.write_text(json.dumps({"status": "passed", "platform": viewer.app.platformName()}))
            except Exception:
                print_exc()
            finally:
                viewer.app.quit()

        QTimer.singleShot(250, verify)
        show(viewer)

    example = Path(__file__).resolve().parents[1] / "docs" / "examples" / "object" / "buffer_geometry.py"
    with patch.object(Viewer, "__init__", opt_in), patch.object(Viewer, "show", check_example):
        runpy.run_path(str(example))


if __name__ == "__main__":
    _run_native(Path(sys.argv[1]))
