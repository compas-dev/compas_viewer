import json
import subprocess
import sys
from pathlib import Path

import pytest


def test_viewer_on_animates_the_opt_in_viewport(tmp_path):
    report_path = tmp_path / "viewer-on.json"
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), str(report_path)], cwd=tmp_path, capture_output=True, text=True, timeout=30, check=False)
    report = json.loads(report_path.read_text()) if report_path.exists() else {}
    output = result.stdout + result.stderr
    if report.get("status") == "unavailable" or (not report and "no qt platform plugin could be initialized" in output.lower()):
        pytest.skip(f"A native Qt/OpenGL context is unavailable: {report or output.strip()}")
    assert result.returncode == 0, output
    assert report.get("status") == "passed", output


def _run_native(report_path: Path) -> None:
    from traceback import format_exception
    from traceback import print_exc

    from PySide6.QtCore import QTimer
    from PySide6.QtTest import QTest

    from compas.colors import Color
    from compas.geometry import Point
    from compas_viewer import Viewer
    from compas_viewer.components.textedit import TextEdit
    from compas_viewer.config import Config

    config = Config()
    config.renderer.view = "top"
    config.renderer.show_grid = False
    config.renderer.backgroundcolor = Color.white()
    viewer = Viewer(config, _standalone_viewport=True)
    point = Point(-1, 0, 0)
    original = point.copy()
    entry = viewer.scene.add(point, show_points=True, pointcolor=Color.red(), pointsize=14)
    viewport = viewer._drawing_widget
    window = viewer.ui.window.widget
    calls = []
    errors = []

    def verify() -> None:
        if viewer.timer.isActive():
            QTimer.singleShot(20, verify)
            return
        try:
            assert not errors, "".join(errors)
            assert calls == [0, 1, 2] and point.x == 2
            assert entry.name == "abc", entry.name
            display = viewer._scene_display
            assert display is not None
            viewer.state.selection.clear()
            frame = viewport.grabFramebuffer()
            scale = viewport.devicePixelRatioF()
            for location, expected_pick, expected_color in ((original, None, Color.white()), (point, entry, Color.red())):
                projected = viewport.project_point(location)
                assert projected is not None
                assert display.pick(round(projected.x), round(projected.y)) is expected_pick
                assert frame.pixelColor(round(projected.x * scale), round(projected.y * scale)).getRgb()[:3] == expected_color.rgb255
            report_path.write_text(json.dumps({"status": "passed", "frames": calls}))
        except Exception:
            print_exc()
        finally:
            viewer.app.quit()

    def start() -> None:
        if not viewport.isValid():
            report_path.write_text(json.dumps({"status": "unavailable"}))
            viewer.app.quit()
            return
        assert QTest.qWaitForWindowExposed(window, 3000)
        window.activateWindow()
        viewport.camera.target.set(0, 0, 0)
        viewport.camera.distance = 5
        viewer.state.selection.replace((entry,))
        inspector = viewer.ui.sidebar.object_setting
        editor = next(child.text_edit for child in inspector.children if isinstance(child, TextEdit) and child.label.text() == "Name")
        editor.setFocus()
        editor.selectAll()

        @viewer.on(interval=140, frames=3)
        def update(frame: int) -> None:
            calls.append(frame)
            point.x += 1
            viewer.refresh_geometry((entry,))
            assert viewer.app.focusWidget() is editor
            QTest.keyClicks(editor, "abc"[frame])

        QTimer.singleShot(20, verify)

    sys.excepthook = lambda *error: errors.extend(format_exception(*error))
    QTimer.singleShot(0, start)
    QTimer.singleShot(5000, viewer.app.quit)
    viewer.show()


if __name__ == "__main__":
    _run_native(Path(sys.argv[1]))
