import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize(
    ("backend", "kind"),
    [("existing", "point"), ("replacement", "point"), ("existing", "graph"), ("replacement", "graph"), ("replacement", "linear"), ("replacement", "settings")],
)
def test_discrete_snapping_in_native_viewport(tmp_path, backend, kind):
    result = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), backend, kind],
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


def _run_native(backend, kind):
    from PySide6.QtCore import QEvent
    from PySide6.QtCore import QPointF
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtTest import QTest

    from compas.datastructures import Mesh
    from compas.geometry import Point
    from compas.geometry import Translation
    from compas.scene import ComponentAnchor
    from compas.scene import PointAnchor
    from compas.scene import Scene
    from compas_viewer import Viewer
    from compas_viewer.config import Config
    from compas_viewer.measurement import SNAP_RADIUS
    from compas_viewer.snapping import SnapKind

    config = Config()
    config.renderer.view = "top"
    config.renderer.show_grid = False
    config.ui.menubar.show = False
    config.ui.toolbar.show = False
    config.ui.sidebar.show = False
    config.ui.statusbar.show = False
    config.ui.sidedock.show = False
    viewer = Viewer(config, _standalone_viewport=backend == "replacement")
    widget = viewer._drawing_widget
    widget.setFixedSize(720, 540)
    window = viewer.ui.window.widget
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    viewer.running = True
    viewer.ui.init()
    viewer.app.processEvents()

    def attach(scene):
        if backend == "replacement":
            viewer._attach_core_scene(scene)
        else:
            viewer.scene = scene
            viewer.refresh_geometry()
        widget.camera.reset_position(view="top")
        widget.camera.distance = 5.0
        widget.grabFramebuffer()
        return viewer._document

    def project(point):
        projected = widget.project_point(point)
        assert projected is not None
        return projected.x, projected.y

    def hover(screen):
        if backend == "replacement":
            local = QPointF(*screen)
            event = QMouseEvent(QEvent.Type.MouseMove, local, widget.mapToGlobal(local), Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
            viewer.app.sendEvent(widget, event)
        else:
            viewer._update_measurement_hover(screen)
        return viewer.state.measurement.hover_snap

    def click(point):
        screen = project(point)
        if backend == "replacement":
            QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=QPointF(*screen).toPoint())
        else:
            viewer._accept_measurement_at(screen)

    try:
        if not widget.isValid():
            print(f"native OpenGL unavailable on {viewer.app.platformName()}")
            return

        if kind == "graph":
            _check_graph(viewer, attach, project, hover, click)
            return
        if kind == "linear":
            _check_linear_snaps(viewer, attach, project, hover, click)
            return
        if kind == "settings":
            _check_live_settings(viewer, attach, project, hover, click)
            return

        scene = Scene()
        start, end = Point(-1, -1, 0), Point(2, -1, 0)
        parent = scene.add_group(name="Translated", transformation=Translation.from_vector((1, 0, 0)))
        first = scene.add(Point(-2, -1, 0), parent=parent, show_points=True)
        last = scene.add(end, show_points=True)
        hidden = Point(0, 1, 0)
        scene.add(hidden, show_points=False)
        covered = Point(2, 1, 0)
        scene.add(covered, show_points=True)
        occluder = Mesh.from_vertices_and_faces([(1.6, 0.6, 1), (2.4, 0.6, 1), (2.4, 1.4, 1), (1.6, 1.4, 1)], [(0, 1, 2, 3)])
        scene.add(occluder, show_edges=False, show_vertices=False)
        document = attach(scene)
        state = viewer.state.measurement
        actions = viewer.ui.menubar._command_actions
        overlay = viewer.ui.viewport._overlay_canvas

        for count, mode in enumerate(("fixed", "associative"), start=1):
            (action,) = actions[f"viewer.add_{mode}_distance_dimension"]
            action.trigger()
            assert state.mode == mode
            x, y = project(start)
            snap = hover((x + SNAP_RADIUS - 1, y))
            assert snap is not None and snap.kind is SnapKind.POINT
            assert snap.object_guid == first.guid and snap.point == start and snap.component is None
            assert len(state.available_points) == 1
            assert hover((x + SNAP_RADIUS + 2, y)) is None
            assert len(state.available_points) == 1
            guide = overlay.grab().toImage()
            ratio = guide.devicePixelRatio()
            guide_color = guide.pixelColor(round(x * ratio), round((y - 5.0) * ratio))
            assert guide_color.alpha() > 0 and guide_color.blue() > guide_color.red()
            assert hover(project(covered)) is None
            click(hidden)
            assert state.first_snap is None and not state.available_points
            click(start)
            assert state.first_snap is not None and state.first_snap.point == start
            assert hover((1.0, 1.0)) is None and not state.available_points
            assert state.first_snap is not None
            click(end)
            assert len(document.annotations) == count
            assert not state.active and not state.available_points
            assert viewer.state.annotation_selection.objects == (document.annotations[-1],)

        fixed, associative = (entry.item for entry in document.annotations)
        for anchor, point in zip((fixed.start, fixed.end), (start, end), strict=True):
            assert isinstance(anchor, PointAnchor) and anchor.resolve() == point
        for anchor, target, point in zip((associative.start, associative.end), (first, last), (start, end), strict=True):
            assert isinstance(anchor, ComponentAnchor)
            assert anchor.object_guid == target.guid and anchor.component_type == "point" and anchor.component is None
            assert anchor.resolve(document) == point
        move = Translation.from_vector((0.5, 0, 0))
        viewer.transform_objects((document.object(first.guid),), move)
        assert associative.start.resolve(document) == start.transformed(move)
        assert fixed.start.resolve() == start
    finally:
        window.close()


def _check_graph(viewer, attach, project, hover, click):
    from compas.datastructures import Graph
    from compas.datastructures import Mesh
    from compas.geometry import Point
    from compas.geometry import Translation
    from compas.scene import ComponentAnchor
    from compas.scene import PointAnchor
    from compas.scene import Scene
    from compas_viewer.snapping import SnapKind

    scene = Scene()
    nodes = Graph()
    start, end, unstable = Point(-3, -1.5, 1), Point(-1, -1.5, 0), Point(1.2, -1.5, 0)
    covered = Point(2.8, 0, 0)
    end_key = ("row", (1, "end"))
    for key, point in (("back", Point(start.x, start.y, 0)), ("start", start), (end_key, end), (object(), unstable), ("covered", covered)):
        nodes.add_node(key, x=point.x, y=point.y, z=point.z)
    target = scene.add(nodes, show_edges=False)
    occluder = Mesh.from_vertices_and_faces([(2.4, -0.4, 1), (3.2, -0.4, 1), (3.2, 0.4, 1), (2.4, 0.4, 1)], [(0, 1, 2, 3)])
    scene.add(occluder, show_edges=False, show_vertices=False)

    edges = Graph()
    edge_start, edge_end, isolated = Point(-3, 1.5, 0), Point(0, 1.5, 0), Point(2.5, 1.5, 0)
    for key, point in enumerate((edge_start, edge_end, isolated)):
        edges.add_node(key, x=point.x, y=point.y, z=point.z)
    edges.add_edge(0, 1)
    scene.add(edges, show_nodes=False)

    hidden = Point(-2.5, 0, 0)
    nodraw = Graph()
    nodraw.add_node(0, x=hidden.x, y=hidden.y, z=hidden.z)
    scene.add(nodraw, show_nodes=False, show_edges=False)
    hidden_parent = scene.add_group(name="Hidden", show=False)
    ancestor_hidden = Point(0, 0, 0)
    hidden_nodes = Graph()
    hidden_nodes.add_node(0, x=ancestor_hidden.x, y=ancestor_hidden.y, z=ancestor_hidden.z)
    scene.add(hidden_nodes, parent=hidden_parent)

    document = attach(scene)
    state = viewer.state.measurement
    viewer.start_distance_inspection()
    snap = hover(project(start))
    assert snap is not None and snap.kind is SnapKind.NODE and snap.component == "start"
    assert snap.object_guid == target.guid and snap.point == start
    assert len(state.available_points) == 5
    assert hover(project(covered)) is None

    snap = hover(project(edge_start))
    assert snap is not None and snap.kind is SnapKind.NODE and snap.component == 0
    assert len(state.available_points) == 3
    assert hover(project(Point(-1.5, 1.5, 0))) is None
    assert len(state.available_points) == 3
    for point in (isolated, hidden, ancestor_hidden):
        assert hover(project(point)) is None and not state.available_points

    viewer.start_distance_dimension("fixed")
    click(unstable)
    assert state.first_snap is not None and state.first_snap.point == unstable
    click(end)
    (fixed_entry,) = document.annotations
    fixed = fixed_entry.item
    assert isinstance(fixed.start, PointAnchor) and fixed.start.resolve() == unstable
    assert isinstance(fixed.end, PointAnchor) and fixed.end.resolve() == end

    viewer.start_distance_dimension("associative")
    snap = hover(project(unstable))
    assert snap is not None and not snap.supports_association
    click(unstable)
    assert state.first_snap is None and state.rejection == snap.association_error
    assert document.annotations == (fixed_entry,)
    click(start)
    click(end)
    fixed_entry, associative_entry = document.annotations
    assert not state.active and viewer.state.annotation_selection.objects == (associative_entry,)
    associative = associative_entry.item
    for anchor, key, point in zip((associative.start, associative.end), ("start", end_key), (start, end), strict=True):
        assert isinstance(anchor, ComponentAnchor)
        assert anchor.object_guid == target.guid and anchor.component_type == "node" and anchor.component == key
        assert anchor.resolve(document) == point

    move = Translation.from_vector((0.5, 0, 0))
    viewer.transform_objects((document.object(target.guid),), move)
    assert associative.end.resolve(document) == end.transformed(move)
    assert fixed.end.resolve() == end
    nodes.delete_node(end_key)
    assert associative.end.resolve(document) is None
    assert fixed.end.resolve() == end


def _check_linear_snaps(viewer, attach, project, hover, click):
    from math import dist

    from PySide6.QtCore import QPointF

    from compas.datastructures import Mesh
    from compas.geometry import Line
    from compas.geometry import Point
    from compas.geometry import Polyline
    from compas.geometry import Translation
    from compas.scene import ComponentAnchor
    from compas.scene import PointAnchor
    from compas.scene import Scene
    from compas_viewer.snapping import SnapKind

    scene = Scene()
    offset = Translation.from_vector((0, -1.5, 0))
    group = scene.add_group(name="Line placement", transformation=offset)
    line = Line((-3, 0, -1), (1, 0, 1))
    line_entry = scene.add(line, parent=group, show_points=False)
    start, end = (point.transformed(offset) for point in line)
    midpoint = line.midpoint.transformed(offset)
    polyline = Polyline([(0, 0.5, 0), (1.5, 1.6, 0.25), (3, 0.5, 0)])
    polyline_entry = scene.add(polyline, show_points=False)
    bend, covered = polyline[1], polyline[2]
    empty_vertex = Point(-3, 1, 0)
    scene.add(Polyline([empty_vertex]), show_points=False)
    occluder = Mesh.from_vertices_and_faces([(2.5, 0, 1), (3.5, 0, 1), (3.5, 1, 1), (2.5, 1, 1)], [(0, 1, 2, 3)])
    scene.add(occluder, show_edges=False, show_vertices=False)
    attach(scene)
    display = viewer._scene_display
    widget = viewer._drawing_widget
    assert display is not None
    click(midpoint)
    assert viewer.state.selection.objects == (line_entry,)
    assert display.pick(*QPointF(*project(bend)).toPoint().toTuple()) is polyline_entry
    manager = widget._buffers[display._source]
    colors = display._pick_colors.copy()

    state = viewer.state.measurement
    viewer.start_distance_inspection()
    for index, point in enumerate((start, end)):
        snap = hover(project(point))
        assert snap is not None and snap.kind is SnapKind.LINE_ENDPOINT and snap.component == index and snap.point == point
        assert len(state.available_points) == 2
    assert hover(project(midpoint)) is None and len(state.available_points) == 2
    assert hover(project(covered)) is None
    assert hover(project(empty_vertex)) is None and not state.available_points
    snap = hover(project(bend))
    assert snap is not None and snap.kind is SnapKind.POLYLINE_VERTEX and snap.point == bend
    assert len(state.available_points) == 3

    def toggle(target, label, checked):
        viewer.state.selection.replace((target,))
        panel = viewer.ui.sidebar.object_setting
        control = next(child for child in panel.children if getattr(child, "label", None) is not None and child.label.text() == label)
        control.checkbox.setChecked(checked)

    toggle(polyline_entry, "Show lines", False)
    assert state.hover_snap is None and not state.available_points
    assert hover(project(bend)) is None
    toggle(polyline_entry, "Show points", True)
    assert hover(project(bend)).point == bend
    toggle(polyline_entry, "Show lines", True)
    toggle(polyline_entry, "Show points", False)
    toggle(group, "Show", False)
    assert hover(project(start)) is None
    toggle(group, "Show", True)
    assert hover(project(start)).point == start
    assert widget._buffers[display._source] is manager and display._pick_colors == colors

    viewer.start_distance_dimension("fixed")
    click(start)
    click(bend)
    fixed = scene.annotations[0].item
    assert isinstance(fixed.start, PointAnchor) and fixed.start.resolve() == start
    assert isinstance(fixed.end, PointAnchor) and fixed.end.resolve() == bend

    viewer.start_distance_dimension("associative")
    click(bend)
    assert state.first_snap is None and state.rejection is not None and "stable key" in state.rejection
    assert len(scene.annotations) == 1
    click(start)
    click(end)
    assert not state.active and len(scene.annotations) == 2
    associative = scene.annotations[1].item
    for parameter, anchor, point in zip((0, 1), (associative.start, associative.end), (start, end), strict=True):
        assert isinstance(anchor, ComponentAnchor) and anchor.object_guid == line_entry.guid
        assert anchor.component_type == "line" and anchor.parameter == parameter and anchor.resolve(scene) == point
        restored = ComponentAnchor.from_jsonstring(anchor.to_jsonstring())
        assert restored == anchor and restored.resolve(scene) == point
    assert associative.distance(scene) == pytest.approx(dist(start, end))
    move = Translation.from_vector((0, 0, 0.5))
    viewer.transform_objects((group,), move)
    assert associative.start.resolve(scene) == start.transformed(move)
    assert fixed.start.resolve() == start
    assert viewer.undo() and associative.start.resolve(scene) == start


def _check_live_settings(viewer, attach, project, hover, click):
    from PySide6.QtCore import Qt

    from compas.colors import Color
    from compas.datastructures import Graph
    from compas.datastructures import Mesh
    from compas.geometry import Point
    from compas.geometry import Quaternion
    from compas.geometry import Sphere
    from compas.scene import Scene

    scene = Scene()
    start = Point(-3, -1.5, 0)
    group = scene.add_group(name="Points")
    entry = scene.add(start, parent=group, show_points=True)
    delayed = Point(3, -1.5, 0)
    delayed_group = scene.add_group(name="Initially hidden", show=False)
    delayed_entry = scene.add(delayed, parent=delayed_group, show_points=True)
    unsupported = scene.add_group(name="Unsupported geometry", show=False)
    withheld = scene.add(Point(0, 2, 0), parent=unsupported, show_points=True)
    scene.add(Quaternion(1, 0, 0, 0), parent=unsupported)

    nonspatial = Graph()
    nonspatial.add_node("without coordinates")
    scene.add(nonspatial, show_nodes=False, show_edges=False)

    graph = Graph()
    edge_start, isolated = Point(-3, 0.5, 0), Point(3, 0.5, 0)
    for key, point in enumerate((edge_start, Point(-0.5, 0.5, 0), isolated)):
        graph.add_node(key, x=point.x, y=point.y, z=point.z)
    graph.add_edge(0, 1)
    graph_entry = scene.add(graph, show_nodes=False)

    mesh = Mesh.from_vertices_and_faces([(-2, 1.8, 0), (-0.5, 1.8, 0), (-0.5, 2.8, 0), (-2, 2.8, 0)], [(0, 1, 2, 3)])
    mesh_entry = scene.add(mesh, show_vertices=False, show_edges=False)
    vertex = mesh.vertex_point(0)

    behind = Point(0, -1.5, 0)
    scene.add(behind, show_points=True)
    sphere = Sphere.from_point_and_radius(Point(0, -1.5, 1), 0.65)
    sphere_entry = scene.add(sphere, show_lines=False, show_surfaces=False, surfacecolor=Color.red())
    attach(scene)
    widget = viewer._drawing_widget
    display = viewer._scene_display
    assert display is not None
    panel = viewer.ui.sidebar.object_setting
    state = viewer.state.measurement

    def control(target, title):
        viewer.state.selection.replace((target,))
        return next(child for child in panel.children if getattr(child, "label", None) is not None and child.label.text() == title)

    def set_checked(target, title, checked):
        control(target, title).checkbox.setChecked(checked)

    widget.grabFramebuffer()
    point_drawing = display._drawings[entry.guid]
    pick_colors = display._pick_colors.copy()

    viewer.start_distance_dimension("fixed")
    click(start)
    first = state.first_snap
    assert first is not None and first.object_guid == entry.guid

    assert hover(project(isolated)) is None
    set_checked(graph_entry, "Show nodes", True)
    assert hover(project(isolated)).component == 2
    assert len(state.available_points) == 3
    assert display._drawings[entry.guid] is point_drawing and display._pick_colors == pick_colors
    manager = widget._buffers[display._source]
    set_checked(graph_entry, "Show nodes", False)
    assert state.hover_snap is None and not state.available_points and state.first_snap is first
    click(isolated)
    assert not scene.annotations and state.first_snap is first
    assert hover(project(edge_start)).component == 0
    set_checked(graph_entry, "Show edges", False)
    assert hover(project(edge_start)) is None and not state.available_points

    assert hover(project(start)).object_guid == entry.guid
    set_checked(group, "Show", False)
    assert state.hover_snap is None and state.first_snap is first
    assert hover(project(start)) is None
    set_checked(group, "Show", True)
    assert hover(project(start)).object_guid == entry.guid
    set_checked(entry, "Show points", False)
    assert hover(project(start)) is None
    set_checked(entry, "Show points", True)
    assert hover(project(start)).object_guid == entry.guid
    set_checked(entry, "Show", False)
    assert hover(project(start)) is None
    set_checked(entry, "Show", True)
    assert hover(project(start)).object_guid == entry.guid

    assert not mesh_entry.show_vertices and hover(project(vertex)).object_guid == mesh_entry.guid
    set_checked(mesh_entry, "Show faces", False)
    assert state._guide_object_guid is None and hover(project(vertex)) is None
    set_checked(mesh_entry, "Show faces", True)
    assert hover(project(vertex)).object_guid == mesh_entry.guid

    assert hover(project(behind)) is not None
    set_checked(sphere_entry, "Show surfaces", True)
    assert state.hover_snap is None and not state.available_points
    assert hover(project(behind)) is None
    opaque = widget.grabFramebuffer()
    control(sphere_entry, "Opacity").spinbox.setValue(0.4)
    assert sphere_entry.opacity == 0.4
    translucent = widget.grabFramebuffer()
    assert opaque != translucent
    assert hover(project(behind)) is None
    set_checked(sphere_entry, "Show surfaces", False)
    assert hover(project(behind)) is not None
    assert widget._buffers[display._source] is manager and display._pick_colors == pick_colors
    assert state.first_snap is first

    assert hover(project(delayed)) is None
    set_checked(delayed_group, "Show", True)
    assert hover(project(delayed)).object_guid == delayed_entry.guid
    assert all(display._pick_colors[color] == guid for color, guid in pick_colors.items())
    click(delayed)
    assert not state.active and len(scene.annotations) == 1
    assert scene.annotations[0].item.start.resolve() == start
    assert scene.annotations[0].item.end.resolve() == delayed

    toggle = control(unsupported, "Show")
    with pytest.raises(TypeError, match="cannot draw Quaternion"):
        toggle.on_state_changed(Qt.CheckState.Checked.value)
    assert not unsupported.show and not toggle.checkbox.isChecked()
    assert withheld.guid not in display._drawings


if __name__ == "__main__":
    _run_native(*sys.argv[1:])
