import json
import subprocess
import sys
from pathlib import Path

import pytest


def _run_native(report_path: Path) -> None:
    from dataclasses import replace
    from tempfile import mkdtemp

    import numpy as np
    from PySide6.QtCore import QPoint
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    from PySide6.QtTest import QTest

    from compas.colors import Color
    from compas.geometry import Scale
    from compas.geometry import Sphere
    from compas.geometry import Translation
    from compas.scene import Scene
    from compas_viewer import Viewer
    from compas_viewer.config import Config
    from compas_viewer.renderer._viewport import Viewport

    config = Config()
    config.window.width = 960
    config.window.height = 520
    config.renderer.rendermode = "lighted"
    viewer = Viewer(config, _standalone_viewport=True)
    viewport = viewer._drawing_widget
    display = viewer._scene_display
    assert isinstance(viewport, Viewport) and display is not None
    window = viewer.ui.window.widget
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    viewer.running = True
    viewer.ui.init()
    viewer.app.processEvents()
    context = viewport.context()
    if context is None or not viewport.isValid() or not context.isValid():
        report_path.write_text(json.dumps({"status": "unavailable", "platform": viewer.app.platformName()}))
        window.close()
        return

    report_path.write_text(json.dumps({"status": "available", "platform": viewer.app.platformName()}))
    images = Path(mkdtemp(prefix="compas-adr056-sphere-"))

    def capture(name):
        image = viewport.grabFramebuffer().convertToFormat(QImage.Format.Format_RGBA8888)
        assert not image.isNull()
        assert image.save(str(images / f"{name}.png"))
        pixels = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(image.height(), image.width(), 4)
        return pixels[:, :, :3].copy()

    def point_at(x):
        scale = viewport.width() / (2 * viewport.camera.distance)
        return QPoint(round(viewport.width() / 2 + x * scale), viewport.height() // 2)

    try:
        sphere = Sphere(1.15)
        nu, nv = 16, 10
        polygonal = sphere.to_polygonal_surface(nu=nu, nv=nv)
        assert {len(face) for face in polygonal.faces} == {3, 4}
        material = Color.from_hex("#63B8D7")
        separation = 1.55
        translation = Translation.from_vector([-separation, 0, 0])
        scene = Scene()
        analytic = scene.add(
            sphere,
            name="Analytic sphere",
            transformation=translation,
            surfacecolor=material,
            show_lines=False,
            u=nu,
            v=nv,
        )
        explicit = scene.add(
            polygonal,
            name="Explicit polygonal surface",
            transformation=Translation.from_vector([separation, 0, 0]),
            surfacecolor=material,
            linecolor=Color.from_hex("#F1E7CB"),
            linewidth=1.5,
            show_lines=True,
        )
        saved = scene.to_jsonstring()
        viewer._attach_core_scene(scene)
        smooth, flat = display._drawings.values()
        assert smooth._frontfaces_data is not None and flat._frontfaces_data is not None
        assert smooth._frontfaces_data[2] == flat._frontfaces_data[2]
        assert flat._frontfaces_normals is None and flat._lines_data is not None
        assert flat._lines_data[2] == polygonal.edges and flat.show_lines and not smooth.show_lines
        np.testing.assert_allclose(smooth._frontfaces_normals, np.asarray(smooth._frontfaces_data[0]) / sphere.radius, atol=1e-6)

        comparison = capture("analytic-sphere-and-polygonal-surface")
        # Shade the exact same left-hand geometry without normals as a control.
        # The right-hand side must remain identical inside this mixed batch.
        flat_sphere = replace(smooth, _frontfaces_normals=None, _backfaces_normals=None)
        viewport.set_drawings(display._source, [flat_sphere, flat])
        control = capture("flat-shading-control")
        left, right = np.split(comparison, [comparison.shape[1] // 2], axis=1)
        left_control, right_control = np.split(control, [control.shape[1] // 2], axis=1)
        assert np.count_nonzero(np.any(left != left_control, axis=2)) > 1000
        np.testing.assert_array_equal(right, right_control)
        assert np.count_nonzero(np.all(right > 160, axis=2)) > 100
        viewport.set_drawings(display._source, [smooth, flat])
        np.testing.assert_array_equal(capture("smooth-shading-restored"), comparison)

        analytic.transformation = translation * Scale.from_factors([-1, 1, 1])
        viewer.refresh_transform([analytic])
        reflected = capture("reflected-sphere")
        left_center = point_at(-separation)
        ratio = viewport.devicePixelRatioF()
        sample = round(left_center.y() * ratio), round(left_center.x() * ratio)
        np.testing.assert_allclose(reflected[sample], comparison[sample], atol=3)
        analytic.transformation = translation
        viewer.refresh_transform([analytic])
        np.testing.assert_array_equal(capture("sphere-transform-restored"), comparison)

        QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=left_center)
        assert viewer.state.selection.objects == (analytic,) and analytic.item is sphere
        capture("analytic-sphere-selected")
        QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=point_at(separation))
        assert viewer.state.selection.objects == (explicit,) and explicit.item is polygonal
        assert viewer._document is scene and scene.to_jsonstring() == saved
        assert list(scene.item_store.values()) == [sphere, polygonal]
        report_path.write_text(json.dumps({"status": "passed", "platform": viewer.app.platformName(), "images": str(images)}))
    finally:
        viewport.close()
        window.close()


def test_analytic_sphere_is_smoothly_shaded_and_selectable_beside_explicit_polygons(tmp_path):
    report_path = tmp_path / "sphere-in-viewport.json"
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), str(report_path)], cwd=tmp_path, capture_output=True, text=True, timeout=30, check=False)
    report = json.loads(report_path.read_text()) if report_path.exists() else {}
    output = result.stdout + result.stderr
    if report.get("status") == "unavailable" or (not report and "no qt platform plugin could be initialized" in output.lower()):
        pytest.skip(f"A native Qt/OpenGL context is unavailable: {report or output.strip()}")
    assert result.returncode == 0, output
    assert report.get("status") == "passed", report
    print(report)


if __name__ == "__main__":
    _run_native(Path(sys.argv[1]))
