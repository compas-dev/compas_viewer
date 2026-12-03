import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


def _run_viewer_probe(tmp_path, mode, *, platform=None):
    report_path = tmp_path / "plain-viewer.json"
    environment = os.environ.copy()
    if platform is not None:
        environment["QT_QPA_PLATFORM"] = platform
    result = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), str(report_path), mode],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    output = result.stdout + result.stderr
    report = json.loads(report_path.read_text()) if report_path.exists() else {}
    if mode == "next-default" and (report.get("status") == "unavailable" or (not report and "no qt platform plugin could be initialized" in output.lower())):
        pytest.skip(f"A native Qt/OpenGL context is unavailable: {report or output.strip()}")
    assert result.returncode == 0, output
    assert report.get("status") == "passed", report
    print(report)


def test_plain_viewer_still_uses_the_current_default(tmp_path):
    _run_viewer_probe(tmp_path, "current-default", platform="offscreen")


def test_plain_viewer_with_the_next_default_supports_live_scene_scripts(tmp_path):
    _run_viewer_probe(tmp_path, "next-default")


def test_next_default_preserves_startup_camera_config(tmp_path):
    _run_viewer_probe(tmp_path, "configured-camera", platform="offscreen")


def _check_current_default(report_path):
    from compas_viewer import Viewer
    from compas_viewer.renderer import Renderer

    viewer = Viewer()
    assert isinstance(viewer.renderer, Renderer)
    assert viewer.renderer.camera is viewer.camera
    viewer.ui.window.widget.close()
    report_path.write_text(json.dumps({"status": "passed"}))


def _check_configured_camera(report_path):
    from compas_viewer import Viewer
    from compas_viewer import viewer as viewer_module
    from compas_viewer.config import Config

    viewer_module._DEFAULT_STANDALONE_VIEWPORT = True
    config = Config()
    config.renderer.view = "ortho"
    config.camera.position = [2, 10, 5]
    config.camera.target = [2, 2, 0]
    config.camera.fov = 28
    config.camera.near = 0.2
    config.camera.far = 100
    config.camera.scale = 2
    config.camera.zoomdelta = 0.1
    config.camera.rotationdelta = 0.02
    config.camera.pandelta = 0.03
    viewer = Viewer(config=config)
    assert viewer.renderer.view == config.renderer.view == "ortho"
    assert tuple(viewer.camera.position) == pytest.approx(config.camera.position)
    assert tuple(viewer.camera.target) == pytest.approx(config.camera.target)
    for field in ("fov", "near", "far", "scale", "zoomdelta", "rotationdelta", "pandelta"):
        assert getattr(viewer.camera, field) == getattr(config.camera, field)
    viewer.ui.window.widget.close()
    report_path.write_text(json.dumps({"status": "passed"}))


def _check_next_default(report_path):
    from traceback import format_exception
    from unittest.mock import patch

    from OpenGL import GL
    from PySide6.QtCore import QPoint
    from PySide6.QtCore import Qt
    from PySide6.QtCore import QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QFileDialog
    from PySide6.QtWidgets import QMessageBox

    from compas.colors import Color
    from compas.geometry import Box
    from compas.geometry import Point
    from compas.geometry import Translation
    from compas.scene import Scene
    from compas.scene import TextAnnotation
    from compas_viewer import Viewer
    from compas_viewer import viewer as viewer_module
    from compas_viewer._scene_document import SceneDocument
    from compas_viewer.renderer._viewport import Viewport
    from compas_viewer.scene import Collection

    viewer_module._DEFAULT_STANDALONE_VIEWPORT = True
    viewer = Viewer()
    viewport = viewer.ui.viewport.drawing_widget
    assert isinstance(viewport, Viewport)
    assert viewer.renderer is viewport
    assert viewer.renderer.camera is viewer.camera
    assert viewer.renderer.view == "perspective"
    viewer.renderer.view = "front"
    assert viewer.state.get("renderer.view") == "front"
    viewer.renderer.view = "top"
    viewer.renderer.rendermode = "lighted"
    assert viewer.state.get("renderer.rendermode") == "lighted"
    viewer.renderer.backgroundcolor = Color.white()
    viewer.state.set("renderer.show_grid", False)
    viewer.renderer.update()

    scene = viewer.scene
    seed_point = Point(-2, 0, 0, name="Seed")
    seed = scene.add(seed_point, pointsize=16, pointcolor=Color.red())
    window = viewer.ui.window.widget
    tree = viewer.ui.sidebar.sceneform.widget
    display = viewer._scene_display
    assert display is not None
    errors = []

    def pixel(point):
        projected = viewport.project_point(point)
        assert projected is not None
        return QPoint(round(projected.x), round(projected.y))

    def assert_pick(point, expected):
        position = pixel(point)
        assert display.pick(position.x(), position.y()) is expected

    def row(name):
        items = tree.findItems(name, Qt.MatchFlag.MatchExactly | Qt.MatchFlag.MatchRecursive, 0)
        (item,) = items
        return item

    def verify():
        try:
            exposed = QTest.qWaitForWindowExposed(window, 3000)
            context = viewport.context()
            if context is None or not context.isValid():
                report_path.write_text(json.dumps({"status": "unavailable", "platform": viewer.app.platformName()}))
                return
            assert exposed and viewport.isValid()
            assert viewer.running
            viewport.camera.target.set(0, 0, 0)
            viewport.camera.distance = 6
            assert_pick(seed_point, seed)
            projected = viewport.project_point(seed_point)
            assert projected is not None
            ratio = viewport.devicePixelRatioF()
            x, y = round(projected.x * ratio), round(projected.y * ratio)
            image = viewport.grabFramebuffer()
            assert image.pixelColor(x, y).getRgb()[:3] == Color.red().rgb255
            assert image.pixelColor(x + 4, y).getRgb()[:3] == Color.red().rgb255
            assert image.pixelColor(x + 7, y + 7).getRgb()[:3] == Color.white().rgb255
            QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=pixel(seed_point))
            assert viewer.state.selection.objects == (seed,)
            assert tree.selectedItems() == [row("Seed")]

            additions = []
            with patch.object(display, "attach", wraps=display.attach) as attach:

                @viewer.on(interval=10, frames=1)
                def add_batch(frame):
                    assert frame == 0
                    parts = scene.add(
                        Collection([Point(1, 1, 0, name="First"), Point(1, -1, 0, name="Second")]),
                        name="Parts",
                        pointsize=16,
                        transformation=Translation.from_vector((1, 0, 0)),
                    )
                    destination = scene.add_group("Destination")
                    moving = scene.add(Point(-1, -1, 0, name="Moving"), parent=destination, pointsize=16)
                    viewer.transform_objects((moving,), Translation.from_vector((0, -1, 0)))
                    additions.extend((parts, destination, moving))

                QTest.qWait(100)
                attach.assert_called_once_with(scene)
            parts, destination, moving = additions
            first, second = parts.children
            assert viewer.state.selection.objects == (seed,)
            assert row("First").parent() is row("Parts")
            assert row("Moving").parent() is row("Destination")
            assert_pick(Point(2, 1, 0), first)
            assert_pick(Point(2, -1, 0), second)
            assert_pick(Point(-1, -2, 0), moving)
            assert viewer.undo()
            assert_pick(Point(-1, -1, 0), moving)

            with patch.object(display, "attach", wraps=display.attach) as attach:
                annotation = scene.add_annotation(TextAnnotation("Live label", (0, 0, 0)))
                assert annotation.guid in viewer.ui.sidebar.annotation_panel._items
                assert len(viewport._world_annotations[display._source]) == 1
                viewer.state.annotation_selection.replace((annotation,))
                scene.remove_annotation(annotation.guid)
                assert not viewer.state.annotation_selection.objects
                assert annotation.guid not in viewer.ui.sidebar.annotation_panel._items
                assert not viewport._world_annotations.get(display._source)
                attach.assert_not_called()

            viewer.state.selection.replace((first, seed))
            scene.remove(first)
            assert viewer.state.selection.objects == (seed,)
            QTest.qWait(40)
            assert row("Parts").childCount() == 1
            assert_pick(Point(2, 1, 0), None)
            assert_pick(Point(2, -1, 0), second)

            original_order = tuple(scene.objects)
            destination_node = scene.node(destination.guid)
            scene.tree.remove(destination_node)
            scene.tree.add(destination_node, parent=scene.node(parts.guid))
            assert tuple(scene.objects) == original_order
            viewer.refresh_hierarchy()
            assert destination.parent is parts
            assert row("Destination").parent() is row("Parts")
            assert_pick(Point(-1, -1, 0), None)
            assert_pick(Point(0, -1, 0), moving)

            directory = report_path.parent / "Plain.scene"
            with patch.object(QMessageBox, "warning", side_effect=AssertionError), patch.object(QFileDialog, "getSaveFileName", return_value=(str(directory), "")):
                viewer.commands["viewer.save_scene"]()
            scene.remove(parts)
            QTest.qWait(40)
            assert row("Seed").parent() is None and tree.topLevelItemCount() == 1
            assert_pick(Point(2, -1, 0), None)
            assert_pick(Point(0, -1, 0), None)

            entry_file = directory / "scene.json"
            plain_scene = SceneDocument.open(entry_file).draft
            assert type(plain_scene) is Scene
            assert plain_scene.object(moving.guid).item_guid == moving.item_guid
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(entry_file), "")):
                viewer.commands["viewer.load_scene"]()
            reopened = viewer.scene
            assert reopened is not scene and reopened.guid == scene.guid
            assert reopened.object(moving.guid).item_guid == moving.item_guid
            assert row("Destination").parent() is row("Parts")
            assert_pick(Point(0, -1, 0), reopened.object(moving.guid))

            authored = reopened.add(
                Box(0.5, 0.5, 0.5),
                name="Loaded box",
                facecolor=Color.red(),
                show_faces=True,
                show_lines=False,
                transformation=Translation.from_vector((0, 1, 0)),
            )
            assert authored.surfacecolor == Color.red() and authored.show_surfaces
            QTest.qWait(40)
            assert row("Loaded box").parent() is None
            assert_pick(Point(0, 1, 0.25), authored)
            reopened.remove(authored)
            QTest.qWait(40)
            assert tree.topLevelItemCount() == 2
            assert_pick(Point(0, 1, 0.25), None)

            assert not viewport.grabFramebuffer().isNull()
            viewport.makeCurrent()
            gl_version = GL.glGetString(GL.GL_VERSION).decode()
            viewport.doneCurrent()
            report_path.write_text(json.dumps({"status": "passed", "platform": viewer.app.platformName(), "gl_version": gl_version}))
        except BaseException:
            errors.append(format_exception(*sys.exc_info()))
        finally:
            viewer.app.quit()

    original_excepthook = sys.excepthook
    sys.excepthook = lambda *error: errors.append(format_exception(*error))
    try:
        QTimer.singleShot(0, verify)
        viewer.show()
    finally:
        sys.excepthook = original_excepthook
    assert not errors, "".join(line for error in errors for line in error)


if __name__ == "__main__":
    report_path = Path(sys.argv[1])
    checks = {
        "current-default": _check_current_default,
        "next-default": _check_next_default,
        "configured-camera": _check_configured_camera,
    }
    checks[sys.argv[2]](report_path)
