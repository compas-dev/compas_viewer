import json
import subprocess
import sys
from pathlib import Path

import pytest


def _run_native(report_path: Path) -> None:
    from tempfile import mkdtemp

    from OpenGL import GL
    from PySide6.QtCore import QEvent
    from PySide6.QtCore import QPoint
    from PySide6.QtCore import QPointF
    from PySide6.QtCore import QRect
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeySequence
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtTest import QSignalSpy
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QRubberBand

    from compas.colors import Color
    from compas.datastructures import Mesh
    from compas.geometry import Box
    from compas.geometry import Point
    from compas.geometry import Pointcloud
    from compas.geometry import Translation
    from compas.scene import Scene
    from compas_viewer import Viewer
    from compas_viewer.config import Config
    from compas_viewer.measurement import SNAP_RADIUS
    from compas_viewer.renderer import Renderer
    from compas_viewer.renderer import _viewport
    from compas_viewer.renderer._drawing import Drawing
    from compas_viewer.renderer._viewport import Viewport

    pick_allocations = []

    class TracedPickTarget(_viewport.OffscreenBufferContext):
        def __enter__(self):
            super().__enter__()
            assert GL.glIsFramebuffer(self.fbo) and GL.glIsTexture(self.texture) and GL.glIsRenderbuffer(self.depth_buffer)
            pick_allocations.append((self.fbo, self.texture, self.depth_buffer))
            return self

    _viewport.OffscreenBufferContext = TracedPickTarget
    config = Config()
    config.window.width = 820
    config.window.height = 480
    config.renderer.show_grid = False
    config.renderer.backgroundcolor = Color.black()
    viewer = Viewer(config, _standalone_viewport=True)
    viewport = viewer._drawing_widget
    assert isinstance(viewport, Viewport)
    display = viewer._scene_display
    assert display is not None
    window = viewer.ui.window.widget
    assert viewport is viewer.ui.viewport.drawing_widget and not window.findChildren(Renderer)
    viewer.running = True
    viewer.ui.init()
    viewer.app.processEvents()
    context = viewport.context()
    if context is None or not viewport.isValid() or not context.isValid():
        report_path.write_text(json.dumps({"status": "unavailable", "platform": viewer.app.platformName()}))
        window.close()
        return

    report_path.write_text(json.dumps({"status": "available", "platform": viewer.app.platformName()}))
    images = Path(mkdtemp(prefix="compas-adr056-viewer-"))

    def capture(name):
        image = viewport.grabFramebuffer()
        assert not image.isNull()
        assert image.save(str(images / f"{name}.png"))
        return image

    def point_at(x):
        scale = viewport.width() / (2 * viewport.camera.distance)
        return QPoint(round(viewport.width() / 2 + x * scale), viewport.height() // 2)

    def pixel_at(image, point):
        ratio = viewport.devicePixelRatioF()
        return image.pixelColor(round(point.x() * ratio), round(point.y() * ratio)).getRgb()[:3]

    def assert_presented_pixel(point, expected):
        if viewer.app.platformName() != "cocoa":
            return
        assert QTest.qWaitForWindowExposed(window)
        swapped = QSignalSpy(viewport.frameSwapped)
        # Read the native window after composition, including the Qt sidebar.
        point = viewport.mapTo(window, point)
        actual = None
        for _ in range(20):
            viewport.update()
            QTest.qWait(30)
            if not swapped.count():
                continue
            presented = window.screen().grabWindow(window.winId())
            if not presented.isNull():
                ratio = presented.devicePixelRatio()
                actual = presented.toImage().pixelColor(round(point.x() * ratio), round(point.y() * ratio)).getRgb()[:3]
                if actual == expected:
                    break
        assert actual == expected, (point, expected, actual)

    def click(point, modifiers=Qt.KeyboardModifier.NoModifier):
        before = len(pick_allocations)
        QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, modifiers, pos=point)
        assert len(pick_allocations) == before + 1
        assert_pick_target_released()

    def focus_viewport():
        window.raise_()
        handle = window.windowHandle()
        if handle is not None:
            handle.requestActivate()
        window.activateWindow()
        assert QTest.qWaitForWindowActive(window)
        viewport.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def assert_pick_target_released():
        viewport.makeCurrent()
        try:
            fbo, texture, depth = pick_allocations[-1]
            assert not GL.glIsFramebuffer(fbo) and not GL.glIsTexture(texture) and not GL.glIsRenderbuffer(depth)
        finally:
            viewport.doneCurrent()

    def drawing_resources():
        manager = viewport._buffers[display._source]
        buffers = {name for entries in manager.buffer_ids.values() for name in entries.values()}
        buffers.update((manager.transform_buffer, manager.settings_buffer))
        textures = manager.transform_texture, manager.settings_texture
        assert all(GL.glIsBuffer(name) for name in buffers) and all(GL.glIsTexture(name) for name in textures)
        return buffers, textures

    def mesh_at(z):
        return Mesh.from_vertices_and_faces([(-0.65, -0.65, z), (0.65, -0.65, z), (0.65, 0.65, z), (-0.65, 0.65, z)], [(0, 1, 2), (0, 2, 3)])

    try:
        scene = Scene()
        group = scene.add_group("Group", transformation=Translation.from_vector([-1.4, 0, 0]))
        front_data = mesh_at(0.25)
        front = scene.add(front_data, parent=group, name="Front mesh", facecolor=Color.green())
        back = scene.add(mesh_at(0), parent=group, name="Back mesh", facecolor=Color.red())
        original_json = scene.to_jsonstring()
        viewer._attach_core_scene(scene)
        assert viewer._document is scene and viewer._scene is None
        old_point, moved_point = point_at(-1.4), point_at(1.4)
        assert_presented_pixel(old_point, (0, 255, 0))
        shown = capture("mesh-before-pick")
        assert pixel_at(shown, old_point) == (0, 255, 0)
        click(old_point)
        assert viewer.state.selection.objects == (front,)
        tree = viewer.ui.sidebar.sceneform.widget
        assert [item.node for item in tree.selectedItems()] == [front]
        assert_presented_pixel(old_point, (255, 255, 0))
        picked = capture("mesh-picked")
        assert pixel_at(picked, old_point) == (255, 255, 0)
        viewport.makeCurrent()
        old_resources = drawing_resources()
        gl_version = GL.glGetString(GL.GL_VERSION).decode()
        viewport.doneCurrent()

        delta = Translation.from_vector([2.8, 0, 0])
        viewer.commands["viewer.transform_selected"](delta)
        assert front.transformation == delta and back.transformation is None
        moved = capture("mesh-moved")
        assert pixel_at(moved, old_point) == (255, 0, 0)
        assert pixel_at(moved, moved_point) == (255, 255, 0)
        viewport.makeCurrent()
        assert drawing_resources() == old_resources
        viewport.doneCurrent()

        focus_viewport()
        QTest.keySequence(viewport, QKeySequence(QKeySequence.StandardKey.Undo))
        viewer.app.processEvents()
        assert front.transformation is None and scene.to_jsonstring() == original_json
        assert capture("mesh-undone") == picked
        viewport.makeCurrent()
        assert drawing_resources() == old_resources
        viewport.doneCurrent()

        replacement = Scene()
        replacement_mesh = replacement.add(mesh_at(0), transformation=Translation.from_vector([1.4, 0, 0]), facecolor=Color.blue())
        old_ids = set(display._pick_colors.values())
        old_buffers, old_textures = old_resources
        viewer._attach_core_scene(replacement)
        assert viewer._document is replacement and viewer.state.selection.objects == ()
        assert old_ids.isdisjoint(display._pick_colors.values()) and viewer.redo() is False
        assert scene.to_jsonstring() == original_json and front.item is front_data and front.parent is group and front.scene is scene
        click(old_point)
        assert viewer.state.selection.objects == ()
        viewport.makeCurrent()
        assert not any(GL.glIsBuffer(name) for name in old_buffers) and not any(GL.glIsTexture(name) for name in old_textures)
        viewport.doneCurrent()
        switched = capture("scene-switched")
        assert pixel_at(switched, old_point) == (0, 0, 0) and pixel_at(switched, moved_point) == (0, 0, 255)
        click(moved_point)
        assert viewer.state.selection.objects == (replacement_mesh,)
        assert [item.node for item in tree.selectedItems()] == [replacement_mesh]

        transparent_scene = Scene()
        transparent = transparent_scene.add(mesh_at(0.25), facecolor=Color.blue(), opacity=0.5)
        native_source = object()

        def submit_native(z):
            vertices, faces = mesh_at(z).to_vertices_and_faces()
            viewport.set_drawings(native_source, [Drawing(_frontfaces_data=(vertices, [Color.red()] * len(vertices), faces))])

        center = point_at(0.0)
        viewer._attach_core_scene(transparent_scene)
        submit_native(0.0)
        scene_first = capture("translucent-scene-first")
        red, green, blue = pixel_at(scene_first, center)
        assert red in (127, 128) and green == 0 and blue in (127, 128), (red, green, blue)
        click(center)
        assert viewer.state.selection.objects == (transparent,)
        viewer._attach_core_scene(Scene())
        viewer._attach_core_scene(transparent_scene)
        assert capture("translucent-native-first") == scene_first

        submit_native(0.5)
        assert pixel_at(capture("translucent-scene-occluded"), center) == (255, 0, 0)
        click(center)
        assert viewer.state.selection.objects == ()
        viewer._attach_core_scene(Scene())
        assert pixel_at(capture("translucent-scene-detached"), center) == (255, 0, 0)

        viewport.set_drawings(native_source, ())
        mixed_scene = Scene()
        back = mixed_scene.add(mesh_at(0.0), facecolor=Color.red())
        mixed_scene.add(mesh_at(0.25), facecolor=Color(0, 0, 1, 0.5))
        viewer._attach_core_scene(mixed_scene)
        before_opacity_edit = capture("mixed-alpha-before")
        mixed_buffers = viewport._buffers[display._source]
        viewer.state.selection.replace((back,))
        settings = viewer.ui.sidebar.object_setting
        opacity = next(child for child in settings.children if getattr(child, "label", None) is not None and child.label.text() == "Opacity")
        opacity.spinbox.setValue(0.5)
        viewer.state.selection.clear()
        mixed_alpha = capture("mixed-alpha-after")
        red, green, blue = pixel_at(mixed_alpha, center)
        assert mixed_alpha != before_opacity_edit and red in (63, 64) and green == 0 and blue in (127, 128), (red, green, blue)
        assert viewport._buffers[display._source] is mixed_buffers

        cloud_scene = Scene()
        cloud = Pointcloud([(-2, 0, 0), (0, 0, 0), (2, 0, 0)])
        cloud_group = cloud_scene.add_group("Cloud placement", transformation=Translation.from_vector((0.25, 0, 0)))
        cloud_object = cloud_scene.add(cloud, parent=cloud_group, pointcolor=Color.red(), pointsize=16)
        other_instance = cloud_scene.add(cloud, transformation=Translation.from_vector((0, 1.2, 0)), pointcolor=Color.green(), pointsize=16)
        covering_mesh = cloud_scene.add(mesh_at(0.5), facecolor=Color.blue())
        cloud_scene.add(Pointcloud([]))
        viewer._attach_core_scene(cloud_scene)
        cloud_frame = viewport.grabFramebuffer()
        cloud_buffers = viewport._buffers[display._source]
        cloud_pick_ids = display._pick_colors.copy()
        left_cloud_point, right_cloud_point = point_at(-1.75), point_at(2.25)
        covered_point = point_at(0.25)
        projected_instance = viewport.project_point(Point(0, 1.2, 0))
        assert projected_instance is not None
        instance_point = QPoint(round(projected_instance.x), round(projected_instance.y))
        assert pixel_at(cloud_frame, left_cloud_point) == pixel_at(cloud_frame, right_cloud_point) == (255, 0, 0)
        assert pixel_at(cloud_frame, instance_point) == (0, 255, 0)
        assert pixel_at(cloud_frame, covered_point) == (0, 0, 255)
        for point, obj in ((left_cloud_point, cloud_object), (right_cloud_point, cloud_object), (covered_point, covering_mesh), (instance_point, other_instance)):
            click(point)
            assert viewer.state.selection.objects == (obj,) and [item.node for item in tree.selectedItems()] == [obj]
        assert cloud_object.item is other_instance.item is cloud

        def set_cloud_visibility(visible):
            viewer.state.selection.replace((cloud_object,))
            settings = viewer.ui.sidebar.object_setting
            fields = {child.label.text(): child for child in settings.children if getattr(child, "label", None) is not None}
            assert {"Visible", "Point color", "Point size", "Opacity"} <= fields.keys()
            assert not any(name.startswith("Show") for name in fields)
            toggle = fields["Visible"]
            toggle.checkbox.setChecked(visible)

        set_cloud_visibility(False)
        assert pixel_at(viewport.grabFramebuffer(), left_cloud_point) == (0, 0, 0)
        click(left_cloud_point)
        assert viewer.state.selection.objects == ()
        set_cloud_visibility(True)
        click(left_cloud_point)
        assert viewer.state.selection.objects == (cloud_object,)
        assert viewport._buffers[display._source] is cloud_buffers and display._pick_colors == cloud_pick_ids
        measurement = display.query_snap_context_at((float(left_cloud_point.x()), float(left_cloud_point.y())), SNAP_RADIUS)
        assert measurement.winner is None and not measurement.points

        selection_scene = Scene()
        positions = (-2.0, 0.0, 2.0)
        colors = (Color.red(), Color.green(), Color.blue())
        left, middle, right = objects = tuple(
            selection_scene.add(mesh_at(0.0), transformation=Translation.from_vector([x, 0, 0]), facecolor=color) for x, color in zip(positions, colors, strict=True)
        )
        original_json = selection_scene.to_jsonstring()
        viewer._attach_core_scene(selection_scene)
        rows = {tree.topLevelItem(index).node: tree.topLevelItem(index) for index in range(tree.topLevelItemCount())}
        assert len(rows) == 3
        ctrl = Qt.KeyboardModifier.ControlModifier
        shift = Qt.KeyboardModifier.ShiftModifier
        notifications = []
        viewer.state.changed.connect(lambda path, value: notifications.append(value) if path == "selection" else None)

        def click_row(obj, modifiers=Qt.KeyboardModifier.NoModifier):
            QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, modifiers, pos=tree.visualItemRect(rows[obj]).center())

        def assert_selection(*selected, changed=True):
            assert viewer.state.selection.objects == selected
            assert {row.node for row in tree.selectedItems()} == set(selected)
            expected = [tuple(obj.guid for obj in selected)] if changed else []
            assert notifications == expected
            notifications.clear()
            frame = viewport.grabFramebuffer()
            for obj, x, color in zip(objects, positions, colors, strict=True):
                assert pixel_at(frame, point_at(x)) == ((255, 255, 0) if obj in selected else color.rgb255)

        click_row(left)
        assert_selection(left)
        click_row(right, ctrl)
        assert_selection(left, right)
        click_row(left, ctrl)
        assert_selection(right)
        click(point_at(-2.0), ctrl)
        assert_selection(right, left)
        click(point_at(2.0), ctrl)
        assert_selection(right, left, changed=False)
        background = QPoint(viewport.width() // 2, viewport.height() // 4)
        click(background, ctrl)
        assert_selection(right, left, changed=False)
        click(point_at(0.0))
        assert_selection(middle)
        click_row(left)
        assert_selection(left)
        click_row(right, shift)
        assert_selection(left, middle, right)
        click(background)
        assert_selection()
        assert selection_scene.to_jsonstring() == original_json

        def drag_box(start, end, *, picks=True):
            preview = viewport.findChild(QRubberBand)
            assert preview is not None and not preview.isVisible()
            before = len(pick_allocations)
            QTest.mousePress(viewport, Qt.MouseButton.LeftButton, shift, pos=start)
            QTest.mouseMove(viewport, end)
            assert preview.isVisible() and preview.geometry() == QRect(start, end).normalized()
            assert not notifications
            QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, shift, pos=end)
            assert not preview.isVisible()
            assert len(pick_allocations) == before + int(picks)
            if picks:
                assert_pick_target_released()

        click_row(right)
        assert_selection(right)
        center_y = viewport.height() // 2
        padding = point_at(0.95).x() - point_at(0.0).x()
        start = QPoint(point_at(-2.95).x(), center_y - padding)
        end = QPoint(point_at(0.0).x(), center_y + padding)
        drag_box(start, end)
        assert_selection(left)
        drag_box(end, start)
        assert_selection(left, middle)
        drag_box(end, start)
        assert_selection(left, middle, changed=False)
        drag_box(start, start + QPoint(1, 1), picks=False)
        assert_selection(left, middle, changed=False)

        click_row(right)
        assert_selection(right)

        def projected_pixel(x, y=0.0):
            projected = viewport.project_point(Point(x, y, 0))
            assert projected is not None
            return QPoint(round(projected.x), round(projected.y))

        def drag_navigation(button, delta, modifiers=Qt.KeyboardModifier.NoModifier):
            origin = viewport.rect().center()
            end = origin + delta
            QTest.mousePress(viewport, button, modifiers, pos=origin)
            move = QMouseEvent(QEvent.Type.MouseMove, QPointF(end), QPointF(viewport.mapToGlobal(end)), Qt.MouseButton.NoButton, button, modifiers)
            viewer.app.sendEvent(viewport, move)
            QTest.mouseRelease(viewport, button, modifiers, pos=end)

        camera = viewport.camera
        before_orbit = projected_pixel(2.0)
        camera_distance = camera.distance
        pick_count = len(pick_allocations)
        drag_navigation(Qt.MouseButton.RightButton, QPoint(62, -51))
        assert viewport.view == "top" and tuple(camera.rotation) == (0, 0, 0)
        assert projected_pixel(2.0) == before_orbit
        assert camera.distance == pytest.approx(camera_distance)

        views = {action.text().replace("&", ""): action for action in viewer.ui.menubar._command_actions["viewer.change_view"]}
        perspective, top = views["Perspective"], views["Top"]
        assert top.isChecked() and not perspective.isChecked()
        perspective.trigger()
        assert perspective.isChecked() and not top.isChecked()
        assert viewport.view == "perspective" and camera.projection(viewport.width(), viewport.height())[3, 2] == -1.0
        assert viewer.state.selection.objects == (right,) and not notifications
        before_orbit = projected_pixel(2.0)
        camera_distance = camera.distance
        before_rotation = tuple(camera.rotation)
        drag_navigation(Qt.MouseButton.RightButton, QPoint(29, 18))
        assert tuple(camera.rotation) != before_rotation and camera.distance == pytest.approx(camera_distance)
        assert projected_pixel(2.0) != before_orbit
        assert_presented_pixel(projected_pixel(2.0), (255, 255, 0))

        before_pan = projected_pixel(2.0)
        rotation = tuple(camera.rotation)
        drag_navigation(Qt.MouseButton.RightButton, QPoint(22, 14), shift)
        assert tuple(camera.rotation) == rotation and camera.distance == pytest.approx(camera_distance)
        assert projected_pixel(2.0).x() > before_pan.x() and projected_pixel(2.0).y() > before_pan.y()
        assert len(pick_allocations) == pick_count and viewer.state.selection.objects == (right,)
        assert_presented_pixel(projected_pixel(2.0), (255, 255, 0))

        def wheel(pixel_delta, angle_delta):
            cursor = viewport.rect().center()
            viewer.app.sendEvent(
                viewport,
                QWheelEvent(
                    QPointF(cursor),
                    QPointF(viewport.mapToGlobal(cursor)),
                    QPoint(0, pixel_delta),
                    QPoint(0, angle_delta),
                    Qt.MouseButton.NoButton,
                    Qt.KeyboardModifier.NoModifier,
                    Qt.ScrollPhase.NoScrollPhase,
                    False,
                ),
            )

        wheel(0, 120)
        assert camera.distance < camera_distance
        wheel(-40, 0)
        assert camera.distance == pytest.approx(camera_distance)
        wheel(0, 480)
        click(projected_pixel(0.0))
        assert viewer.state.selection.objects == (middle,) and [item.node for item in tree.selectedItems()] == [middle]
        assert_presented_pixel(projected_pixel(0.0), (255, 255, 0))
        notifications.clear()

        focus_viewport()
        assert viewport.hasFocus()
        QTest.keySequence(viewport, QKeySequence("H"))
        viewer.app.processEvents()
        assert tuple(camera.rotation) == rotation
        assert tuple(camera.target) == pytest.approx((0.0, 0.0, 0.0)), tuple(camera.target)
        for x in positions:
            for y in (-0.65, 0.65):
                for dx in (-0.65, 0.65):
                    assert viewport.rect().adjusted(1, 1, -1, -1).contains(projected_pixel(x + dx, y))
        assert_presented_pixel(projected_pixel(-2.0), (255, 0, 0))
        assert not notifications
        click(projected_pixel(-2.0))
        assert viewer.state.selection.objects == (left,) and [item.node for item in tree.selectedItems()] == [left]
        assert_presented_pixel(projected_pixel(-2.0), (255, 255, 0))
        assert notifications == [(left.guid,)]
        assert selection_scene.to_jsonstring() == original_json
        notifications.clear()

        viewer._attach_core_scene(Scene())
        assert viewer.state.selection.objects == () and tree.topLevelItemCount() == 0
        assert notifications == [()] and selection_scene.to_jsonstring() == original_json

        # A thin footprint can fill the Top view even when the box extends
        # in front of the orthographic camera position.
        depth_scene = Scene()
        placement = depth_scene.add_group("Placement", transformation=Translation.from_vector([3, -2, 0]))
        box = depth_scene.add(Box(1, 1, 10), parent=placement, surfacecolor=Color.blue())
        depth_scene.add(Point(80, 50, 10), show=False)
        viewer._attach_core_scene(depth_scene)
        viewport.rendermode = "lighted"
        assert viewer.state.get("renderer.rendermode") == "lighted"
        top.trigger()
        assert top.isChecked() and not perspective.isChecked()
        assert viewport.view == "top" and camera.projection(viewport.width(), viewport.height())[3, 2] == 0.0
        (action,) = viewer.ui.menubar._command_actions["viewer.zoom_extents"]
        action.trigger()
        assert tuple(camera.target) == pytest.approx((3, -2, 0))
        assert camera.distance == pytest.approx(0.55 * max(1, viewport.width() / viewport.height()))
        front, back = Point(3, -2, 5), Point(3, -2, -5)
        front_before, back_before = viewport.project_point(front), viewport.project_point(back)
        assert front_before is not None and back_before is not None and front_before.depth < back_before.depth
        wheel(0, 240)
        front_after = viewport.project_point(front)
        assert front_after is not None and front_after.depth == pytest.approx(front_before.depth)
        front_pixel = QPoint(round(front_after.x), round(front_after.y))
        assert_presented_pixel(front_pixel, (0, 0, 255))
        click(front_pixel)
        assert viewer.state.selection.objects == (box,) and [item.node for item in tree.selectedItems()] == [box]
        assert_presented_pixel(front_pixel, (255, 255, 0))

        report_path.write_text(json.dumps({"status": "passed", "platform": viewer.app.platformName(), "gl_version": gl_version, "images": str(images)}))
    finally:
        viewport.close()
        window.close()


def _run_desktop_example(report_path: Path) -> None:
    import runpy
    from traceback import print_exc
    from unittest.mock import patch

    from PySide6.QtCore import QPoint
    from PySide6.QtCore import Qt
    from PySide6.QtCore import QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QFileDialog
    from PySide6.QtWidgets import QMessageBox

    from compas.geometry import Point
    from compas.geometry import Translation
    from compas_viewer import Viewer
    from compas_viewer.config import Config

    config = Config()
    config.window.width = 1000
    config.window.height = 680
    viewer = Viewer(config, _standalone_viewport=True)
    window = viewer.ui.window.widget
    viewport = viewer._drawing_widget
    sidebar = viewer.ui.sidebar
    settings = viewer.ui.settings
    actions = viewer.ui.menubar._command_actions
    errors = []

    def verify():
        try:
            assert QTest.qWaitForWindowExposed(window, 3000)
            if not viewport.isValid():
                report_path.write_text(json.dumps({"status": "unavailable", "platform": viewer.app.platformName()}))
                return
            assert viewer.ui.toolbar.widget.isVisible()
            assert sidebar.data_panel is not None and sidebar.annotation_panel.tree.topLevelItemCount() == 1
            assert [sidebar.widget.tabText(index) for index in range(sidebar.widget.count())] == ["Scene", "Data", "Annotations"]
            assert settings.tabs is not None
            assert [settings.tabs.tabText(index) for index in range(settings.tabs.count())] == ["Camera", "Display", "Grid and Units"]
            settings.show("Display")
            assert settings.tabs.tabText(settings.tabs.currentIndex()) == "Display"
            settings.display_setting.renderer.rendermode = "lighted"
            assert viewer.state.get("renderer.rendermode") == "lighted"
            settings.display_setting.renderer.rendermode = "shaded"
            settings.widget.hide()

            scene = viewer.scene
            horizontal = next(obj for obj in scene.objects if obj.name == "Horizontal")
            label = next(iter(scene.annotations))
            sidebar.set_current_tab("Annotations")
            sidebar.annotation_panel.tree.topLevelItem(0).setSelected(True)
            display = viewer._scene_display
            (annotation_drawing,) = viewport._world_annotations[display._source]
            assert viewer.state.annotation_selection.objects == (label,) and annotation_drawing.is_selected
            sidebar.set_current_tab("Scene")

            def pick(point, expected):
                location = viewport.project_point(point)
                assert location is not None
                pixel = QPoint(round(location.x), round(location.y))
                QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=pixel)
                assert viewer.state.selection.objects == (expected,)
                assert [row.node for row in sidebar.sceneform.widget.selectedItems()] == [expected]

            pick(Point(2, 0, 0.5), horizontal)
            transform = Translation.from_vector((1, 0, 0))
            viewer.transform_objects((horizontal,), transform)
            assert horizontal.transformation == transform
            actions["viewer.undo"][0].trigger()
            assert horizontal.transformation is None
            pick(Point(2, 0, 0.5), horizontal)

            directory = report_path.parent / "Cross.scene"
            image = report_path.parent / "Cross.png"
            with patch.object(QMessageBox, "warning", side_effect=AssertionError), patch.object(QFileDialog, "getSaveFileName", return_value=(str(directory), "")):
                actions["viewer.save_scene"][0].trigger()
            with patch.object(QFileDialog, "getSaveFileName", return_value=(str(image), "")):
                actions["viewer.capture_view"][0].trigger()
            assert image.is_file()
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(directory / "scene.json"), "")):
                actions["viewer.load_scene"][0].trigger()
            reopened = viewer.scene
            assert reopened is not scene and reopened.guid == scene.guid
            restored = reopened.object(horizontal.guid)
            assert restored.item.guid == horizontal.item.guid and restored.parent.guid == horizontal.parent.guid
            assert reopened.annotation(label.guid).item.guid == label.item.guid
            pick(Point(2, 0, 0.5), restored)
            actions["viewer.delete_selected"][0].trigger()
            assert horizontal.guid not in reopened.object_store and not viewer.state.selection.guids
            report_path.write_text(json.dumps({"status": "passed", "platform": viewer.app.platformName(), "scale": viewport.devicePixelRatioF()}))
        except Exception as error:
            errors.append(error)
            print_exc()
        finally:
            viewer.app.quit()

    QTimer.singleShot(0, verify)
    runpy.run_path(str(Path(__file__).resolve().parents[1] / "docs/examples/scene/groups.py"), run_name="__main__")
    if errors:
        raise errors[0]


def _check_native(tmp_path: Path, *probe: str) -> None:
    report_path = tmp_path / "viewport-in-viewer.json"
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), str(report_path), *probe], cwd=tmp_path, capture_output=True, text=True, timeout=30, check=False)
    report = json.loads(report_path.read_text()) if report_path.exists() else {}
    output = result.stdout + result.stderr
    if report.get("status") == "unavailable" or (not report and "no qt platform plugin could be initialized" in output.lower()):
        pytest.skip(f"A native Qt/OpenGL context is unavailable: {report or output.strip()}")
    assert result.returncode == 0, output
    assert report.get("status") == "passed", report
    print(report)


def test_real_viewer_picks_transforms_undoes_and_switches_core_scenes(tmp_path):
    _check_native(tmp_path)


def test_grouped_desktop_example_authors_and_reopens_scene(tmp_path):
    _check_native(tmp_path, "desktop-example")


if __name__ == "__main__":
    if sys.argv[2:] == ["desktop-example"]:
        _run_desktop_example(Path(sys.argv[1]))
    else:
        _run_native(Path(sys.argv[1]))
