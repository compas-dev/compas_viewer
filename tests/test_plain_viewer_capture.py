import json
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("mode", ["image", "animation"])
def test_plain_viewer_with_the_next_default_captures_scene_geometry(tmp_path, mode):
    report_path = tmp_path / "capture.json"
    result = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), str(report_path), mode],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    output = result.stdout + result.stderr
    report = json.loads(report_path.read_text()) if report_path.exists() else {}
    if report.get("status") == "unavailable" or (not report and "no qt platform plugin could be initialized" in output.lower()):
        pytest.skip(f"A native Qt/OpenGL context is unavailable: {report or output.strip()}")
    assert result.returncode == 0, output
    assert report.get("status") == "passed", report
    print(report)


def _run_capture(report_path: Path, mode: str) -> None:
    from PIL import Image
    from PIL import ImageSequence
    from PySide6.QtCore import QTimer
    from PySide6.QtTest import QTest

    from compas.colors import Color
    from compas.geometry import Box
    from compas.geometry import Translation
    from compas_viewer import Viewer
    from compas_viewer import viewer as viewer_module
    from compas_viewer.renderer._viewport import Viewport

    viewer_module._DEFAULT_STANDALONE_VIEWPORT = True
    viewer = Viewer()
    viewport = viewer.renderer
    assert isinstance(viewport, Viewport)
    platform = viewer.app.platformName()
    if platform in {"minimal", "offscreen"}:
        report_path.write_text(json.dumps({"status": "unavailable", "platform": platform}))
        return

    viewport.view = "top"
    viewport.rendermode = "shaded"
    viewport.backgroundcolor = Color.white()
    viewer.state.set("renderer.show_grid", False)
    viewer.camera.target.set(0, 0, 0)
    viewer.camera.distance = 6
    window = viewer.ui.window.widget
    scene = viewer.scene
    width, height = 320, 240
    red, green, white = Color.red(), Color.green(), Color.white()

    def add_box(x: float, color: Color):
        return scene.add(
            Box(1, 1, 1),
            surfacecolor=color,
            show_lines=False,
            transformation=Translation.from_vector((x, 0, 0)),
        )

    def assert_fills(image, *expected):
        rgb = image.convert("RGB")
        assert rgb.size == (width, height)
        fills = {color for count, color in rgb.getcolors(maxcolors=width * height) if count > 100}
        assert white.rgb255 in fills
        assert fills & {red.rgb255, green.rgb255} == {color.rgb255 for color in expected}

    initial = add_box(-2, red)
    assert not viewer.running and not window.isVisible()
    if mode == "image":
        initial_path = viewer.save_image(report_path.parent / "before-show.png", width=width, height=height, zoom_extents=True)
        with Image.open(initial_path) as image:
            assert_fills(image, red)
        assert not viewer.running and not window.isVisible()
        errors = []

        def save_after_add():
            try:
                assert QTest.qWaitForWindowExposed(window, 3000)
                assert viewer.running
                add_box(2, green)
                path = viewer.save_image(report_path.parent / "after-live-add.png", width=width, height=height, zoom_extents=True)
                with Image.open(path) as image:
                    assert_fills(image, red, green)
            except Exception as error:
                errors.append(error)
            finally:
                viewer.app.quit()

        QTimer.singleShot(0, save_after_add)
        viewer.show()
        if errors:
            raise errors[0]
    else:
        calls = []

        def update(frame):
            calls.append(frame)
            if frame == 1:
                add_box(2, green)
            if frame == 2:
                scene.remove(initial)

        animation = viewer.record_animation(report_path.parent / "steps.gif", update, frames=3, width=width, height=height)
        assert calls == [0, 1, 2]
        assert not viewer.running and not window.isVisible()
        with Image.open(animation) as image:
            assert image.n_frames == 3
            for frame, colors in zip(ImageSequence.Iterator(image), ((red,), (red, green), (green,)), strict=True):
                assert_fills(frame, *colors)

    report_path.write_text(json.dumps({"status": "passed", "platform": platform, "mode": mode}))


if __name__ == "__main__":
    _run_capture(Path(sys.argv[1]), sys.argv[2])
