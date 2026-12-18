import json
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any
from typing import Literal
from typing import cast

import numpy as np
from numpy import array
from numpy import unique
from numpy.linalg import norm
from numpy.typing import NDArray
from PySide6.QtCore import QEvent
from PySide6.QtCore import Qt
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtGui import QMouseEvent
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication
from PySide6.QtWidgets import QDialog
from PySide6.QtWidgets import QDialogButtonBox
from PySide6.QtWidgets import QFileDialog
from PySide6.QtWidgets import QInputDialog
from PySide6.QtWidgets import QListWidget
from PySide6.QtWidgets import QMessageBox
from PySide6.QtWidgets import QVBoxLayout

from compas.colors import Color
from compas.data import json_dump
from compas.data import json_load
from compas.datastructures import Datastructure
from compas.geometry import Box
from compas.geometry import Capsule
from compas.geometry import Circle
from compas.geometry import Cone
from compas.geometry import Cylinder
from compas.geometry import Ellipse
from compas.geometry import Frame
from compas.geometry import Geometry
from compas.geometry import Line
from compas.geometry import Plane
from compas.geometry import Point
from compas.geometry import Polygon
from compas.geometry import PolygonalSurface
from compas.geometry import Polyline
from compas.geometry import Sphere
from compas.geometry import Torus
from compas.geometry import Transformation
from compas.scene import Scene
from compas.scene import SceneItemNotBoundError
from compas.scene import SceneObject
from compas_viewer._scalar_measurement import ScalarMeasurementError
from compas_viewer._scalar_measurement import ScalarMeasurementKind
from compas_viewer._scalar_measurement import UnsupportedScalarMeasurementError
from compas_viewer._scene_document import SceneDocument
from compas_viewer.scene._viewport_scene import _apply_viewport_defaults
from compas_viewer.scene._viewport_scene import _ViewportScene
from compas_viewer.scene._viewport_scene import _ViewportSceneDecoder
from compas_viewer.selection import _window_instance_colors

if TYPE_CHECKING:
    from collections.abc import Iterable

    from PySide6.QtWidgets import QWidget

    from compas.data import Data
    from compas_viewer import Viewer
    from compas_viewer.components.viewersettings import SettingsSection
    from compas_viewer.renderer import Renderer
    from compas_viewer.scene import ViewerScene
    from compas_viewer.scene.sceneobject import ViewerSceneObject


class Command:
    """Bind user-facing metadata and input shortcuts to a viewer callback.

    Parameters
    ----------
    title
        Label shown for the command in the user interface.
    callback
        Function invoked with the active viewer followed by command arguments.
    description
        Optional longer explanation of the command.
    icon
        Optional icon identifier or path.
    keybinding
        Optional keyboard shortcut.
    mousebinding
        Optional mouse shortcut.
    wheelbinding
        Optional wheel shortcut.
    gesturebinding
        Optional gesture shortcut.

    """

    # we should rename the module to "commands.py"

    @property
    def viewer(self) -> "Viewer":
        from compas_viewer import Viewer

        return Viewer()

    def __init__(
        self,
        *,
        title: str,
        callback: Callable[..., object],
        description: str | None = None,
        icon: str | None = None,
        keybinding: str | None = None,
        mousebinding: str | None = None,
        wheelbinding: str | None = None,
        gesturebinding: str | None = None,
    ) -> None:
        self.title = title
        self.callback = callback
        self.description = description
        self.icon = icon
        self.keybinding = keybinding
        self.mousebinding = mousebinding
        self.wheelbinding = wheelbinding
        self.gesturebinding = gesturebinding

    def __call__(self, *args: Any, **kwargs: Any) -> object:
        return self.callback(self.viewer, *args, **kwargs)


# =============================================================================
# Add geometry
# =============================================================================


def create_geometry(kind: str) -> Geometry:
    """Create default geometry for an Add-menu entry.

    Parameters
    ----------
    kind
        Registered geometry preset name.

    Returns
    -------
    Geometry
        Newly constructed COMPAS geometry.

    Raises
    ------
    ValueError
        If the geometry preset is unknown.

    """
    factories: dict[str, Callable[[], Geometry]] = {
        "point": lambda: Point(0, 0, 0),
        "line": lambda: Line((-1, 0, 0), (1, 0, 0)),
        "frame": Frame.worldXY,
        "plane": Plane.worldXY,
        "polyline": lambda: Polyline([(-1, 0, 0), (0, 1, 0), (1, 0, 0)]),
        "polygon": lambda: Polygon([(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)]),
        "circle": lambda: Circle(1.0),
        "ellipse": lambda: Ellipse(1.5, 0.75),
        "quad_surface": lambda: PolygonalSurface([(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)], [[0, 1, 2, 3]]),
        "saddle_surface": lambda: PolygonalSurface(
            [(-1, -1, 0), (0, -1, -0.5), (1, -1, 0), (-1, 0, 0.5), (0, 0, 0), (1, 0, 0.5), (-1, 1, 0), (0, 1, -0.5), (1, 1, 0)],
            [[0, 1, 4, 3], [1, 2, 5, 4], [3, 4, 7, 6], [4, 5, 8, 7]],
        ),
        "box": lambda: Box(1.0),
        "sphere": lambda: Sphere(0.5),
        "cylinder": lambda: Cylinder(0.5, 1.0),
        "cone": lambda: Cone(0.5, 1.0),
        "capsule": lambda: Capsule(0.35, 1.0),
        "torus": lambda: Torus(1.0, 0.25),
    }
    try:
        return factories[kind]()
    except KeyError as error:
        raise ValueError(f"Unknown geometry preset: {kind!r}.") from error


def add_geometry(viewer: "Viewer", kind: str, name: str | None = None) -> SceneObject:
    """Add default geometry to the scene from a named preset.

    Parameters
    ----------
    viewer
        Viewer receiving the new geometry.
    kind
        Registered geometry preset name.
    name
        Optional scene-object name.

    Returns
    -------
    SceneObject
        Scene object created for the geometry.

    """
    geometry = create_geometry(kind)
    display = getattr(viewer, "_scene_display", None)
    name = name or kind.replace("_", " ").title()
    if display is not None:
        sceneobject = _add_core_viewport_item(viewer, geometry, name=name)
    else:
        sceneobject = viewer.scene.add(geometry, name=name)
    if display is not None:
        viewer.refresh_hierarchy()
    viewer.state.selection.replace((sceneobject,))
    if viewer.running:
        zoom_selected(viewer)
    return sceneobject


add_geometry_cmd = Command(title="Add Geometry", callback=add_geometry)


def _add_core_viewport_item(viewer: "Viewer", item: Geometry | Datastructure, *, name: str | None = None) -> SceneObject:
    """Author opt-in Viewer creation defaults on the Core Scene object."""
    options: dict[str, object] = {"name": name}
    _apply_viewport_defaults(item, viewer._content_color, options)
    return viewer.scene.add(item, parent=None, **options)


# =============================================================================
# =============================================================================
# =============================================================================
# View
# =============================================================================
# =============================================================================
# =============================================================================


def toggle_toolbar(viewer: "Viewer") -> None:
    """Toggle the toolbar visibility.

    Parameters
    ----------
    viewer
        Viewer whose toolbar should be toggled.

    """
    viewer.state.toggle("ui.toolbar.show")


toggle_toolbar_cmd = Command(title="Toolbar", callback=toggle_toolbar)


def toggle_sidebar(viewer: "Viewer") -> None:
    """Toggle the sidebar visibility.

    Parameters
    ----------
    viewer
        Viewer whose sidebar should be toggled.

    """
    viewer.state.toggle("ui.sidebar.show")


toggle_sidebar_cmd = Command(title="Sidebar", callback=toggle_sidebar)


def toggle_sidedock(viewer: "Viewer") -> None:
    """Toggle the side-dock visibility.

    Parameters
    ----------
    viewer
        Viewer whose side dock should be toggled.

    """
    viewer.state.toggle("ui.sidedock.show")


toggle_sidedock_cmd = Command(title="Side Dock", callback=toggle_sidedock)


def toggle_statusbar(viewer: "Viewer") -> None:
    """Toggle the status-bar visibility.

    Parameters
    ----------
    viewer
        Viewer whose status bar should be toggled.

    """
    viewer.state.toggle("ui.statusbar.show")


toggle_statusbar_cmd = Command(title="Statusbar", callback=toggle_statusbar)


def change_appearance(viewer: "Viewer", appearance: Literal["system", "light", "dark"]) -> None:
    """Set the application appearance.

    Parameters
    ----------
    viewer
        Viewer whose application palette should be updated.
    appearance
        Requested system, light, or dark appearance.

    """
    viewer.set_appearance(appearance)


change_appearance_cmd = Command(title="Set Appearance", callback=change_appearance)


def open_url(viewer: "Viewer", url: str) -> bool:
    """Open a URL using the system handler.

    Parameters
    ----------
    viewer
        Active viewer. The argument is accepted for command consistency.
    url
        URL to open.

    Returns
    -------
    bool
        Whether Qt accepted the request.

    """
    del viewer
    return QDesktopServices.openUrl(QUrl(url))


open_url_cmd = Command(title="Open URL", callback=open_url)


def change_rendermode(viewer: "Viewer", mode: Literal["shaded", "ghosted", "lighted", "wireframe", "pygfx", "realistic"]) -> None:
    """Set the renderer display mode.

    Parameters
    ----------
    viewer
        Viewer to update.
    mode
        Render mode to activate.

    """
    if (viewport := getattr(viewer, "_slice_viewport", None)) is not None:
        viewport.rendermode = mode
        return
    viewer.renderer.rendermode = mode
    viewer.renderer.update()


change_rendermode_cmd = Command(title="Set View3D Render Mode", callback=change_rendermode)


def change_view(viewer: "Viewer", mode: Literal["perspective", "top", "front", "right", "ortho"]) -> None:
    """Set the active camera view.

    Parameters
    ----------
    viewer
        Viewer to update.
    mode
        Camera view to activate.

    """
    if getattr(viewer, "_slice_viewport", None) is not None:
        viewer.state.set("renderer.view", mode)
        return
    viewer.renderer.view = mode
    viewer.renderer.update()


change_view_cmd = Command(title="Set View3D View", callback=change_view)


def show_viewer_settings(viewer: "Viewer", section: "SettingsSection | None" = None) -> None:
    """Refresh and open the reusable Viewer Settings window.

    Parameters
    ----------
    viewer
        Viewer whose settings should be shown.
    section
        `"Camera"`, `"Display"`, or `"Grid and Units"` to focus. `None`
        opens the window without changing its current scroll position.

    Raises
    ------
    ValueError
        If `section` is unsupported or absent from the Viewer's setup-time
        settings composition.

    """
    viewer.ui.settings.show(section)


show_viewer_settings_cmd = Command(title="Viewer Settings", callback=show_viewer_settings)


def camera_settings(viewer: "Viewer") -> None:
    """Refresh Viewer Settings and open it at the Camera section.

    Parameters
    ----------
    viewer
        Viewer whose Camera settings should be focused.

    Raises
    ------
    ValueError
        If the Viewer's setup-time settings composition omits Camera.

    """
    show_viewer_settings(viewer, "Camera")


camera_settings_cmd = Command(title="Camera Settings", callback=camera_settings)


def capture_view(viewer: "Viewer") -> None:
    """Save the current framebuffer to an image selected by the user.

    Parameters
    ----------
    viewer
        Viewer to capture.

    """
    filepath, _ = QFileDialog.getSaveFileName(parent=viewer.ui.window.widget, caption="Save Image", filter="Images (*.png *.jpg)")
    if not filepath:
        return

    if (viewport := getattr(viewer, "_slice_viewport", None)) is not None:
        if not viewport.grabFramebuffer().save(filepath):
            raise RuntimeError(f"Could not save rendered image to {filepath}.")
    else:
        viewer.save_image(Path(filepath))


capture_view_cmd = Command(title="Capture View", callback=capture_view)


# -----------------------------------------------------------------------------
# Events (Temp)
# -----------------------------------------------------------------------------


def pan_view(viewer: "Viewer", event: QMouseEvent) -> None:
    """Pan the camera in response to a mouse event.

    Parameters
    ----------
    viewer
        Viewer whose camera should be panned.
    event
        Mouse event controlling the pan gesture.

    """
    etype = event.type()

    if etype == QEvent.Type.MouseButtonPress:
        QApplication.setOverrideCursor(Qt.CursorShape.OpenHandCursor)

    elif etype == QEvent.Type.MouseMove:
        if not viewer.mouse.has_dragged():
            return
        dx = viewer.mouse.dx()
        dy = viewer.mouse.dy()
        viewer.renderer.camera.pan(dx, dy)

    elif etype == QEvent.Type.MouseButtonRelease:
        QApplication.restoreOverrideCursor()

    viewer.renderer.update()


pan_view_cmd = Command(title="Pan View", callback=pan_view, mousebinding="RIGHT + SHIFT")


def rotate_view(viewer: "Viewer", event: QMouseEvent) -> None:
    """Rotate the camera in response to a mouse event.

    Parameters
    ----------
    viewer
        Viewer whose camera should be rotated.
    event
        Mouse event controlling the rotation gesture.

    """
    etype = event.type()

    if etype == QEvent.Type.MouseButtonPress:
        QApplication.setOverrideCursor(Qt.CursorShape.SizeAllCursor)

    elif etype == QEvent.Type.MouseMove:
        if not viewer.mouse.has_dragged():
            return
        dx = viewer.mouse.dx()
        dy = viewer.mouse.dy()
        viewer.renderer.camera.rotate(dx, dy)

    elif etype == QEvent.Type.MouseButtonRelease:
        QApplication.restoreOverrideCursor()

    viewer.renderer.update()


rotate_view_cmd = Command(title="Rotate View", callback=rotate_view, mousebinding="RIGHT")


def zoom_selected(viewer: "Viewer") -> None:
    """Frame the selected objects.

    Parameters
    ----------
    viewer
        Viewer whose camera should be updated.

    """
    if (display := getattr(viewer, "_scene_display", None)) is not None:
        display.zoom_selected(viewer.state.selection.guids)
        return
    scene = cast("ViewerScene", viewer.scene)
    objects = [scene.render_object(obj) for obj in viewer.state.selection]
    _zoom_objects(viewer, objects)


def _zoom_objects(viewer: "Viewer", objects: list["ViewerSceneObject"]) -> bool:
    """Frame the bounding boxes of a collection of scene objects."""
    selected_objs = [obj for obj in objects if obj.show]
    extents = []

    for obj in selected_objs:
        if obj.bounding_box is not None:
            obj._update_bounding_box()
            extents.append(obj.bounding_box)

    extents = array([obj.bounding_box for obj in selected_objs if obj.bounding_box is not None])

    if len(extents) == 0:
        return False

    extents = extents.reshape(-1, 3)
    max_corner = extents.max(axis=0)
    min_corner = extents.min(axis=0)
    extent = float(norm(max_corner - min_corner))
    if extent > 0:
        viewer.renderer.camera.scale = extent / 10  # 10 is a tuned framing factor.
    elif viewer.renderer.camera.scale <= 0:
        viewer.renderer.camera.scale = 1.0
    center = (max_corner + min_corner) / 2
    distance = max(extent, 1)

    viewer.renderer.camera.target = cast(list[float], center)
    direction = viewer.renderer.camera.target - viewer.renderer.camera.position
    vec = direction / direction.length
    viewer.renderer.camera.position = cast(list[float], viewer.renderer.camera.target - vec * distance)

    viewer.renderer.update()
    return True


zoom_selected_cmd = Command(title="Zoom Selected", callback=zoom_selected, keybinding="F")


def zoom_extents(viewer: "Viewer") -> None:
    """Frame all visible objects in the scene.

    Parameters
    ----------
    viewer
        Viewer whose visible scene extents should be framed.

    """
    if (viewport := getattr(viewer, "_slice_viewport", None)) is not None:
        viewport.zoom_extents()
        return
    scene = cast("ViewerScene", viewer.scene)
    objects = [scene.render_object(obj) for obj in scene.objects]
    _zoom_objects(viewer, objects)


zoom_extents_cmd = Command(title="Zoom Extents", callback=zoom_extents, keybinding="H")


def isolate_selected(viewer: "Viewer") -> None:
    """Show selected objects and their ancestors, hide all others, and frame them.

    Parameters
    ----------
    viewer
        Viewer containing the selection to isolate.

    """
    objects = viewer.scene.objects
    selected = list(viewer.state.selection.objects)
    if not selected:
        return

    visible = set(selected)
    for obj in selected:
        parent = obj.parent
        while parent is not None and not getattr(parent, "is_root", False):
            visible.add(parent)
            parent = parent.parent

    if _apply_visibility(viewer, {obj: obj in visible for obj in objects}):
        zoom_selected(viewer)


isolate_selected_cmd = Command(title="Isolate Selected", callback=isolate_selected)


def show_all(viewer: "Viewer") -> None:
    """Show every object in the scene.

    Parameters
    ----------
    viewer
        Viewer whose scene objects should be made visible.

    """
    _apply_visibility(viewer, {obj: True for obj in viewer.scene.objects})


def _apply_visibility(viewer: "Viewer", visibility: dict[SceneObject, bool]) -> bool:
    """Apply a visibility command while preserving the Scene on a missing binding."""
    previous = {obj: obj.show for obj in visibility}
    for obj, show in visibility.items():
        obj.show = show
    if getattr(viewer, "_scene_display", None) is not None:
        try:
            viewer.refresh_appearance()
        except SceneItemNotBoundError as error:
            for obj, show in previous.items():
                obj.show = show
            QMessageBox.warning(viewer.ui.window.widget, "Could Not Show Objects", str(error))
            return False
    else:
        viewer.ui.sidebar.update()
        viewer.renderer.update()
    return True


show_all_cmd = Command(title="Show All", callback=show_all)


def toggle_grid(viewer: "Viewer") -> None:
    """Toggle display of the ground grid.

    Parameters
    ----------
    viewer
        Viewer whose grid visibility should be toggled.

    """
    viewer.state.toggle("renderer.show_grid")


toggle_grid_cmd = Command(title="Grid", callback=toggle_grid)


def zoom_view(viewer: "Viewer", event: QWheelEvent) -> None:
    """Zoom the camera in response to a wheel event.

    Parameters
    ----------
    viewer
        Viewer whose camera should be zoomed.
    event
        Wheel event determining the zoom amount.

    """
    degrees = event.angleDelta().y() / 8
    steps = degrees / 15
    viewer.renderer.camera.zoom(steps)
    viewer.renderer.update()


zoom_view_cmd = Command(title="Zoom View", callback=zoom_view, wheelbinding="")


# =============================================================================
# =============================================================================
# =============================================================================
# Select
# =============================================================================
# =============================================================================
# =============================================================================


def select_all(viewer: "Viewer") -> None:
    """Select every visible scene object.

    Parameters
    ----------
    viewer
        Viewer containing the objects to select.

    """
    viewer.state.selection.add(*(obj for obj in viewer.scene.objects if obj.show))


select_all_cmd = Command(title="Select All", callback=select_all)


def invert_selection(viewer: "Viewer") -> None:
    """Invert the selection state of every visible scene object.

    Parameters
    ----------
    viewer
        Viewer containing the objects whose selection should be inverted.

    """
    selection = viewer.state.selection
    objects = [obj for obj in selection if not obj.show]
    objects.extend(obj for obj in viewer.scene.objects if obj.show and obj not in selection)
    selection.replace(objects)


invert_selection_cmd = Command(title="Select Inverted", callback=invert_selection)


def deselect_all(viewer: "Viewer") -> None:
    """Clear both Viewer selections.

    Parameters
    ----------
    viewer
        Viewer whose spatial and annotation selections should be cleared.

    """
    viewer.state.selection.clear()
    viewer.state.annotation_selection.clear()


deselect_all_cmd = Command(title="Deselect All", callback=deselect_all, keybinding="Escape")


def _select_matching(viewer: "Viewer", predicate: Callable[[SceneObject], bool]) -> None:
    """Replace the selection with objects matching a predicate."""
    viewer.state.selection.replace(obj for obj in viewer.scene.objects if predicate(obj))


def select_by_type(viewer: "Viewer", type_name: str | type | None = None) -> None:
    """Select objects by scene-object or underlying item type.

    Parameters
    ----------
    viewer
        Viewer containing the objects to filter.
    type_name
        Type or case-insensitive class name. A chooser is shown when omitted.

    """
    objects = viewer.scene.objects
    if type_name is None:
        names = sorted({type(obj).__name__ for obj in objects} | {type(obj.item).__name__ for obj in objects if getattr(obj, "item", None) is not None})
        if not names:
            return
        type_name, accepted = QInputDialog.getItem(viewer.ui.window.widget, "Select by Type", "Object type", names, editable=False)
        if not accepted or type_name is None:
            return

    if isinstance(type_name, type):

        def predicate(obj: SceneObject) -> bool:
            return isinstance(obj, type_name) or isinstance(getattr(obj, "item", None), type_name)

    else:
        normalized = type_name.casefold()

        def predicate(obj: SceneObject) -> bool:
            return type(obj).__name__.casefold() == normalized or type(getattr(obj, "item", None)).__name__.casefold() == normalized

    _select_matching(viewer, predicate)


select_by_type_cmd = Command(title="Select by Type...", callback=select_by_type)


def select_by_name(viewer: "Viewer", name: str | None = None) -> None:
    """Select objects whose names contain a case-insensitive search term.

    Parameters
    ----------
    viewer
        Viewer containing the objects to filter.
    name
        Name fragment. A text prompt is shown when omitted.

    """
    if name is None:
        name, accepted = QInputDialog.getText(viewer.ui.window.widget, "Select by Name", "Name contains")
        if not accepted or name is None:
            return
    normalized = name.casefold()
    _select_matching(viewer, lambda obj: normalized in str(getattr(obj, "name", "")).casefold())


select_by_name_cmd = Command(title="Select by Name...", callback=select_by_name)


def select_by_color(viewer: "Viewer", color: Color | str | None = None) -> None:
    """Select objects using any matching display color.

    Parameters
    ----------
    viewer
        Viewer containing the objects to filter.
    color
        COMPAS color or hexadecimal color string. A prompt is shown when omitted.

    """
    if color is None:
        value, accepted = QInputDialog.getText(viewer.ui.window.widget, "Select by Color", "Hex color", text="#ffffff")
        if not accepted:
            return
        color = value
    target = Color.from_hex(color) if isinstance(color, str) else color
    if target is None:
        return

    def matches(obj: SceneObject) -> bool:
        for name in ("color", "pointcolor", "linecolor", "facecolor", "surfacecolor"):
            value = getattr(obj, name, None)
            if isinstance(value, Color) and value.rgba == target.rgba:
                return True
        return False

    _select_matching(viewer, matches)


select_by_color_cmd = Command(title="Select by Color...", callback=select_by_color)


# -----------------------------------------------------------------------------
# Events (Temp)
# -----------------------------------------------------------------------------


def select_object(viewer: "Viewer", event: QMouseEvent) -> None:
    """Select the scene object under the mouse pointer.

    Parameters
    ----------
    viewer
        Viewer containing the object to select.
    event
        Mouse event identifying the screen position.

    """
    _select_at_pointer(viewer, event, additive=False)


def _select_at_pointer(viewer: "Viewer", event: QMouseEvent, *, additive: bool) -> None:
    display = getattr(viewer, "_scene_display", None)
    if display is not None:
        if event.type() != QEvent.Type.MouseButtonRelease:
            return
        position = event.position().toPoint()
        selected_obj = display.pick(position.x(), position.y())
    else:
        if event.type() != QEvent.Type.MouseButtonPress:
            return
        x = viewer.mouse.last_pos.x()
        y = viewer.mouse.last_pos.y()
        instance_color = cast("Renderer", viewer.renderer).read_instance_color((x, y, x, y))
        selected_obj = _object_from_instance_colors(viewer, instance_color)

    if additive:
        if selected_obj is not None:
            viewer.state.selection.add(selected_obj)
    elif selected_obj is None:
        viewer.state.selection.clear()
        viewer.state.annotation_selection.clear()
    else:
        viewer.state.selection.replace((selected_obj,))


select_object_cmd = Command(title="Select Object", callback=select_object, mousebinding="LEFT")


def _object_from_instance_colors(viewer: "Viewer", pixels: NDArray[np.uint8]) -> SceneObject | None:
    """Resolve the most frequently sampled registered instance color."""
    colors, counts = unique(pixels, axis=0, return_counts=True)
    registered = cast("ViewerScene", viewer.scene).instance_colors
    candidates = [(int(count), registered.get((int(color[0]), int(color[1]), int(color[2])))) for color, count in zip(colors, counts, strict=True)]
    return max((candidate for candidate in candidates if candidate[1] is not None), default=(0, None), key=lambda candidate: candidate[0])[1]


def select_multiple(viewer: "Viewer", event: QMouseEvent) -> None:
    """Add the scene object under the pointer to the selection.

    Parameters
    ----------
    viewer
        Viewer containing the object to select.
    event
        Mouse event identifying the screen position.

    """
    _select_at_pointer(viewer, event, additive=True)


select_multiple_cmd = Command(title="Add to Selection", callback=select_multiple, mousebinding="LEFT + CTRL")


def select_window(viewer: "Viewer", event: QMouseEvent) -> None:
    """Update a directional rectangular selection gesture.

    Left-to-right windows select only objects whose visible rendered footprint
    is fully contained. Right-to-left windows select every intersected object.

    Parameters
    ----------
    viewer
        Viewer containing the objects to select.
    event
        Mouse event controlling the selection rectangle.

    """
    etype = event.type()

    if etype == QEvent.Type.MouseButtonPress:
        viewer.mouse.window_start_point = event.pos()

    elif etype == QEvent.Type.MouseMove:
        viewer.mouse.is_tracing_a_window = True  # this results in the drawing of the selection window
        if not viewer.mouse.window_start_point:
            viewer.mouse.window_start_point = event.pos()
        viewer.renderer.update()

    elif etype == QEvent.Type.MouseButtonRelease:
        viewer.mouse.is_tracing_a_window = False  # this stops the drawing of the selection window
        viewer.mouse.window_end_point = event.pos()

        start = viewer.mouse.window_start_point
        end = viewer.mouse.window_end_point
        assert start is not None and end is not None

        # ignore small windows
        if abs(start.x() - end.x()) * abs(start.y() - end.y()) <= 4:
            viewer.renderer.update()
            return

        box = (start.x(), start.y(), end.x(), end.y())
        fully_contained = end.x() >= start.x()
        if fully_contained:
            instance_color, all_instance_colors = cast("Renderer", viewer.renderer).read_instance_colors([box, (0, 0, viewer.renderer.width(), viewer.renderer.height())])
        else:
            instance_color = cast("Renderer", viewer.renderer).read_instance_color(box)
            all_instance_colors = None
        registered = cast("ViewerScene", viewer.scene).instance_colors
        selected_colors = _window_instance_colors(registered, instance_color, all_instance_colors)
        selected = [obj for color, obj in registered.items() if color in selected_colors]
        if not viewer.state.selection.replace(selected):
            viewer.renderer.update()


select_window_cmd = Command(title="Select Box", callback=select_window, mousebinding="LEFT + SHIFT")


def deselect_object(viewer: "Viewer", event: QMouseEvent) -> None:
    """Deselect the scene object under the mouse pointer.

    Parameters
    ----------
    viewer
        Viewer containing the object to deselect.
    event
        Mouse event identifying the screen position.

    """
    etype = event.type()

    if etype == QEvent.Type.MouseButtonPress:
        x = viewer.mouse.last_pos.x()
        y = viewer.mouse.last_pos.y()
        instance_color = cast("Renderer", viewer.renderer).read_instance_color((x, y, x, y))
        selected_obj = _object_from_instance_colors(viewer, instance_color)
        if selected_obj:
            viewer.state.selection.remove(selected_obj)


deselect_object_cmd = Command(title="Deselect Object", callback=deselect_object, mousebinding="LEFT")


def deselect_window() -> None:
    """Provide a placeholder for rectangular deselection."""
    pass


# =============================================================================
# =============================================================================
# =============================================================================
# Selections
# =============================================================================
# =============================================================================
# =============================================================================


def modify_selected(viewer: "Viewer") -> bool:
    """Edit parameters of the data object behind one selected scene object.

    Parameters
    ----------
    viewer
        Viewer containing the selected object.

    Returns
    -------
    bool
        ``True`` if parameter changes were applied; otherwise ``False``.

    """
    from compas_viewer.components import ParameterForm
    from compas_viewer.scene import modify_object_parameters

    selected = list(viewer.state.selection.objects)
    parent = viewer.ui.window.widget
    if len(selected) != 1:
        QMessageBox.information(parent, "Modify Parameters", "Select exactly one object to modify.")
        return False

    sceneobject = selected[0]
    data = sceneobject.item
    if data is None:
        QMessageBox.information(parent, "Modify Parameters", "The selected scene object has no underlying data object.")
        return False

    dialog = ParameterForm(data, title=f"Modify {sceneobject.name}", parent=parent)
    if dialog.exec() != dialog.DialogCode.Accepted:
        return False

    values = dialog.values()
    if not values:
        QMessageBox.information(parent, "Modify Parameters", "This object has no editable scalar parameters.")
        return False

    try:
        modify_object_parameters(data, values)
    except Exception as error:
        QMessageBox.critical(parent, "Could Not Modify Object", str(error))
        return False

    if getattr(viewer, "_scene_display", None) is not None:
        viewer.refresh_geometry((sceneobject,))
        return True
    cast("ViewerScene", viewer.scene).render_object(sceneobject).refresh_data()
    if viewer.running:
        cast("Renderer", viewer.renderer).rebuild_buffers()
        viewer.renderer.update()
    viewer.ui.sidebar.update()
    return True


modify_selected_cmd = Command(title="Modify Parameters...", callback=modify_selected)


# =============================================================================


def transform_selected(viewer: "Viewer", transformation: Transformation, space: Literal["world"] = "world") -> None:
    """Transform the current object selection through the Viewer transaction.

    Parameters
    ----------
    viewer
        Viewer containing the selected objects.
    transformation
        World-space transformation delta.
    space
        Transformation space. Only `"world"` is supported.

    """
    viewer.transform_objects(viewer.state.selection.objects, transformation, space=space)


transform_selected_cmd = Command(title="Transform Selected", callback=transform_selected)


def undo(viewer: "Viewer") -> bool:
    """Undo the most recent reversible Viewer transaction.

    Parameters
    ----------
    viewer
        Viewer whose transaction history should move backward.

    Returns
    -------
    bool
        Whether a transaction was undone.

    """
    return viewer.undo()


undo_cmd = Command(title="Undo", callback=undo)


def redo(viewer: "Viewer") -> bool:
    """Redo the most recently undone Viewer transaction.

    Parameters
    ----------
    viewer
        Viewer whose transaction history should move forward.

    Returns
    -------
    bool
        Whether a transaction was redone.

    """
    return viewer.redo()


redo_cmd = Command(title="Redo", callback=redo)


# =============================================================================


def delete_selected(viewer: "Viewer", *, source: Literal["direct", "context", "menu"] = "direct") -> None:
    """Remove the selection owned by the current interaction context.

    Parameters
    ----------
    viewer
        Viewer containing the spatial and annotation selections.
    source
        Use focused-widget ownership for `"context"`. Direct and menu
        invocations use the active sidebar tab.

    """
    if getattr(viewer, "_viewing_revision", False):
        return
    sidebar = getattr(getattr(viewer, "ui", None), "sidebar", None)
    if sidebar is None or not hasattr(sidebar, "deletion_domain"):
        domain = "spatial"
    else:
        domain = sidebar.deletion_domain(use_focus=source == "context")

    core_display = getattr(viewer, "_scene_display", None) is not None
    if domain == "annotations":
        entries = tuple(viewer.state.annotation_selection.objects)
        scene = viewer.scene
        for annotation in entries:
            scene.remove_annotation(annotation)
        if core_display and entries and (not isinstance(scene, _ViewportScene) or not viewer.running):
            viewer.state.annotation_selection.clear()
            viewer.refresh_annotations()
        return
    if domain != "spatial":
        return

    selected = viewer.state.selection.objects
    if not selected:
        return
    if core_display:
        scene = viewer.scene
        for obj in selected:
            if obj.scene is scene:
                scene.remove(obj)
        viewer.refresh_hierarchy()
        return

    scene = cast("ViewerScene", viewer.scene)
    renderer = viewer.renderer if viewer.running else None
    if renderer is not None:
        renderer.makeCurrent()
    try:
        for obj in selected:
            if obj in scene.objects:
                scene._remove(obj, rebuild_buffers=False, cleanup_selection=False, context_is_current=renderer is not None)
    finally:
        if renderer is not None:
            renderer.doneCurrent()
    if viewer.running:
        cast("Renderer", viewer.renderer).rebuild_buffers()
        scene._refresh_data_domain()
    viewer.state.selection.clear()


delete_selected_cmd = Command(title="Delete Selected", callback=delete_selected, keybinding="Delete")


# =============================================================================
# =============================================================================
# =============================================================================
# Scene
# =============================================================================
# =============================================================================
# =============================================================================


def clear_scene(viewer: "Viewer") -> None:
    """Remove every object from the scene and refresh the viewer.

    Parameters
    ----------
    viewer
        Viewer whose scene should be cleared.

    """
    viewer.scene.clear()
    if getattr(viewer, "_scene_display", None) is not None:
        viewer.cancel_measurement()
        viewer.state.annotation_selection.clear()
        viewer.refresh_hierarchy()


clear_scene_cmd = Command(title="Clear Scene", callback=clear_scene)


def load_from_file(viewer: "Viewer", filepath: str | Path, *, items: "Iterable[Data]" = ()) -> bool:
    """Load a scene or geometries from a JSON file.

    Parameters
    ----------
    viewer
        The viewer instance.
    filepath
        Path to the JSON file containing the scene. The opt-in viewport can
        open `scene.json` in a `.scene` directory with GUID-addressed data.
    items
        Independently loaded data referenced by a standalone Scene file.

    Returns
    -------
    bool
        `True` if supported data was loaded; otherwise `False`.

    """
    try:
        path = Path(filepath)
        core_display = getattr(viewer, "_scene_display", None) is not None
        if core_display:
            if path.name == "scene.json" and path.parent.suffix == ".scene":
                document = SceneDocument.open(path.resolve(), decoder=_ViewportSceneDecoder)
                viewer._attach_core_scene(document.draft, document=document)
                return True

            with path.open(encoding="utf-8") as stream:
                obj = json.load(stream, cls=_ViewportSceneDecoder)
        else:
            obj = json_load(path)

        if isinstance(obj, Scene):
            obj.bind_many(items)
            if core_display:
                for entry in obj.annotations:
                    if entry.show:
                        obj.item(entry.item_guid, object_guid=entry.guid)
                viewer.scene = obj
            else:
                clear_scene(viewer)
                viewer.scene = obj
                cast("Renderer", viewer.renderer).rebuild_buffers()
                viewer.renderer.update()
                viewer.ui.sidebar.update()
        elif isinstance(obj, (Geometry, Datastructure, list)):
            if getattr(viewer, "_viewing_revision", False):
                raise ValueError("Switch to Working Draft before importing geometry.")
            values = obj if isinstance(obj, list) else [obj]
            changed = False
            try:
                for item in values:
                    if isinstance(item, (Geometry, Datastructure)):
                        if core_display:
                            _add_core_viewport_item(viewer, item)
                        else:
                            viewer.scene.add(item)
                        changed = True
            finally:
                if core_display and changed:
                    viewer.refresh_hierarchy()
        else:
            raise ValueError(f"Unsupported object type: {type(obj)}")

        return True
    except Exception as error:
        print(f"Error loading: {error}")
        return False


def load_scene(viewer: "Viewer") -> None:
    """Load a scene or geometry from a user-selected JSON file.

    Parameters
    ----------
    viewer
        Viewer into which the selected file should be loaded.

    """
    filepath, _ = QFileDialog.getOpenFileName(parent=viewer.ui.window.widget, filter="JSON files (*.json)")
    if not filepath:
        return

    load_from_file(viewer, Path(filepath))


load_scene_cmd = Command(title="Load Scene", callback=load_scene)


def add_scene_revision(viewer: "Viewer") -> None:
    """Capture a revision of the working draft in the active document."""
    document = viewer._scene_document
    if document is None or viewer._viewing_revision:
        return
    try:
        document.add_revision()
    except Exception as error:
        QMessageBox.warning(viewer.ui.window.widget, "Add Revision", str(error))
    else:
        viewer.ui.statusbar.widget.showMessage("Revision added.", 3500)


add_scene_revision_cmd = Command(title="Add Revision", callback=add_scene_revision)


def _choose_scene_revision(parent: "QWidget", labels: tuple[str, ...], active_row: int) -> int | None:
    dialog = QDialog(parent)
    dialog.setWindowTitle("Revision History")
    layout = QVBoxLayout(dialog)
    entries = QListWidget(dialog)
    for row, label in enumerate(labels):
        entries.addItem(f"{label} (current)" if row == active_row else label)
    layout.addWidget(entries)

    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel, dialog)
    switch = buttons.addButton("Switch", QDialogButtonBox.ButtonRole.AcceptRole)
    switch.setDefault(True)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    entries.itemDoubleClicked.connect(lambda _: dialog.accept())
    layout.addWidget(buttons)
    dialog.resize(400, 300)
    entries.setCurrentRow(active_row)
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return entries.currentRow()
    finally:
        dialog.deleteLater()


def show_revision_history(viewer: "Viewer") -> None:
    """Browse revisions of the active Scene and return to the working draft."""
    document = viewer._scene_document
    if document is None:
        return
    parent = viewer.ui.window.widget
    try:
        revisions = document.revisions
        choices = (None, *revisions)
        labels = ("Working Draft", *(f"Revision {index}" for index in range(len(revisions) - 1, 0, -1)), "Baseline")
        row = _choose_scene_revision(parent, labels, choices.index(viewer._active_scene_revision))
        if row is not None:
            viewer._switch_scene_revision(choices[row], labels[row])
    except Exception as error:
        QMessageBox.warning(parent, "Revision History", str(error))


show_revision_history_cmd = Command(title="Revision History", callback=show_revision_history)


def return_to_working_draft(viewer: "Viewer") -> None:
    """Resume editing the working draft while browsing a revision."""
    try:
        viewer._switch_scene_revision(None)
    except Exception as error:
        QMessageBox.warning(viewer.ui.window.widget, "Return to Working Draft", str(error))


return_to_working_draft_cmd = Command(title="Return to Working Draft", callback=return_to_working_draft)


def save_scene(viewer: "Viewer") -> None:
    """Save the open Scene document or export a standalone Scene JSON file.

    Parameters
    ----------
    viewer
        Viewer whose scene should be saved.

    """
    if (scene_document := getattr(viewer, "_scene_document", None)) is not None:
        title = "Save Working Draft" if viewer._viewing_revision else "Save Scene"
        try:
            if scene_document.path is None:
                filepath, _ = QFileDialog.getSaveFileName(
                    parent=viewer.ui.window.widget, caption=title, filter="Scene documents (*.scene)", options=QFileDialog.Option.DontConfirmOverwrite
                )
                if not filepath:
                    return
                document = Path(filepath)
                if document.suffix != ".scene":
                    document = document.with_name(document.name + ".scene")
                scene_document.save(document.parent.resolve() / document.name)
            else:
                scene_document.save()
        except Exception as error:
            QMessageBox.warning(viewer.ui.window.widget, title, str(error))
        return

    filepath, _ = QFileDialog.getSaveFileName(parent=viewer.ui.window.widget, filter="JSON files (*.json)")
    if not filepath:
        return

    json_dump(viewer.scene, Path(filepath))


save_scene_cmd = Command(title="Save Scene", callback=save_scene)


# =============================================================================
# =============================================================================
# =============================================================================
# Measure
# =============================================================================
# =============================================================================
# =============================================================================


def inspect_distance(viewer: "Viewer") -> None:
    """Start a one-shot transient distance inspection.

    Parameters
    ----------
    viewer
        Viewer receiving the interaction.

    """
    viewer.start_distance_inspection()


inspect_distance_cmd = Command(title="Inspect Distance", callback=inspect_distance)


def inspect_selected_area(viewer: "Viewer") -> float | None:
    """Inspect the exact area of one selected spatial scene object.

    Parameters
    ----------
    viewer
        Viewer containing the selected object.

    Returns
    -------
    float | None
        World-space area, or `None` when inspection fails.

    """
    return _inspect_selected_scalar(viewer, "area")


inspect_selected_area_cmd = Command(title="Inspect Selected Area", callback=inspect_selected_area)


def inspect_selected_volume(viewer: "Viewer") -> float | None:
    """Inspect the exact volume of one selected spatial scene object.

    Parameters
    ----------
    viewer
        Viewer containing the selected object.

    Returns
    -------
    float | None
        World-space volume, or `None` when inspection fails.

    """
    return _inspect_selected_scalar(viewer, "volume")


inspect_selected_volume_cmd = Command(title="Inspect Selected Volume", callback=inspect_selected_volume)


def _inspect_selected_scalar(viewer: "Viewer", kind: ScalarMeasurementKind) -> float | None:
    """Inspect one scalar and own its result or error dialog."""
    parent = viewer.ui.window.widget
    label = kind.title()
    try:
        value = viewer.inspect_selected_area() if kind == "area" else viewer.inspect_selected_volume()
    except (ScalarMeasurementError, UnsupportedScalarMeasurementError) as error:
        QMessageBox.information(parent, f"Could Not Inspect {label}", str(error))
        return None
    except Exception as error:
        QMessageBox.critical(parent, f"Could Not Inspect {label}", str(error))
        return None

    precision = viewer.config.measurement.precision
    unit = viewer.config.measurement.unit
    suffix = f" {unit}{'²' if kind == 'area' else '³'}" if unit else ""
    QMessageBox.information(parent, f"Selected {label}", f"{label}: {value:.{precision}f}{suffix}")
    return value


def add_fixed_distance_dimension(viewer: "Viewer") -> None:
    """Start a one-shot fixed distance-dimension interaction.

    Parameters
    ----------
    viewer
        Viewer receiving the interaction.

    """
    viewer.start_distance_dimension("fixed")


add_fixed_distance_dimension_cmd = Command(title="Add Fixed Distance Dimension", callback=add_fixed_distance_dimension)


def add_associative_distance_dimension(viewer: "Viewer") -> None:
    """Start a one-shot associative distance-dimension interaction.

    Parameters
    ----------
    viewer
        Viewer receiving the interaction.

    """
    viewer.start_distance_dimension("associative")


add_associative_distance_dimension_cmd = Command(title="Add Associative Distance Dimension", callback=add_associative_distance_dimension)


def cancel_measurement(viewer: "Viewer") -> bool:
    """Cancel active or retained transient measurement state.

    Parameters
    ----------
    viewer
        Viewer whose measurement state should be cleared.

    Returns
    -------
    bool
        Whether measurement state was cleared.

    """
    return viewer.cancel_measurement()


cancel_measurement_cmd = Command(title="Cancel Measurement", callback=cancel_measurement)


# =============================================================================
# =============================================================================
# =============================================================================
# Data
# =============================================================================
# =============================================================================
# =============================================================================


def load_data() -> None:
    """Provide a placeholder for loading arbitrary viewer data."""
    pass


load_data_cmd = Command(title="Load Data", callback=lambda: print("load data"))


def builtin_commands() -> dict[str, Command]:
    """Return the built-in commands keyed by stable identifier.

    Returns
    -------
    dict[str, Command]
        Fresh command mapping for a viewer registry.

    """
    return {
        "viewer.add_associative_distance_dimension": add_associative_distance_dimension_cmd,
        "viewer.add_fixed_distance_dimension": add_fixed_distance_dimension_cmd,
        "viewer.add_geometry": add_geometry_cmd,
        "viewer.add_scene_revision": add_scene_revision_cmd,
        "viewer.camera_settings": camera_settings_cmd,
        "viewer.cancel_measurement": cancel_measurement_cmd,
        "viewer.capture_view": capture_view_cmd,
        "viewer.change_appearance": change_appearance_cmd,
        "viewer.change_rendermode": change_rendermode_cmd,
        "viewer.change_view": change_view_cmd,
        "viewer.clear_scene": clear_scene_cmd,
        "viewer.delete_selected": delete_selected_cmd,
        "viewer.deselect_all": deselect_all_cmd,
        "viewer.invert_selection": invert_selection_cmd,
        "viewer.inspect_distance": inspect_distance_cmd,
        "viewer.inspect_selected_area": inspect_selected_area_cmd,
        "viewer.inspect_selected_volume": inspect_selected_volume_cmd,
        "viewer.isolate_selected": isolate_selected_cmd,
        "viewer.load_scene": load_scene_cmd,
        "viewer.show_revision_history": show_revision_history_cmd,
        "viewer.modify_selected": modify_selected_cmd,
        "viewer.open_url": open_url_cmd,
        "viewer.pan_view": pan_view_cmd,
        "viewer.redo": redo_cmd,
        "viewer.return_to_working_draft": return_to_working_draft_cmd,
        "viewer.rotate_view": rotate_view_cmd,
        "viewer.save_scene": save_scene_cmd,
        "viewer.select_all": select_all_cmd,
        "viewer.select_by_color": select_by_color_cmd,
        "viewer.select_by_name": select_by_name_cmd,
        "viewer.select_by_type": select_by_type_cmd,
        "viewer.select_multiple": select_multiple_cmd,
        "viewer.select_object": select_object_cmd,
        "viewer.select_window": select_window_cmd,
        "viewer.show_all": show_all_cmd,
        "viewer.show_viewer_settings": show_viewer_settings_cmd,
        "viewer.toggle_grid": toggle_grid_cmd,
        "viewer.toggle_sidebar": toggle_sidebar_cmd,
        "viewer.toggle_sidedock": toggle_sidedock_cmd,
        "viewer.toggle_statusbar": toggle_statusbar_cmd,
        "viewer.toggle_toolbar": toggle_toolbar_cmd,
        "viewer.transform_selected": transform_selected_cmd,
        "viewer.undo": undo_cmd,
        "viewer.zoom_extents": zoom_extents_cmd,
        "viewer.zoom_selected": zoom_selected_cmd,
        "viewer.zoom_view": zoom_view_cmd,
    }
