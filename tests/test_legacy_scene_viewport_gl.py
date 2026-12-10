import json
import subprocess
import sys
from pathlib import Path

import pytest


def _run_native(report_path: Path) -> None:
    from tempfile import mkdtemp

    import numpy as np
    from PySide6.QtGui import QImage

    from compas.colors import Color
    from compas.data import json_dump
    from compas.data import json_load
    from compas.datastructures import Mesh
    from compas.geometry import Sphere
    from compas.geometry import Translation
    from compas.scene import ArrowAnnotation
    from compas.scene import ComponentAnchor
    from compas.scene import DimensionStyle
    from compas.scene import DistanceDimension
    from compas.scene import MeshObject
    from compas.scene import PointAnchor
    from compas.scene import Scene
    from compas.scene import TextAnnotation
    from compas_viewer import Viewer
    from compas_viewer.commands import load_from_file
    from compas_viewer.config import Config
    from compas_viewer.renderer._viewport import Viewport
    from compas_viewer.scene import ViewerScene

    config = Config()
    config.window.width = 960
    config.window.height = 510
    viewer = Viewer(config, _standalone_viewport=True)
    viewport = viewer._drawing_widget
    display = viewer._scene_display
    assert isinstance(viewport, Viewport) and display is not None
    window = viewer.ui.window.widget
    viewer.running = True
    viewer.ui.init()
    viewer.app.processEvents()
    context = viewport.context()
    if context is None or not viewport.isValid() or not context.isValid():
        report_path.write_text(json.dumps({"status": "unavailable", "platform": viewer.app.platformName()}))
        window.close()
        return

    report_path.write_text(json.dumps({"status": "available", "platform": viewer.app.platformName()}))
    artifacts = Path(mkdtemp(prefix="compas-adr056-legacy-"))

    def capture(name):
        image = viewport.grabFramebuffer().convertToFormat(QImage.Format.Format_RGBA8888)
        assert not image.isNull()
        assert image.save(str(artifacts / f"{name}.png"))
        pixels = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(image.height(), image.width(), 4)
        return pixels[:, :, :3].copy()

    try:
        legacy = ViewerScene(name="Saved from Viewer")
        group = legacy.add_group("Shifted geometry", transformation=Translation.from_vector([1.4, 0, 0]))
        mesh = Mesh.from_vertices_and_faces([(-0.7, -0.6, 0), (0.7, -0.6, 0), (0.7, 0.6, 0), (-0.7, 0.6, 0)], [(0, 1, 2), (0, 2, 3)])
        meshobject = legacy.add(mesh, name="Two-color mesh", color=Color.yellow(), facecolor=Color.blue(), parent=group)
        assert isinstance(meshobject, MeshObject)
        meshobject.facecolor[1] = Color.green()
        sphere = Sphere(0.67)
        sphereobject = legacy.add(sphere, name="Analytic sphere", transformation=Translation.from_vector([-1.45, 0, 0]), surfacecolor=Color.red(), u=12, v=8, show_lines=False)
        title = TextAnnotation("Saved from Viewer", [-0.8, 1.55, 0], height=21)
        arrow = ArrowAnnotation([-2.05, -1.45, 0], [-0.7, -1.45, 0])
        dimension = DistanceDimension(PointAnchor([0.0, -0.6, 0]), ComponentAnchor(meshobject.guid, "vertex", 1), unit="m")
        entries = (
            legacy.add_annotation(title, label_background=Color.from_hex("#334455")),
            legacy.add_annotation(arrow),
            legacy.add_annotation(dimension, style=DimensionStyle(color=Color.magenta(), label_offset=18)),
        )
        authored_items = (mesh, sphere, title, arrow, dimension)
        scene_path = artifacts / "legacy-viewer-scene.json"
        data_path = artifacts / "referenced-items.json"
        # This is the same JSON serialization used by the existing Save Scene command.
        json_dump(legacy, scene_path)
        json_dump(authored_items, data_path)
        saved = json.loads(scene_path.read_text())
        assert saved["dtype"] == "compas_viewer.scene/ViewerScene"
        restored_items = json_load(data_path)

        previous = Scene(name="Previously open")
        previous_sphere = Sphere(0.53)
        old_object = previous.add(previous_sphere, surfacecolor=Color.cyan(), show_lines=False)
        original = previous.to_jsonstring(minimal=True)
        viewer._attach_core_scene(previous)
        previous_frame = capture("before-open")
        assert previous_frame.any()
        assert not load_from_file(viewer, scene_path, items=restored_items[:-1])
        assert viewer._document is previous
        np.testing.assert_array_equal(capture("missing-annotation-keeps-view"), previous_frame)

        assert load_from_file(viewer, scene_path, items=restored_items)
        loaded = viewer._document
        assert isinstance(loaded, Scene) and loaded.guid == legacy.guid and viewer._scene is None
        assert json.loads(loaded.to_jsonstring(minimal=True))["data"] == json.loads(legacy.to_jsonstring(minimal=True))["data"]
        for restored, item in zip(restored_items, authored_items, strict=True):
            assert restored.guid == item.guid and loaded.item_store[restored.guid] is restored
            assert restored.to_jsonstring(minimal=True) == item.to_jsonstring(minimal=True)
        assert loaded.object(meshobject.guid).parent is loaded.object(group.guid)
        assert loaded.object(sphereobject.guid).item is restored_items[1]
        assert previous.to_jsonstring(minimal=True) == original and previous.object(old_object.guid).item is previous_sphere

        image = capture("legacy-scene-opened")
        helpers = viewport._world_annotations[display._source]
        assert [helper.annotation_entry.guid for helper in helpers] == [entry.guid for entry in entries]
        assert all(helper._inited for helper in helpers)
        assert helpers[-1].display_label == "2.10 m"

        for color in (Color.blue(), Color.green(), Color.red(), Color.magenta()):
            assert np.count_nonzero(np.all(image == color.rgb255, axis=2)) > 40, color
        # Text and arrow are white and occupy disjoint regions on this fixture.
        white = np.all(image >= 240, axis=2)
        assert np.count_nonzero(white[: image.shape[0] // 2]) > 40
        assert np.count_nonzero(white[image.shape[0] // 2 :]) > 40

        report_path.write_text(json.dumps({"status": "passed", "platform": viewer.app.platformName(), "schema": saved["data"]["version"], "artifacts": str(artifacts)}))
    finally:
        viewport.close()
        window.close()


def test_opens_legacy_viewer_scene_with_geometry_colors_and_annotations(tmp_path):
    report_path = tmp_path / "legacy-scene-viewport.json"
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
