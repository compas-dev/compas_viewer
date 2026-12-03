import json
import subprocess
import sys
from pathlib import Path

import pytest


def test_core_object_settings_survive_scene_save_and_reopen(tmp_path):
    report_path = tmp_path / "object-settings.json"
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), str(report_path)], cwd=tmp_path, capture_output=True, text=True, timeout=30, check=False)
    report = json.loads(report_path.read_text()) if report_path.exists() else {}
    output = result.stdout + result.stderr
    if report.get("status") == "unavailable" or (not report and "no qt platform plugin could be initialized" in output.lower()):
        pytest.skip(f"A native Qt/OpenGL context is unavailable: {report or output.strip()}")
    assert result.returncode == 0, output
    assert report.get("status") == "passed", report


def _run_native(report_path: Path) -> None:
    from unittest.mock import patch

    from PySide6.QtCore import QPoint
    from PySide6.QtCore import Qt
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QColor
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QColorDialog
    from PySide6.QtWidgets import QDialog
    from PySide6.QtWidgets import QFileDialog
    from PySide6.QtWidgets import QListWidget
    from PySide6.QtWidgets import QMessageBox

    from compas.colors import Color
    from compas.data import json_dumps
    from compas.geometry import Circle
    from compas.geometry import Frame
    from compas.geometry import Line
    from compas.geometry import Point
    from compas.geometry import Translation
    from compas.scene import PointAnchor
    from compas_viewer import Viewer
    from compas_viewer.components.booleantoggle import BooleanToggle
    from compas_viewer.components.colorpicker import ColorPicker
    from compas_viewer.components.numberedit import NumberEdit
    from compas_viewer.config import Config
    from compas_viewer.snapping import SnapKind

    config = Config()
    config.window.width = 1100
    config.window.height = 720
    viewer = Viewer(config, _standalone_viewport=True)
    scene = viewer.scene
    point = scene.add(Point(-3, 1, 0), show=False, show_points=False)
    circle = scene.add(Circle(1))
    line = scene.add(Line((2.2, 1, 0), (3.8, 1, 0)))
    shift = Translation.from_vector((0.25, -0.15, 0.1))
    frame = scene.add(Frame((2.1, -1.45, 0), (1, 0, 0), (0, 1, 0)), transformation=shift)
    center, origin = circle.item.center, frame.item.point.transformed(shift)
    entries = point, circle, line, frame
    viewport = viewer._drawing_widget
    window = viewer.ui.window.widget
    panel = viewer.ui.sidebar.object_setting
    tree = viewer.ui.sidebar.sceneform.widget
    viewer.refresh_hierarchy()
    viewer.running = True
    viewer.ui.init()
    viewer.app.processEvents()

    def fields(entry):
        viewer.state.selection.replace((entry,))
        return {child.label.text(): child for child in panel.children if isinstance(child, (BooleanToggle, ColorPicker, NumberEdit))}

    def edit(entry, label, value):
        control = fields(entry)[label]
        if isinstance(control, BooleanToggle):
            control.checkbox.setChecked(value)
        elif isinstance(control, NumberEdit):
            control.spinbox.setValue(value)
        else:
            with patch.object(QColorDialog, "getColor", return_value=QColor(value)):
                control.color_button.click()

    def check_color_dialog(entry, label):
        picker = fields(entry)[label]
        assert isinstance(picker, ColorPicker) and picker.color_button.isEnabled()
        opened = []
        native_dialogs_disabled = viewer.app.testAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs)

        def cancel_dialog():
            dialog = viewer.app.activeModalWidget()
            if isinstance(dialog, QDialog):
                if isinstance(dialog, QColorDialog):
                    opened.append((dialog.parentWidget(), dialog.windowTitle(), dialog.currentColor()))
                dialog.reject()

        try:
            viewer.app.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs, True)
            QTimer.singleShot(100, cancel_dialog)
            QTest.mouseClick(picker.color_button, Qt.MouseButton.LeftButton)
        finally:
            viewer.app.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs, native_dialogs_disabled)
        assert opened == [(window, label, picker.current_color)]

    def pixel(world):
        projected = viewport.project_point(world)
        assert projected is not None, world
        position = QPoint(round(projected.x), round(projected.y))
        assert viewport.rect().contains(position), (world, position, viewport.rect(), viewport.view, viewport.camera.target, viewport.camera.distance)
        return position

    def click(world):
        QTest.mouseClick(window.windowHandle(), Qt.MouseButton.LeftButton, pos=viewport.mapTo(window, pixel(world)))

    def pick(world, expected):
        click(world)
        assert viewer.state.selection.objects == ((expected,) if expected is not None else ()), world
        assert [row.node for row in tree.selectedItems()] == ([expected] if expected is not None else [])

    def check_rendered_colors(samples):
        viewer.state.selection.clear()
        image = viewport.grabFramebuffer()
        scale = viewport.devicePixelRatioF()
        for position, color in samples:
            sample = pixel(position)
            actual = image.pixelColor(round(sample.x() * scale), round(sample.y() * scale)).getRgb()[:3]
            assert actual == color.rgb255, (position, actual, color)
        assert image.save(str(report_path.with_suffix(".png")))

    names = ("show", "show_points", "show_lines", "pointcolor", "linecolor", "pointsize", "linewidth", "opacity")

    def state(entry):
        return {name: getattr(entry, name) for name in (*names, "size") if hasattr(entry, name)}

    directory = report_path.parent / "Object Settings.scene"
    path = directory / "scene.json"
    actions = viewer.ui.menubar._command_actions
    measurement = viewer.state.measurement
    document = viewer._scene_document
    assert document is not None and document.draft is scene and document.path is None

    def switch_revision(row, labels):
        def choose(dialog):
            entries = dialog.findChild(QListWidget)
            assert entries is not None
            assert [entries.item(i).text() for i in range(entries.count())] == labels
            entries.setCurrentRow(row)
            dialog.accept()
            return dialog.result()

        with patch.object(QDialog, "exec", choose), patch.object(QMessageBox, "warning", side_effect=lambda *args: pytest.fail(str(args[-1]))):
            actions["viewer.show_revision_history"][0].trigger()

    def inspect_markers():
        selection = viewer.state.selection.objects
        annotations = tuple(viewer.scene.annotations)
        actions["viewer.inspect_distance"][0].trigger()
        click(center)
        assert measurement.first_snap is not None and measurement.first_snap.kind is SnapKind.CIRCLE_CENTER
        click(origin)
        inspection = measurement.completed_inspection
        assert inspection is not None and inspection.start == center and inspection.end == origin
        assert inspection.distance == pytest.approx(center.distance_to_point(origin))
        assert viewer.state.selection.objects == selection and tuple(viewer.scene.annotations) == annotations
        actions["viewer.cancel_measurement"][0].trigger()

    def save(first=False):
        with (
            patch.object(QMessageBox, "warning", side_effect=lambda *args: pytest.fail(str(args[-1]))),
            patch.object(QFileDialog, "getSaveFileName", return_value=(str(directory), "")) as chooser,
        ):
            actions["viewer.save_scene"][0].trigger()
        assert chooser.call_count == int(first)
        assert path.is_file()

    def reopen(source):
        expected = {entry.guid: state(entry) for entry in (source.object(original.guid) for original in entries)}
        previous_scene = viewer.scene
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")):
            actions["viewer.load_scene"][0].trigger()
        viewport.camera.target = (0, 0, 0)
        viewport.camera.distance = 5.0
        restored = viewer.scene
        assert restored is not previous_scene and restored.guid == scene.guid
        for original in entries:
            current = restored.object(original.guid)
            assert current.item_guid == original.item.guid
            if current.show:
                assert json_dumps(current.item, minimal=True) == json_dumps(original.item, minimal=True)
            assert state(current) == expected[original.guid]
        return tuple(restored.object(original.guid) for original in entries)

    try:
        if not viewport.isValid():
            report_path.write_text(json.dumps({"status": "unavailable", "platform": viewer.app.platformName()}))
            return
        assert QTest.qWaitForWindowExposed(window, 3000)
        viewport.camera.distance = 5.0
        switch_revision(0, ["Working Draft (current)", "Baseline"])
        assert circle.show_lines and frame.show_lines and not circle.show_points and not frame.show_points
        actions["viewer.inspect_distance"][0].trigger()
        for marker in (center, origin):
            click(marker)
            assert measurement.first_snap is None
        actions["viewer.cancel_measurement"][0].trigger()

        point_fields = fields(point)
        assert {"Visible", "Point color", "Point size", "Opacity"} <= point_fields.keys()
        assert all("surface" not in label.lower() and "stroke" not in label.lower() and "line" not in label.lower() for label in point_fields)
        assert "Show point" not in point_fields
        pick(point.item, None)
        edit(point, "Visible", True)
        edit(point, "Point size", 14)
        edit(point, "Point color", "#35cb82")
        assert not point.show_points and point.pointsize == 14 and point.pointcolor.rgb255 == Color.from_hex("#35cb82").rgb255
        edit(point, "Visible", False)
        pick(point.item, None)
        edit(point, "Visible", True)

        for curve in (circle, line):
            curve_fields = fields(curve)
            assert {"Visible", "Show stroke", "Stroke color", "Stroke width", "Show points", "Point color", "Point size", "Opacity"} <= curve_fields.keys()
            assert not any("surface" in label.lower() for label in curve_fields)
            edit(curve, "Show points", True)
            edit(curve, "Point size", 13)
            edit(curve, "Point color", "#bd72e2")
            edit(curve, "Stroke width", 5)
            edit(curve, "Stroke color", "#e87328")
            assert curve.show_points and curve.pointsize == 13 and curve.pointcolor.rgb255 == Color.from_hex("#bd72e2").rgb255
            assert curve.show_lines and curve.linewidth == 5 and curve.linecolor.rgb255 == Color.from_hex("#e87328").rgb255

        frame_fields = fields(frame)
        assert {"Visible", "Show axes", "Axis width", "Axis length", "Show origin", "Origin color", "Origin size", "Opacity"} <= frame_fields.keys()
        assert not any("surface" in label.lower() or "axis color" in label.lower() for label in frame_fields)
        edit(frame, "Show origin", True)
        edit(frame, "Origin color", "#6ccfff")
        edit(frame, "Origin size", 15)
        edit(frame, "Axis width", 4)
        edit(frame, "Axis length", 1.7)
        assert frame.show_points and frame.pointsize == 15 and frame.pointcolor.rgb255 == Color.from_hex("#6ccfff").rgb255
        assert frame.show_lines and frame.size == 1.7 and frame.linewidth == 4

        with patch.object(QFileDialog, "getSaveFileName", side_effect=AssertionError("Adding a revision opened the Save dialog")):
            actions["viewer.add_scene_revision"][0].trigger()
        revisions = document.revisions
        assert len(revisions) == 2 and document.path is None and not directory.exists()
        switch_revision(2, ["Working Draft (current)", "Revision 1", "Baseline"])
        baseline = viewer.scene
        assert not baseline.object(frame.guid).show_points and not baseline.object(circle.guid).show_points
        assert not panel.widget.isEnabled() and actions["viewer.save_scene"][0].isEnabled()
        assert actions["viewer.save_scene"][0].text() == "Save Working Draft"
        assert actions["viewer.return_to_working_draft"][0].isVisible()
        assert window.windowTitle() == f"{config.window.title} — Baseline (read-only)"
        baseline_picker = fields(baseline.object(frame.guid))["Origin color"]
        assert isinstance(baseline_picker, ColorPicker) and not baseline_picker.color_button.isEnabled()
        with patch.object(QColorDialog, "getColor") as choose_color:
            baseline_picker.color_button.click()
            choose_color.assert_not_called()
        viewer.state.selection.clear()
        assert document.path is None and not directory.exists()
        save(first=True)
        assert document.revisions == revisions and viewer.scene is baseline
        switch_revision(1, ["Working Draft", "Revision 1", "Baseline (current)"])
        assert viewer.scene.object(frame.guid).show_points and viewer.scene.object(circle.guid).show_points
        assert window.windowTitle() == f"{config.window.title} — Revision 1 (read-only)"
        return_button = viewer.ui.sidebar._return_to_draft_buttons[0]
        assert return_button.isVisible()
        QTest.mouseClick(return_button, Qt.MouseButton.LeftButton)
        assert return_button.isHidden() and not actions["viewer.return_to_working_draft"][0].isVisible()
        assert viewer.scene is scene and panel.widget.isEnabled()
        assert window.windowTitle() == config.window.title
        assert actions["viewer.save_scene"][0].text() == "Save Scene"
        check_color_dialog(frame, "Origin color")
        restored_point, restored_circle, restored_line, restored_frame = reopen(scene)
        assert viewer._scene_document.revisions == revisions
        circle_stroke = Point(0, 1, 0)
        line_stroke = Point(3, 1, 0)
        axis = origin + frame.item.xaxis * 1.4
        check_rendered_colors(
            (
                (point.item, restored_point.pointcolor),
                (circle_stroke, restored_circle.linecolor),
                (line_stroke, restored_line.linecolor),
                (origin, restored_frame.pointcolor),
                (axis, Color.red()),
            )
        )
        for position, expected in (
            (point.item, restored_point),
            (circle_stroke, restored_circle),
            (line_stroke, restored_line),
            (axis, restored_frame),
        ):
            pick(position, expected)
        actions["viewer.inspect_distance"][0].trigger()
        click(circle_stroke)
        assert measurement.first_snap is None
        inspect_markers()

        for curve, position in ((restored_circle, circle_stroke), (restored_line, line_stroke)):
            edit(curve, "Show stroke", False)
            assert not curve.show_lines
            pick(position, None)
        edit(restored_frame, "Show axes", False)
        edit(restored_point, "Opacity", 0.8)
        edit(restored_point, "Visible", False)
        assert not restored_frame.show_lines and restored_point.opacity == 0.8
        save()
        assert (directory / "current.json").is_file()
        restored_point, restored_circle, restored_line, restored_frame = reopen(viewer.scene)
        for position, expected in (
            (point.item, None),
            (center, restored_circle),
            (line.item.start, restored_line),
            (origin, restored_frame),
            (circle_stroke, None),
            (line_stroke, None),
            (axis, None),
        ):
            pick(position, expected)
        inspect_markers()
        actions["viewer.add_associative_distance_dimension"][0].trigger()
        for marker in (center, origin):
            click(marker)
            assert measurement.first_snap is None and measurement.rejection is not None and "fixed dimensions" in measurement.rejection
        actions["viewer.add_fixed_distance_dimension"][0].trigger()
        click(origin)
        assert measurement.first_snap is not None and measurement.first_snap.kind is SnapKind.FRAME_ORIGIN
        click(center)
        (dimension,) = viewer.scene.annotations
        assert isinstance(dimension.item.start, PointAnchor) and dimension.item.start.resolve() == origin
        assert isinstance(dimension.item.end, PointAnchor) and dimension.item.end.resolve() == center
        assert not restored_point.show
        (point_row,) = tree.findItems(restored_point.name, Qt.MatchFlag.MatchExactly, 0)
        tree.scrollToItem(point_row)
        QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=tree.visualItemRect(point_row).center())
        assert viewer.state.selection.objects == (restored_point,)
        edit(restored_point, "Visible", True)
        assert restored_point.show and restored_point.item.guid == point.item.guid
        pick(point.item, restored_point)
        report_path.write_text(json.dumps({"status": "passed", "platform": viewer.app.platformName(), "scale": viewport.devicePixelRatioF()}))
    finally:
        viewport.close()
        window.close()


if __name__ == "__main__":
    _run_native(Path(sys.argv[1]))
