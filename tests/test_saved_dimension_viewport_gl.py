import json
import subprocess
import sys
from pathlib import Path

import pytest


def _run_native(report_path: Path, source: str) -> None:
    from tempfile import mkdtemp
    from unittest.mock import patch

    import numpy as np
    from OpenGL import GL
    from PySide6.QtCore import QPoint
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    from PySide6.QtGui import QKeySequence
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QDialog
    from PySide6.QtWidgets import QDialogButtonBox
    from PySide6.QtWidgets import QFileDialog
    from PySide6.QtWidgets import QListWidget
    from PySide6.QtWidgets import QMessageBox
    from PySide6.QtWidgets import QPushButton

    from compas.colors import Color
    from compas.data import json_dump
    from compas.data import json_load
    from compas.datastructures import Mesh
    from compas.geometry import Translation
    from compas.geometry import Vector
    from compas.scene import ComponentAnchor
    from compas.scene import DimensionStyle
    from compas.scene import DistanceDimension
    from compas.scene import DistanceDimensionLayout
    from compas.scene import MeshObject
    from compas.scene import PointAnchor
    from compas.scene import Scene
    from compas_viewer import Viewer
    from compas_viewer.commands import load_from_file
    from compas_viewer.config import Config
    from compas_viewer.renderer._viewport import Viewport

    config = Config()
    config.window.width = 930
    config.window.height = 490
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
    artifacts = Path(mkdtemp(prefix="compas-adr056-dimension-"))
    opened_document = source != "standalone"

    def open_document(scene_file: Path) -> Scene:
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(scene_file), "JSON files (*.json)")) as choose:
            viewer.commands["viewer.load_scene"]()
        choose.assert_called_once()
        return viewer._document

    def save_document() -> None:
        with patch.object(QMessageBox, "warning", side_effect=lambda *args: pytest.fail(str(args[-1]))):
            (save_action,) = viewer.ui.menubar._command_actions["viewer.save_scene"]
            save_action.trigger()

    def document_files(document: Path) -> dict[Path, tuple[bytes, int]]:
        return {path.relative_to(document): (path.read_bytes(), path.stat().st_mtime_ns) for path in document.rglob("*") if path.is_file()}

    def capture(name):
        image = viewport.grabFramebuffer().convertToFormat(QImage.Format.Format_RGBA8888)
        assert not image.isNull()
        assert image.save(str(artifacts / f"{name}.png"))
        pixels = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(image.height(), image.width(), 4)
        return pixels[:, :, :3].copy()

    def point_at(x, y):
        scale = viewport.width() / (2 * viewport.camera.distance)
        return QPoint(round(viewport.width() / 2 + x * scale), round(viewport.height() / 2 - y * scale))

    def dimension_pixels(image):
        return (image[:, :, 0] > 175) & (image[:, :, 1] > 65) & (image[:, :, 1] < 145) & (image[:, :, 2] > 225)

    def spatial_resources():
        manager = viewport._buffers[display._source]
        buffers = {value for channel in manager.buffer_ids.values() for value in channel.values()}
        textures = [manager.transform_texture, manager.settings_texture]
        for texture in textures:
            GL.glBindTexture(GL.GL_TEXTURE_BUFFER, texture)
            buffers.add(int(GL.glGetTexLevelParameteriv(GL.GL_TEXTURE_BUFFER, 0, GL.GL_TEXTURE_BUFFER_DATA_STORE_BINDING)))
        return buffers, textures

    def dimension_resources(rendered):
        return (
            {buffer[key] for buffer in (rendered._text_buffer, rendered._arrow_buffer) for key in ("positions", "elements")},
            rendered._text_buffer["text_texture"],
        )

    try:
        original = Scene(name="Dimension source")
        # The slope lies in front of the dimension line where they cross.
        mesh = Mesh.from_vertices_and_faces([(0, -0.7, 0.6), (1.4, -0.7, 0), (1.4, 0.7, 0.6), (0, 0.7, 0.6)], [(0, 1, 2), (0, 2, 3)])
        base_color = Color.red()
        face_color = Color.from_hex("#3D7592")
        obj = original.add(mesh, name="Measured mesh", color=base_color, facecolor=face_color)
        dimension = DistanceDimension(PointAnchor([-2.0, -0.7, 0]), ComponentAnchor(obj.guid, "vertex", 1), unit="m")
        entry = original.add_annotation(
            dimension,
            name="Distance to mesh vertex",
            style=DimensionStyle(color=Color.from_hex("#E563FF"), line_width=2.5, text_size=20, arrow_size=12, label_offset=18),
            layout=DistanceDimensionLayout(offset=0.9, plane_normal=Vector(0, 0, 1)),
        )

        # Layout normals are defensive copies with fresh nested data GUIDs.
        # Compare durable values here and assert scene and item identities below.
        source_snapshot = original.to_jsonstring(minimal=True)
        if opened_document:
            document = artifacts / "measurement.scene"
            data_dir = document / "data"
            data_dir.mkdir(parents=True)
            scene_file = document / "scene.json"
            json_dump(original, scene_file)
            for item in (mesh, dimension):
                json_dump(item, data_dir / f"{item.guid}.json")
            saved_files = document_files(document)
            restored = open_document(scene_file)
            items = [restored.item_store[item.guid] for item in (mesh, dimension)]
            assert document_files(document) == saved_files
        else:
            scene_file = artifacts / "scene.json"
            data_file = artifacts / "items.json"
            json_dump(original, scene_file)
            json_dump([mesh, dimension], data_file)
            restored = json_load(scene_file)
            items = json_load(data_file)
            assert not restored.item_store
            restored.bind_many(items)
            viewer._attach_core_scene(restored)
        assert type(restored) is Scene and restored is not original and restored.guid == original.guid
        loaded_mesh = restored.object(obj.guid)
        loaded_entry = restored.annotation(entry.guid)
        loaded_dimension = loaded_entry.item
        assert isinstance(loaded_mesh, MeshObject)
        assert loaded_mesh.item is items[0] and loaded_mesh.item is not mesh
        assert loaded_mesh.color == base_color and loaded_mesh.facecolor.default == face_color
        assert loaded_dimension is items[1] and isinstance(loaded_dimension, DistanceDimension)
        assert loaded_entry.style == entry.style and loaded_entry.layout == entry.layout
        restored_snapshot = restored.to_jsonstring(minimal=True)
        assert restored_snapshot == source_snapshot

        assert viewer._document is restored and viewer._scene is None
        initial = capture("dimension-reopened")
        (rendered,) = viewport._world_annotations[display._source]
        assert rendered.annotation_entry is loaded_entry and rendered.display_label == "3.40 m"
        np.testing.assert_allclose(rendered.display_points, [(-2.0, 0.2, 0), (1.4, 0.2, 0)], atol=1e-8)
        mark = point_at(0.75, 0.2)
        ratio = viewport.devicePixelRatioF()
        x, y = round(mark.x() * ratio), round(mark.y() * ratio)
        assert dimension_pixels(initial)[y - 2 : y + 3, x - 2 : x + 3].any()
        face_sample = point_at(0.75, -0.4)
        np.testing.assert_array_equal(initial[round(face_sample.y() * ratio), round(face_sample.x() * ratio)], face_color.rgb255)
        assert display.pick(point_at(-1.5, 0.2).x(), point_at(-1.5, 0.2).y()) is None

        QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=face_sample)
        assert viewer.state.selection.objects == (loaded_mesh,)
        capture("selected-before-move")
        viewport.makeCurrent()
        old_spatial = spatial_resources()
        original_text = rendered._text_buffer.copy()
        old_arrow = rendered._arrow_buffer.copy()
        viewport.doneCurrent()

        viewer.commands["viewer.transform_selected"](Translation.from_vector([1.2, 0, 0]))
        viewer.state.selection.clear()
        moved = capture("dimension-after-move")
        assert rendered.display_label == "4.60 m" and rendered._label == "4.60 m"
        if opened_document:
            assert document_files(document) == saved_files
        if source == "document-save":
            save_document()
            after_save = document_files(document)
            assert {path: after_save[path] for path in saved_files} == saved_files
            assert {path.name for path in after_save.keys() - saved_files.keys()} == {"current.json", "scene.json", "previous.json"}
            saved_files = after_save
        np.testing.assert_allclose(rendered.resolved_points, [(-2.0, -0.7, 0), (2.6, -0.7, 0)])
        assert np.count_nonzero(dimension_pixels(moved) ^ dimension_pixels(initial)) > 100
        assert dimension.formatted_label(original) == "3.40 m"
        viewport.makeCurrent()
        assert spatial_resources() == old_spatial
        assert rendered._arrow_buffer == old_arrow and rendered._text_buffer != original_text
        assert not GL.glIsTexture(original_text["text_texture"])
        assert not any(GL.glIsBuffer(original_text[key]) for key in ("positions", "elements"))
        viewport.doneCurrent()

        window.activateWindow()
        assert QTest.qWaitForWindowActive(window)
        viewport.setFocus(Qt.FocusReason.ShortcutFocusReason)
        QTest.keySequence(viewport, QKeySequence(QKeySequence.StandardKey.Undo))
        viewer.app.processEvents()
        undone = capture("dimension-after-undo")
        assert rendered._label == "3.40 m" and loaded_mesh.transformation is None
        np.testing.assert_array_equal(undone, initial)
        assert restored.to_jsonstring(minimal=True) == restored_snapshot
        if opened_document:
            assert document_files(document) == saved_files
            incomplete = artifacts / "incomplete.scene"
            incomplete.mkdir()
            json_dump(original, incomplete / "scene.json")
            assert not load_from_file(viewer, incomplete / "scene.json")
            assert viewer._document is restored
            np.testing.assert_array_equal(capture("failed-open-keeps-drawing"), initial)
        viewport.makeCurrent()
        assert spatial_resources() == old_spatial
        annotation_buffers, annotation_texture = dimension_resources(rendered)
        spatial_buffers, spatial_textures = old_spatial
        assert all(GL.glIsBuffer(name) for name in annotation_buffers | spatial_buffers)
        assert all(GL.glIsTexture(name) for name in [annotation_texture, *spatial_textures])
        viewport.doneCurrent()

        replacement = Scene(name="Empty replacement")
        viewer._attach_core_scene(replacement)
        assert viewer._document is replacement
        assert not capture("scene-switched").any()
        assert not rendered._inited and not viewport._world_annotations.get(display._source)
        viewport.makeCurrent()
        assert not any(GL.glIsBuffer(name) for name in annotation_buffers | spatial_buffers)
        assert not any(GL.glIsTexture(name) for name in [annotation_texture, *spatial_textures])
        gl_version = GL.glGetString(GL.GL_VERSION).decode()
        viewport.doneCurrent()
        assert restored.to_jsonstring(minimal=True) == restored_snapshot and original.to_jsonstring(minimal=True) == source_snapshot
        assert restored.annotation(entry.guid) is loaded_entry and loaded_entry.item is loaded_dimension and loaded_entry.scene is restored
        assert restored.object(obj.guid) is loaded_mesh and loaded_mesh.item is items[0] and loaded_mesh.scene is restored
        if opened_document:
            assert document_files(document) == saved_files
        if source == "document-save":
            reopened = open_document(scene_file)
            assert reopened is not restored and reopened.guid == restored.guid
            reopened_mesh = reopened.object(obj.guid)
            reopened_entry = reopened.annotation(entry.guid)
            reopened_dimension = reopened_entry.item
            assert reopened_mesh.item is reopened.item_store[mesh.guid]
            assert isinstance(reopened_dimension, DistanceDimension) and reopened_dimension is reopened.item_store[dimension.guid]
            assert reopened_dimension.formatted_label(reopened) == "4.60 m"
            np.testing.assert_allclose(list(reopened_mesh.worldtransformation.translation_vector), [1.2, 0, 0])
            np.testing.assert_array_equal(capture("saved-move-reopened"), moved)
            (reopened_drawing,) = viewport._world_annotations[display._source]
            assert reopened_drawing.annotation_entry is reopened_entry and reopened_drawing.display_label == "4.60 m"
            assert document_files(document) == saved_files
        if source in {"document-item-save", "document-mixed-save"}:
            edited = open_document(scene_file)
            measured_object = edited.object(obj.guid)
            measured_mesh = measured_object.item
            assert isinstance(measured_mesh, Mesh)
            measured_mesh.vertex_attribute(1, "x", 2.2)
            viewer.refresh_geometry([measured_object])
            mixed = source == "document-mixed-save"
            if mixed:
                viewer.transform_objects([measured_object], Translation.from_vector([1.2, 0, 0]))
            expected_label = "5.40 m" if mixed else "4.20 m"
            edited_frame = capture("anchored-vertex-moved")
            (updated_drawing,) = viewport._world_annotations[display._source]
            assert updated_drawing.display_label == expected_label
            np.testing.assert_allclose(updated_drawing.resolved_points[1], [3.4 if mixed else 2.2, -0.7, 0.0])
            assert np.count_nonzero(np.all(edited_frame == face_color.rgb255, axis=2) ^ np.all(initial == face_color.rgb255, axis=2)) > 50
            assert document_files(document) == saved_files

            if mixed:
                replace = Path.replace

                def fail_to_publish(path: Path, target: Path) -> Path:
                    if target.name == "current.json":
                        raise OSError("simulated publish failure")
                    return replace(path, target)

                with patch.object(Path, "replace", fail_to_publish), patch.object(QMessageBox, "warning") as warning:
                    (save_action,) = viewer.ui.menubar._command_actions["viewer.save_scene"]
                    save_action.trigger()
                warning.assert_called_once()
                assert "simulated publish failure" in warning.call_args.args[-1]
                assert document_files(document) == saved_files
                assert viewer._document is edited
                np.testing.assert_array_equal(capture("failed-save-keeps-live-edits"), edited_frame)

            save_document()
            saved_edit = document_files(document)
            mesh_path = Path("data") / f"{mesh.guid}.json"
            if mixed:
                assert {path: saved_edit[path] for path in saved_files} == saved_files
                added = saved_edit.keys() - saved_files.keys()
                assert {path.name for path in added} == {"current.json", "previous.json", "scene.json", mesh_path.name}
            else:
                assert {path: saved_edit[path] for path in saved_files} == saved_files
                assert {path.name for path in saved_edit.keys() - saved_files.keys()} == {"current.json", "previous.json", mesh_path.name}

            viewer._attach_core_scene(Scene())
            reopened = open_document(scene_file)
            assert reopened is not edited and reopened.guid == original.guid
            reopened_object = reopened.object(obj.guid)
            reopened_mesh = reopened_object.item
            reopened_entry = reopened.annotation(entry.guid)
            reopened_dimension = reopened_entry.item
            assert isinstance(reopened_mesh, Mesh) and reopened_mesh is reopened.item_store[mesh.guid] and reopened_mesh is not measured_mesh
            assert isinstance(reopened_dimension, DistanceDimension) and reopened_dimension is reopened.item_store[dimension.guid]
            np.testing.assert_allclose(list(reopened_object.worldtransformation.translation_vector), [1.2 if mixed else 0.0, 0.0, 0.0])
            np.testing.assert_allclose(reopened_mesh.vertex_coordinates(1), [2.2, -0.7, 0.0])
            assert reopened_mesh.to_vertices_and_faces()[1] == mesh.to_vertices_and_faces()[1]
            assert isinstance(reopened_dimension.end, ComponentAnchor) and reopened_dimension.end.object_guid == obj.guid and reopened_dimension.end.component == 1
            np.testing.assert_array_equal(capture("saved-vertex-reopened"), edited_frame)
            (reopened_drawing,) = viewport._world_annotations[display._source]
            assert reopened_drawing.annotation_entry is reopened_entry and reopened_drawing.display_label == expected_label
            assert document_files(document) == saved_edit
            if mixed:
                reopened_mesh.vertex_attribute(1, "x", 2.6)
                viewer.refresh_geometry([reopened_object])
                viewer.transform_objects([reopened_object], Translation.from_vector([0.4, 0, 0]))
                latest_frame = capture("latest-revision")
                save_document()
                saved_revisions = document_files(document)

                with patch.object(QMessageBox, "warning", side_effect=lambda *args: pytest.fail(str(args[-1]))):
                    (previous_action,) = viewer.ui.menubar._command_actions["viewer.open_previous_revision"]
                    previous_action.trigger()
                previous = viewer._document
                assert previous is not reopened

                def check_revision(scene: Scene, vertex_x: float, translation: float, label: str, frame) -> None:
                    assert scene.guid == original.guid
                    obj_at_revision = scene.object(obj.guid)
                    mesh_at_revision = obj_at_revision.item
                    annotation_at_revision = scene.annotation(entry.guid)
                    dimension_at_revision = annotation_at_revision.item
                    assert isinstance(mesh_at_revision, Mesh) and mesh_at_revision is scene.item_store[mesh.guid]
                    assert isinstance(dimension_at_revision, DistanceDimension) and dimension_at_revision is scene.item_store[dimension.guid]
                    assert isinstance(dimension_at_revision.end, ComponentAnchor)
                    assert dimension_at_revision.end.object_guid == obj.guid and dimension_at_revision.end.component == 1
                    np.testing.assert_allclose(mesh_at_revision.vertex_coordinates(1), [vertex_x, -0.7, 0.0])
                    np.testing.assert_allclose(list(obj_at_revision.worldtransformation.translation_vector), [translation, 0.0, 0.0])
                    np.testing.assert_array_equal(capture(f"reopened-{label[:4]}"), frame)
                    (annotation_drawing,) = viewport._world_annotations[display._source]
                    assert annotation_drawing.annotation_entry is annotation_at_revision and annotation_drawing.display_label == label
                    assert document_files(document) == saved_revisions

                check_revision(previous, 2.2, 1.2, "5.40 m", edited_frame)
                with patch.object(QMessageBox, "warning") as warning:
                    (save_action,) = viewer.ui.menubar._command_actions["viewer.save_scene"]
                    save_action.trigger()
                warning.assert_called_once()
                assert "Open the latest revision" in warning.call_args.args[-1]
                assert viewer._document is previous and document_files(document) == saved_revisions

                latest = open_document(scene_file)
                assert latest is not previous
                check_revision(latest, 2.6, 1.6, "6.20 m", latest_frame)

                with patch.object(QMessageBox, "warning", side_effect=lambda *args: pytest.fail(str(args[-1]))):
                    previous_action.trigger()
                    (restore_action,) = viewer.ui.menubar._command_actions["viewer.restore_previous_revision"]
                    restore_action.trigger()
                restored_latest = viewer._document
                before_restore = saved_revisions
                saved_revisions = document_files(document)
                index_path = Path("current.json")
                assert saved_revisions[index_path][0] != before_restore[index_path][0]
                assert all(saved_revisions[path] == before_restore[path] for path in before_restore if path != index_path)
                assert [path.name for path in saved_revisions.keys() - before_restore.keys()] == ["previous.json"]
                check_revision(restored_latest, 2.2, 1.2, "5.40 m", edited_frame)
                save_document()
                assert document_files(document) == saved_revisions

                with patch.object(QMessageBox, "warning", side_effect=lambda *args: pytest.fail(str(args[-1]))):
                    previous_action.trigger()
                check_revision(viewer._document, 2.6, 1.6, "6.20 m", latest_frame)
                check_revision(open_document(scene_file), 2.2, 1.2, "5.40 m", edited_frame)

                def select_history(row: int, count: int, *, restore: bool = False) -> Scene:
                    def operate(dialog: QDialog) -> int:
                        entries = dialog.findChild(QListWidget)
                        buttons = dialog.findChild(QDialogButtonBox)
                        assert entries is not None and buttons is not None
                        assert entries.count() == count and entries.item(0).text().endswith("(latest)")
                        restore_button = next(button for button in buttons.buttons() if isinstance(button, QPushButton) and button.text() == "Restore as Latest")
                        assert not restore_button.isEnabled()
                        entries.setCurrentRow(row)
                        assert restore_button.isEnabled() == (row > 0)
                        button = restore_button if restore else buttons.button(QDialogButtonBox.StandardButton.Open)
                        assert button is not None
                        button.click()
                        return dialog.result()

                    with patch.object(QDialog, "exec", operate), patch.object(QMessageBox, "warning", side_effect=lambda *args: pytest.fail(str(args[-1]))):
                        (history_action,) = viewer.ui.menubar._command_actions["viewer.show_revision_history"]
                        history_action.trigger()
                    return viewer._document

                base = select_history(3, 4)
                check_revision(base, 1.4, 0.0, "3.40 m", initial)
                before_history_restore = saved_revisions
                restored_base = select_history(3, 4, restore=True)
                saved_revisions = document_files(document)
                assert saved_revisions[index_path][0] != before_history_restore[index_path][0]
                assert all(saved_revisions[path] == before_history_restore[path] for path in before_history_restore if path != index_path)
                assert [path.name for path in saved_revisions.keys() - before_history_restore.keys()] == ["previous.json"]
                check_revision(restored_base, 1.4, 0.0, "3.40 m", initial)

                restored_object = restored_base.object(obj.guid)
                assert not viewer.undo() and not viewer.redo()
                viewer.set_mesh_vertex_position(restored_object, 1, (1.9, -0.7, 0.0))
                new_frame = capture("edited-after-restore")
                check_revision(restored_base, 1.9, 0.0, "3.90 m", new_frame)
                assert not np.array_equal(new_frame, initial)

                window.activateWindow()
                assert QTest.qWaitForWindowActive(window)
                viewport.setFocus(Qt.FocusReason.ShortcutFocusReason)
                QTest.keySequence(viewport, QKeySequence(QKeySequence.StandardKey.Undo))
                viewer.app.processEvents()
                check_revision(restored_base, 1.4, 0.0, "3.40 m", initial)
                QTest.keySequence(viewport, QKeySequence(QKeySequence.StandardKey.Redo))
                viewer.app.processEvents()
                check_revision(restored_base, 1.9, 0.0, "3.90 m", new_frame)

                before_edit_save = saved_revisions
                save_document()
                saved_revisions = document_files(document)
                assert saved_revisions[index_path][0] != before_edit_save[index_path][0]
                assert all(saved_revisions[path] == before_edit_save[path] for path in before_edit_save if path != index_path)
                assert {path.name for path in saved_revisions.keys() - before_edit_save.keys()} == {mesh_path.name, "previous.json"}

                viewport.setFocus(Qt.FocusReason.ShortcutFocusReason)
                QTest.keySequence(viewport, QKeySequence(QKeySequence.StandardKey.Undo))
                viewer.app.processEvents()
                check_revision(restored_base, 1.4, 0.0, "3.40 m", initial)

                before_undo_save = saved_revisions
                save_document()
                saved_revisions = document_files(document)
                assert saved_revisions[index_path][0] != before_undo_save[index_path][0]
                assert all(saved_revisions[path] == before_undo_save[path] for path in before_undo_save if path != index_path)
                assert {path.name for path in saved_revisions.keys() - before_undo_save.keys()} == {mesh_path.name, "previous.json"}

                viewport.setFocus(Qt.FocusReason.ShortcutFocusReason)
                QTest.keySequence(viewport, QKeySequence(QKeySequence.StandardKey.Redo))
                viewer.app.processEvents()
                check_revision(restored_base, 1.9, 0.0, "3.90 m", new_frame)

                before_redo_save = saved_revisions
                save_document()
                saved_revisions = document_files(document)
                assert saved_revisions[index_path][0] != before_redo_save[index_path][0]
                assert all(saved_revisions[path] == before_redo_save[path] for path in before_redo_save if path != index_path)
                assert {path.name for path in saved_revisions.keys() - before_redo_save.keys()} == {mesh_path.name, "previous.json"}
                reopened_redo = open_document(scene_file)
                assert reopened_redo is not restored_base
                assert not viewer.undo() and not viewer.redo()
                check_revision(reopened_redo, 1.9, 0.0, "3.90 m", new_frame)

                earlier_revisions = [
                    (1.4, 0.0, "3.40 m", initial),
                    (1.9, 0.0, "3.90 m", new_frame),
                    (1.4, 0.0, "3.40 m", initial),
                    (2.2, 1.2, "5.40 m", edited_frame),
                    (2.6, 1.6, "6.20 m", latest_frame),
                    (2.2, 1.2, "5.40 m", edited_frame),
                    (1.4, 0.0, "3.40 m", initial),
                ]
                for row, revision in enumerate(earlier_revisions, start=1):
                    check_revision(select_history(row, 8), *revision)
                check_revision(select_history(0, 8), 1.9, 0.0, "3.90 m", new_frame)
        report_path.write_text(json.dumps({"status": "passed", "source": source, "platform": viewer.app.platformName(), "gl_version": gl_version, "artifacts": str(artifacts)}))
    finally:
        viewport.close()
        window.close()


@pytest.mark.parametrize("source", ["standalone", "document", "document-save", "document-item-save", "document-mixed-save"])
def test_saved_associative_dimension_follows_mesh_move_and_undo(tmp_path, source):
    report_path = tmp_path / "saved-dimension-viewport.json"
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), str(report_path), source], cwd=tmp_path, capture_output=True, text=True, timeout=30, check=False)
    report = json.loads(report_path.read_text()) if report_path.exists() else {}
    output = result.stdout + result.stderr
    if report.get("status") == "unavailable" or (not report and "no qt platform plugin could be initialized" in output.lower()):
        pytest.skip(f"A native Qt/OpenGL context is unavailable: {report or output.strip()}")
    assert result.returncode == 0, output
    assert report.get("status") == "passed", report
    print(report)


if __name__ == "__main__":
    _run_native(Path(sys.argv[1]), sys.argv[2])
