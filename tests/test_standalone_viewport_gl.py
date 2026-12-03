import json
import subprocess
import sys
from pathlib import Path

import pytest


def _run_native(report: Path) -> None:
    from tempfile import mkdtemp

    import numpy as np
    from OpenGL import GL
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QApplication

    from compas.colors import Color
    from compas.datastructures import Mesh
    from compas.geometry import Frame
    from compas.geometry import Sphere
    from compas.geometry import Translation
    from compas.scene import Scene
    from compas_viewer.renderer._drawing import Drawing
    from compas_viewer.renderer._viewport import SceneDisplay
    from compas_viewer.renderer._viewport import Viewport

    app = QApplication([])
    viewport = Viewport()
    viewport.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    viewport.resize(480, 360)
    viewport.show()
    app.processEvents()
    context = viewport.context()
    if context is None or not viewport.isValid() or not context.isValid():
        report.write_text(json.dumps({"status": "unavailable", "platform": app.platformName()}))
        viewport.close()
        return

    report.write_text(json.dumps({"status": "available", "platform": app.platformName()}))
    images = Path(mkdtemp(prefix="compas-adr056-"))

    def capture(name):
        image = viewport.grabFramebuffer().convertToFormat(QImage.Format.Format_RGBA8888)
        assert not image.isNull()
        assert image.save(str(images / f"{name}.png"))
        return np.frombuffer(image.constBits(), dtype=np.uint8).reshape(image.height(), image.width(), 4)[:, :, :3].copy()

    def mask(image, color):
        return np.all(np.where(color, image > 200, image < 25), axis=2)

    def resources(source):
        # Query the IDs actually linked to each texture. The backing buffers
        # were the allocations that outlived clear() in the earlier prototype.
        manager = viewport._buffers[source]
        names = {name for buffers in manager.buffer_ids.values() for name in buffers.values()}
        textures = manager.transform_texture, manager.settings_texture
        for texture in textures:
            GL.glBindTexture(GL.GL_TEXTURE_BUFFER, texture)
            names.add(int(GL.glGetTexLevelParameteriv(GL.GL_TEXTURE_BUFFER, 0, GL.GL_TEXTURE_BUFFER_DATA_STORE_BINDING)))
        return names, textures

    def assert_live(allocation):
        names, textures = allocation
        assert names and all(GL.glIsBuffer(name) for name in names)
        assert all(GL.glIsTexture(name) for name in textures)

    def assert_released(allocation):
        names, textures = allocation
        assert not any(GL.glIsBuffer(name) for name in names)
        assert not any(GL.glIsTexture(name) for name in textures)

    red, green, blue, yellow, cyan = ([1, 0, 0], [0, 1, 0], [0, 0, 1], [1, 1, 0], [0, 1, 1])
    native_source = object()
    try:
        vertices = [(-0.9, 1.3, 0.0), (0.9, 1.3, 0.0), (0.0, 2.9, 0.0)]
        viewport.set_drawings(native_source, [Drawing(_frontfaces_data=(vertices, [Color.red()] * 3, [(0, 1, 2)]))])
        triangle = capture("standalone-triangle")
        assert mask(triangle, red).sum() > 100

        display = SceneDisplay(viewport)
        scene = Scene()
        group = scene.add_group("translated", transformation=Translation.from_vector([0.7, 0.0, 0.0]))
        sphere_data = Sphere(0.8, frame=Frame([-2.0, 0.0, 0.0], [1, 0, 0], [0, 1, 0]))
        sphere = scene.add(sphere_data, parent=group, surfacecolor=Color.green(), show_lines=False, u=8, v=6)
        mesh_data = Mesh.from_vertices_and_faces([(0, -1, 0), (2, -1, 0), (2, 1, 0), (0, 1, 0)], [(0, 1, 2), (0, 2, 3)])
        mesh = scene.add(mesh_data, parent=group, facecolor={0: Color.blue(), 1: Color.yellow()})
        scene_before = scene.to_jsonstring()
        display.attach(scene)
        drawing = capture("first-core-scene")
        assert display.scene is scene
        np.testing.assert_array_equal(mask(drawing, red), mask(triangle, red))
        for color in (green, blue, yellow):
            assert mask(drawing, color).sum() > 100

        # With an orthographic top view, a translated sphere has a predictable
        # screen position and camera movement does not need a buffer rebuild.
        _, sphere_columns = np.nonzero(mask(drawing, green))
        center = drawing.shape[1] / 2
        expected = center + (-2.0 + 0.7) * center / viewport.camera.distance
        assert abs(sphere_columns.mean() - expected) < 1.5
        viewport.makeCurrent()
        native_resources = resources(native_source)
        old_resources = resources(display._source)
        assert_live(native_resources)
        assert_live(old_resources)
        viewport.doneCurrent()
        viewport.camera.distance = 6.0
        camera_position = tuple(viewport.camera.position)
        resized_drawing = capture("camera-redraw")
        assert not np.array_equal(mask(resized_drawing, red), mask(triangle, red))

        replacement = Scene()
        replacement.add(Sphere(0.95), surfacecolor=Color.cyan(), show_lines=False)
        display.attach(replacement)
        switched = capture("switched-core-scene")
        assert display.scene is replacement and tuple(viewport.camera.position) == camera_position
        np.testing.assert_array_equal(mask(switched, red), mask(resized_drawing, red))
        assert mask(switched, cyan).sum() > 100
        assert not any(mask(switched, color).any() for color in (green, blue, yellow))
        assert scene.to_jsonstring() == scene_before
        assert scene.object(sphere.guid) is sphere and sphere.item is sphere_data and sphere.parent is group
        assert scene.object(mesh.guid) is mesh and mesh.item is mesh_data and mesh.parent is group
        viewport.makeCurrent()
        assert_released(old_resources)
        assert resources(native_source) == native_resources
        assert_live(native_resources)
        assert_live(second_resources := resources(display._source))
        viewport.doneCurrent()

        display.attach(None)
        detached = capture("scene-cleared")
        assert display.scene is None
        np.testing.assert_array_equal(mask(detached, red), mask(resized_drawing, red))
        assert not detached[:, :, 1:].any()
        viewport.makeCurrent()
        assert_released(second_resources)
        viewport.doneCurrent()

        display.attach(scene)
        capture("scene-reattached")
        viewport.makeCurrent()
        final_resources = resources(display._source)
        vao = viewport._vao
        programs = [shader.program for shader in viewport._shaders]
        assert GL.glIsVertexArray(vao) and all(GL.glIsProgram(name) for name in programs)
        version = GL.glGetString(GL.GL_VERSION).decode()
        viewport.doneCurrent()

        viewport.close()
        viewport.makeCurrent()
        assert viewport.context() is context and context.isValid()
        assert_released(native_resources)
        assert_released(final_resources)
        assert not GL.glIsVertexArray(vao)
        assert not any(GL.glIsProgram(name) for name in programs)
        viewport.doneCurrent()
        assert display.scene is scene and scene.to_jsonstring() == scene_before
        report.write_text(json.dumps({"status": "passed", "platform": app.platformName(), "gl_version": version, "images": str(images)}))
    finally:
        viewport.close()


def test_standalone_viewport_switches_scenes_and_releases_native_gl_resources(tmp_path):
    report_path = tmp_path / "standalone-viewport.json"
    result = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), str(report_path)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    report = json.loads(report_path.read_text()) if report_path.exists() else {}
    output = result.stdout + result.stderr
    if report.get("status") == "unavailable" or (not report and "no qt platform plugin could be initialized" in output.lower()):
        pytest.skip(f"A native Qt/OpenGL context is unavailable: {report or output.strip()}")
    assert result.returncode == 0, output
    assert report.get("status") == "passed", report
    print(report)


if __name__ == "__main__":
    _run_native(Path(sys.argv[1]))
