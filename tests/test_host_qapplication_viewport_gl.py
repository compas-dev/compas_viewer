import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.skipif(sys.platform != "darwin" or os.environ.get("QT_QPA_PLATFORM") not in {None, "cocoa"}, reason="Requires the macOS Cocoa desktop")
@pytest.mark.parametrize("mode", ["configured-idle", "stock-running", "stock-shared-running"])
def test_opt_in_viewport_reuses_a_macos_host_application(tmp_path, mode):
    report_path = tmp_path / "host-viewer.json"
    probe = subprocess.run([sys.executable, str(Path(__file__).resolve()), str(report_path), mode], cwd=tmp_path, capture_output=True, text=True, timeout=20, check=False)
    assert probe.returncode == 0, probe.stdout + probe.stderr
    assert "The event loop is already running" not in probe.stderr
    assert json.loads(report_path.read_text())["status"] == "passed"


def _run_host(report_path: Path, mode: str) -> None:
    from traceback import format_exc

    from PySide6.QtCore import QPoint
    from PySide6.QtCore import Qt
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QSurfaceFormat
    from PySide6.QtOpenGLWidgets import QOpenGLWidget
    from PySide6.QtTest import QSignalSpy
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from compas.colors import Color
    from compas.geometry import Box
    from compas.geometry import Point
    from compas_viewer import Viewer
    from compas_viewer.config import Config
    from compas_viewer.renderer._viewport import _viewport_surface_format

    if mode == "configured-idle":
        QSurfaceFormat.setDefaultFormat(_viewport_surface_format())
    if mode == "stock-shared-running":
        QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication([])
    assert app.platformName() == "cocoa"
    host_format = QSurfaceFormat.defaultFormat()
    host = QOpenGLWidget() if mode == "stock-shared-running" else None
    if host is not None:
        host.resize(150, 100)
        host.show()
        assert QTest.qWaitForWindowExposed(host, 3000) and host.isValid()

    errors: list[str] = []

    def fail() -> None:
        errors.append(format_exc())
        app.quit()

    def start() -> None:
        try:
            config = Config()
            config.window.width, config.window.height = 760, 460
            config.renderer.view = "top"
            config.renderer.show_grid = False
            config.renderer.backgroundcolor = Color.black()
            viewer = Viewer(config=config, _standalone_viewport=True)
            assert viewer.app is app
            assert QSurfaceFormat.defaultFormat() == host_format
            window = viewer.ui.window.widget
            viewport = viewer.renderer
            entry = viewer.scene.add(Box(2, 2, 1), surfacecolor=Color.green(), show_lines=False)

            def finish() -> None:
                report_path.write_text(json.dumps({"status": "passed", "mode": mode, "dpr": viewport.devicePixelRatioF()}))
                app.quit()

            def verify() -> None:
                try:
                    window.raise_()
                    window.activateWindow()
                    assert QTest.qWaitForWindowExposed(window, 3500) and viewport.isValid()
                    assert viewer.running and QSurfaceFormat.defaultFormat() == host_format
                    projected = viewport.project_point(Point(0, 0, 0.5))
                    assert projected is not None
                    point = QPoint(round(projected.x), round(projected.y))
                    sample = viewport.mapTo(window, point)
                    swapped = QSignalSpy(viewport.frameSwapped)

                    def assert_presented_color(color):
                        actual = None
                        for _ in range(24):
                            viewport.update()
                            QTest.qWait(30)
                            image = window.screen().grabWindow(window.winId())
                            if image.isNull() or not swapped.count():
                                continue
                            scale = image.devicePixelRatio()
                            actual = image.toImage().pixelColor(round(sample.x() * scale), round(sample.y() * scale)).getRgb()[:3]
                            if actual == color:
                                return
                        pytest.fail(f"The composed window showed {actual} instead of {color}.")

                    assert_presented_color(Color.green().rgb255)
                    QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=point)
                    assert viewer.state.selection.objects == (entry,)
                    assert_presented_color(Color.yellow().rgb255)
                    if host is not None:
                        assert host.isVisible() and host.isValid()
                    settings = viewer.ui.settings
                    settings.show("Camera")
                    assert settings.widget.isVisible()
                    viewer.timer.start(10000)
                    window.close()
                    assert not viewer.running and not viewer.timer.isActive()
                    assert viewport._vao == 0 and QSurfaceFormat.defaultFormat() == host_format
                    if mode == "configured-idle":
                        finish()
                    else:
                        # Closing the embedded Viewer must leave the host's loop running.
                        QTimer.singleShot(50, lambda: reopen(settings))
                except BaseException:
                    fail()

            def reopen(previous_settings) -> None:
                try:
                    viewer.show()
                    assert viewer.running and QTest.qWaitForWindowExposed(window, 2500)
                    assert viewport.isValid()
                    viewport.grabFramebuffer()
                    assert viewport._vao != 0
                    settings = viewer.ui.settings
                    assert settings is not previous_settings
                    settings.show("Camera")
                    assert settings.widget.isVisible()
                    window.close()
                    assert not viewer.running and viewport._vao == 0
                    finish()
                except BaseException:
                    fail()

            QTimer.singleShot(0, verify)
            viewer.show()
            if mode != "configured-idle":
                assert viewer.running and window.isVisible()
        except BaseException:
            fail()

    QTimer.singleShot(8000, app.quit)
    if mode == "configured-idle":
        start()
    else:
        QTimer.singleShot(0, start)
        app.exec()
    if host is not None:
        host.close()
    assert not errors, "\n".join(errors)
    assert report_path.exists()


if __name__ == "__main__":
    _run_host(Path(sys.argv[1]), sys.argv[2])
