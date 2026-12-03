import json
import subprocess
import sys
from pathlib import Path

import pytest


def test_opt_in_shell_background_and_new_content_follow_the_configured_appearance(tmp_path):
    report_path = tmp_path / "appearance.json"
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), str(report_path)], cwd=tmp_path, capture_output=True, text=True, timeout=30, check=False)
    report = json.loads(report_path.read_text()) if report_path.exists() else {}
    output = result.stdout + result.stderr
    if report.get("status") == "unavailable" or (not report and "no qt platform plugin could be initialized" in output.lower()):
        pytest.skip(f"A native Qt/OpenGL context is unavailable: {report or output.strip()}")
    assert result.returncode == 0, output
    assert report.get("status") == "passed", output


def _run_native(report_path: Path) -> None:
    from traceback import print_exc

    from PySide6.QtCore import Qt
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QPalette
    from PySide6.QtTest import QTest

    from compas.colors import Color
    from compas.geometry import Box
    from compas.geometry import Point
    from compas.geometry import Translation
    from compas_viewer import Viewer
    from compas_viewer.config import Config

    config = Config()
    config.ui.appearance = "light"
    config.renderer.view = "top"
    config.renderer.rendermode = "shaded"
    config.renderer.show_grid = False
    viewer = Viewer(config, _standalone_viewport=True)
    light = viewer.scene.add(Box(1), show_lines=False)
    chosen = Color.from_hex("#AD482D")
    explicit = viewer.scene.add(Box(1), surfacecolor=chosen, show_lines=False, transformation=Translation.from_vector((2, 0, 0)))
    viewport = viewer._drawing_widget
    window = viewer.ui.window.widget
    tree = viewer.ui.sidebar.sceneform.widget

    def color_at(image, point):
        location = viewport.project_point(point)
        assert location is not None
        scale = viewport.devicePixelRatioF()
        return image.pixelColor(round(location.x * scale), round(location.y * scale)).name()

    def check_scheme(scheme, base, background):
        viewer.app.processEvents()
        assert viewer.app.styleHints().colorScheme() == scheme
        assert tree.palette().color(QPalette.ColorRole.Base).name() == base
        image = viewport.grabFramebuffer()
        assert image.pixelColor(10, 10).name() == background
        return image

    def verify():
        try:
            if not viewport.isValid():
                report_path.write_text(json.dumps({"status": "unavailable", "platform": viewer.app.platformName()}))
                return
            assert QTest.qWaitForWindowExposed(window, 3000)
            viewport.camera.distance = 4.0
            image = check_scheme(Qt.ColorScheme.Light, "#ffffff", "#fafafa")
            assert color_at(image, Point(0, 0, 0)) == "#d8dee4"
            assert color_at(image, Point(2, 0, 0)) == "#ad482d"

            viewer.set_appearance("dark")
            dark = viewer.scene.add(Box(1), show_lines=False, transformation=Translation.from_vector((-2, 0, 0)))
            viewer.refresh_hierarchy()
            image = check_scheme(Qt.ColorScheme.Dark, "#10191f", "#10161b")
            assert dark.surfacecolor == Color.from_hex("#3A4650")
            assert light.surfacecolor == Color.from_hex("#D8DEE4") and explicit.surfacecolor == chosen
            assert color_at(image, Point(-2, 0, 0)) == "#3a4650"
            assert color_at(image, Point(0, 0, 0)) == "#d8dee4"
            assert color_at(image, Point(2, 0, 0)) == "#ad482d"

            viewport.backgroundcolor = Color.from_hex("#455869")
            viewer.set_appearance("light")
            check_scheme(Qt.ColorScheme.Light, "#ffffff", "#455869")
            report_path.write_text(json.dumps({"status": "passed", "platform": viewer.app.platformName()}))
        except Exception:
            print_exc()
        finally:
            viewer.app.quit()

    QTimer.singleShot(300, verify)
    viewer.show()


if __name__ == "__main__":
    _run_native(Path(sys.argv[1]))
