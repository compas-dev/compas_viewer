import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("standalone", [False, True], ids=["default", "opt-in"])
def test_use_vertex_colors_toggle_updates_and_persists_in_the_native_viewport(tmp_path, standalone):
    result = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "opt-in" if standalone else "default"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    output = result.stdout + result.stderr
    if "native OpenGL unavailable" in output or "no qt platform plugin could be initialized" in output.lower():
        pytest.skip(output.strip())
    assert result.returncode == 0, output


def _run_native(standalone):
    from unittest.mock import patch

    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QFileDialog
    from PySide6.QtWidgets import QMessageBox

    from compas.colors import Color
    from compas.datastructures import Mesh
    from compas.geometry import Point
    from compas_viewer import Viewer
    from compas_viewer.commands import load_from_file
    from compas_viewer.components.booleantoggle import BooleanToggle
    from compas_viewer.config import Config

    config = Config()
    config.renderer.show_grid = False
    config.renderer.view = "top"
    config.renderer.rendermode = "shaded"
    config.renderer.backgroundcolor = Color.white()
    viewer = Viewer(config, _standalone_viewport=standalone)

    def square(z):
        return Mesh.from_vertices_and_faces([(-1, -1, z), (1, -1, z), (1, 1, z), (-1, 1, z)], [(0, 1, 2, 3)])

    foreground = square(0)
    background = square(-0.4)
    vertex_color = Color(0, 1, 0, 0.5)
    entry = viewer.scene.add(foreground, facecolor=Color.red(), vertexcolor={vertex: vertex_color for vertex in foreground.vertices()})
    viewer.scene.add(background, facecolor=Color.blue())
    viewport = viewer._drawing_widget
    window = viewer.ui.window.widget
    panel = viewer.ui.sidebar.object_setting
    viewer.refresh_hierarchy()
    viewer.running = True
    viewer.ui.init()
    viewer.app.processEvents()

    def settings_for(target):
        viewer.state.selection.replace((target,))
        return next(child.checkbox for child in panel.children if isinstance(child, BooleanToggle) and child.label.text() == "Use vertex colors")

    def sample():
        viewer.state.selection.clear()
        projected = viewport.project_point(Point(0.1, 0.15, 0))
        assert projected is not None
        image = viewport.grabFramebuffer()
        scale = viewport.devicePixelRatioF()
        return image.pixelColor(round(projected.x * scale), round(projected.y * scale)).getRgb()[:3]

    def check_vertex_colors(target):
        pixel = sample()
        assert pixel == pytest.approx((0, 128, 127), abs=2)
        assert all(target.vertexcolor[vertex] == vertex_color for vertex in foreground.vertices())

    try:
        if not viewport.isValid():
            print("native OpenGL unavailable", flush=True)
            return
        assert QTest.qWaitForWindowExposed(window, 3000)
        viewport.camera.distance = 3.0
        assert sample() == Color.red().rgb255
        toggle = settings_for(entry)
        assert not toggle.isChecked()
        toggle.click()
        assert entry.use_vertexcolors
        check_vertex_colors(entry)
        settings_for(entry).click()
        assert not entry.use_vertexcolors and sample() == Color.red().rgb255
        settings_for(entry).click()
        assert entry.use_vertexcolors

        destination = Path.cwd() / ("Mesh.scene" if standalone else "mesh.json")
        with (
            patch.object(QFileDialog, "getSaveFileName", return_value=(str(destination), "")),
            patch.object(QMessageBox, "warning", side_effect=lambda *args: pytest.fail(str(args[-1]))),
        ):
            viewer.ui.menubar._command_actions["viewer.save_scene"][0].trigger()

        path = destination / "scene.json" if standalone else destination
        items = () if standalone else (foreground, background)
        assert load_from_file(viewer, path, items=items)
        reopened = viewer.scene.object(entry.guid)
        assert reopened is not entry and reopened.item.guid == foreground.guid
        assert reopened.use_vertexcolors and settings_for(reopened).isChecked()
        check_vertex_colors(reopened)
    finally:
        viewport.close()
        window.close()


if __name__ == "__main__":
    _run_native(sys.argv[1] == "opt-in")
