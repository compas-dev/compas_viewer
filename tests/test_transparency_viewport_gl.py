import json
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("backend", ["existing", "opt-in"])
def test_translucent_boxes_blend_back_to_front_from_both_x_directions(tmp_path, backend):
    report_path = tmp_path / "transparency.json"
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), backend, str(report_path)], cwd=tmp_path, capture_output=True, text=True, timeout=30, check=False)
    report = json.loads(report_path.read_text()) if report_path.exists() else {}
    output = result.stdout + result.stderr
    if report.get("status") == "unavailable" or (not report and "no qt platform plugin could be initialized" in output.lower()):
        pytest.skip(f"A native Qt/OpenGL context is unavailable: {report or output.strip()}")
    assert result.returncode == 0, output
    assert report.get("status") == "passed", output


def _run_native(backend: str, report_path: Path) -> None:
    from math import pi
    from traceback import print_exc

    from PySide6.QtCore import QTimer
    from PySide6.QtTest import QTest

    from compas.colors import Color
    from compas.geometry import Box
    from compas.geometry import Translation
    from compas_viewer import Viewer
    from compas_viewer.commands import _object_from_instance_colors
    from compas_viewer.config import Config

    config = Config()
    config.renderer.view = "right"
    config.renderer.rendermode = "shaded"
    config.renderer.show_grid = False
    config.renderer.backgroundcolor = Color.white()
    viewer = Viewer(config, _standalone_viewport=backend == "opt-in")
    entries = []
    colors = Color.red(), Color.green(), Color.blue()
    for x, color in zip((0, 2, 4), colors, strict=True):
        entry = viewer.scene.add(Box(1), surfacecolor=color, opacity=0.7)
        entry.transformation = Translation.from_vector((x, 0, 0))
        entries.append(entry)

    viewport = viewer._drawing_widget
    window = viewer.ui.window.widget

    def check_view(turn, order):
        viewer.state.selection.clear()
        viewport.camera.rotation.set(pi / 2, 0, turn)
        image = viewport.grabFramebuffer()
        center = image.pixelColor(image.width() // 2, image.height() // 2).getRgb()[:3]
        expected = [1.0, 1.0, 1.0]
        for index in order:
            for _ in range(2):
                expected = [0.3 * value + 0.7 * layer for value, layer in zip(expected, colors[index].rgb, strict=True)]
        assert center == pytest.approx([255 * value for value in expected], abs=2), (backend, turn, center)

        x, y = viewport.width() // 2, viewport.height() // 2
        if viewer._scene_display is not None:
            picked = viewer._scene_display.pick(x, y)
        else:
            viewport.makeCurrent()
            try:
                picked = _object_from_instance_colors(viewer, viewer.renderer.read_instance_color((x, y, x, y)))
            finally:
                viewport.doneCurrent()
        assert picked is entries[order[-1]], (backend, turn, picked)
        return center

    def verify():
        try:
            if not viewport.isValid():
                report_path.write_text(json.dumps({"status": "unavailable", "platform": viewer.app.platformName()}))
                return
            assert QTest.qWaitForWindowExposed(window, 3000)
            viewport.camera.target.set(2, 0, 0)
            looking_positive_x = check_view(-pi / 2, (2, 1, 0))
            looking_negative_x = check_view(pi / 2, (0, 1, 2))
            viewer.transform_objects((entries[0],), Translation.from_vector((6, 0, 0)))
            after_transform = check_view(-pi / 2, (0, 2, 1))
            report_path.write_text(json.dumps({"status": "passed", "positive_x": looking_positive_x, "negative_x": looking_negative_x, "after_transform": after_transform}))
        except Exception:
            print_exc()
        finally:
            viewer.app.quit()

    QTimer.singleShot(300, verify)
    viewer.show()


if __name__ == "__main__":
    _run_native(sys.argv[1], Path(sys.argv[2]))
