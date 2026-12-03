"""Primary Viewer application facade."""

import sys
from collections.abc import Callable
from collections.abc import Iterable
from io import BytesIO
from math import isfinite
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any
from typing import Literal
from typing import cast
from uuid import UUID

from PySide6.QtCore import QBuffer
from PySide6.QtCore import QByteArray
from PySide6.QtCore import QIODevice
from PySide6.QtCore import Qt
from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon
from PySide6.QtGui import QKeySequence
from PySide6.QtGui import QPalette
from PySide6.QtGui import QShortcut
from PySide6.QtGui import QSurfaceFormat
from PySide6.QtWidgets import QApplication

from compas.colors import Color
from compas.datastructures import Mesh
from compas.geometry import Transformation
from compas.scene import DistanceDimension
from compas.scene import Scene
from compas.scene import SceneAnnotation
from compas.scene import SceneObject
from compas_viewer import HERE
from compas_viewer._history import EditTransaction
from compas_viewer._history import MeshVertexTransaction
from compas_viewer._history import TransformTransaction
from compas_viewer._history import apply_mesh_vertex_state
from compas_viewer._history import copy_transformation
from compas_viewer._history import mesh_vertex_state
from compas_viewer._scalar_measurement import ScalarMeasurementError
from compas_viewer._scalar_measurement import ScalarMeasurementKind
from compas_viewer._scalar_measurement import measure_sceneobject_scalar
from compas_viewer._theme import application_palette
from compas_viewer._theme import application_stylesheet
from compas_viewer.animation import ANIMATION_PRESETS
from compas_viewer.animation import AnimationPreset
from compas_viewer.commandregistry import CommandRegistry
from compas_viewer.commands import Command
from compas_viewer.commands import builtin_commands
from compas_viewer.config import Appearance
from compas_viewer.config import Config
from compas_viewer.events import EventManager
from compas_viewer.measurement import SNAP_RADIUS
from compas_viewer.measurement import DistanceInspection
from compas_viewer.measurement import PersistentMeasurementMode
from compas_viewer.measurement import _draw_measurement_preview
from compas_viewer.measurement import _SnapGuideLayer
from compas_viewer.mouse import Mouse
from compas_viewer.overlays import Overlay
from compas_viewer.overlays import _OverlayContext
from compas_viewer.overlays import _OverlayLayer
from compas_viewer.plugins import ensure_scene_objects_registered
from compas_viewer.renderer import Renderer
from compas_viewer.renderer._viewport import SceneDisplay
from compas_viewer.renderer._viewport import Viewport
from compas_viewer.renderer._viewport import _viewport_surface_format
from compas_viewer.scene import ViewerScene
from compas_viewer.singleton import Singleton
from compas_viewer.snapping import SnapQuery
from compas_viewer.state import ViewerState
from compas_viewer.ui import UI
from compas_viewer.uidefinitions import UIItem
from compas_viewer.uidefinitions import _validate_settings_items
from compas_viewer.uidefinitions import _validate_sidebar_items
from compas_viewer.uidefinitions import default_menu_items
from compas_viewer.uidefinitions import default_settings_items
from compas_viewer.uidefinitions import default_sidebar_items
from compas_viewer.uidefinitions import default_toolbar_items

if TYPE_CHECKING:
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtGui import QPainter
    from PySide6.QtWidgets import QWidget

    from compas.typing import PointLike
    from compas_viewer.renderer.renderer import ViewMode


_CONTENT_PALETTE = {
    "light": {
        "viewport": "#FAFAFA",
        "surface": "#D8DEE4",
        "line": "#4B5563",
        "point": "#111827",
    },
    "dark": {
        "viewport": "#10161B",
        "surface": "#3A4650",
        "line": "#B8C2CC",
        "point": "#F2F6F8",
    },
}


class Viewer(Singleton):
    """Coordinate the application, scene, renderer, events, and user interface.

    Parameters
    ----------
    config
        Viewer configuration. A default configuration is created when omitted.
    sidebar_items
        Setup-time content-sidebar definitions. The iterable is shallow-copied
        before the interface is constructed. The built-in Scene, Data, and
        Annotations composition is used when omitted.
    settings_items
        Setup-time Viewer Settings definitions. The iterable is shallow-copied
        before the interface is constructed. The built-in Camera, Display, and
        Grid and Units composition is used when omitted.
    **kwargs
        Reserved keyword arguments for compatibility with viewer subclasses.

    Raises
    ------
    ValueError
        If a sidebar or settings definition has an unsupported item type, a
        required field is missing, or a settings item type is repeated.

    Notes
    -----
    `Viewer` is a process-local singleton. Sidebar and settings definitions are
    consumed only by the first `Viewer` construction in a process; later
    `Viewer(...)` calls return the cached instance and do not apply new
    composition arguments. Mutating `sidebar_items` or `settings_items` after
    construction does not recompose the existing Qt interface.

    """

    def __init__(
        self,
        config: Config | None = None,
        *,
        sidebar_items: Iterable[UIItem] | None = None,
        settings_items: Iterable[UIItem] | None = None,
        **kwargs: Any,
    ) -> None:
        """Initialize Viewer state and consume the setup-time UI composition."""
        ensure_scene_objects_registered()
        standalone_viewport = kwargs.get("_standalone_viewport", False)
        self._config = config if config is not None else Config()
        self._config.validate()
        self.sidebar_items: list[UIItem]
        if sidebar_items is not None:
            self.sidebar_items = list(sidebar_items)
        elif standalone_viewport:
            self.sidebar_items = [
                {"type": "SceneTree", "columns": [{"type": "label", "title": "Name", "text": lambda obj: obj.name}]},
                {"type": "ObjectSetting"},
            ]
        else:
            self.sidebar_items = default_sidebar_items()
        self.settings_items = list(settings_items) if settings_items is not None else ([] if standalone_viewport else default_settings_items())
        _validate_sidebar_items(self.sidebar_items)
        _validate_settings_items(self.settings_items)
        if standalone_viewport and QApplication.instance() is None:
            # Qt's window compositor must share textures with the core-profile viewport on macOS.
            QSurfaceFormat.setDefaultFormat(_viewport_surface_format())
        self.app = self.create_app()
        self.running = False
        self._scene: ViewerScene | None = None
        self._scene_document_path: Path | None = None
        self._scene_document_historical = False
        self._slice_viewport = Viewport(lighted=self.config.renderer.rendermode == "lighted") if standalone_viewport else None
        self._scene_display = SceneDisplay(self._slice_viewport, vectorsize=self.config.vectorsize) if self._slice_viewport is not None else None
        if self._scene_display is not None:
            self._scene_display.attach(Scene())
        self._overlay_layer = _OverlayLayer()
        self._snap_guide_layer = _SnapGuideLayer() if standalone_viewport else None
        self._undo_edits: list[EditTransaction] = []
        self._redo_edits: list[EditTransaction] = []

        self.state = ViewerState(
            self.config,
            lambda guid: self._document.object(guid),
            lambda guid: self._document.annotation(guid),
        )
        if self._slice_viewport is not None:
            self.state.set("renderer.view", self._slice_viewport.view)
        self.state.changed.connect(self._on_state_changed)
        self.commands = CommandRegistry(builtin_commands())
        if standalone_viewport:
            self.menu_items: list[UIItem] = [
                {
                    "title": "File",
                    "items": [
                        {"title": "Open Scene", "command": "viewer.load_scene"},
                        {"title": "Revision History", "command": "viewer.show_revision_history"},
                        {"title": "Open Previous Revision", "command": "viewer.open_previous_revision"},
                        {"title": "Restore Previous Revision", "command": "viewer.restore_previous_revision"},
                        {"title": "Save Scene", "command": "viewer.save_scene"},
                    ],
                },
                {"title": "Edit", "items": [{"title": "Undo", "command": "viewer.undo"}, {"title": "Redo", "command": "viewer.redo"}]},
                {
                    "title": "View",
                    "items": [
                        {
                            "title": "Set Current View",
                            "type": "group",
                            "items": [
                                {"title": mode.title(), "command": "viewer.change_view", "state": "renderer.view", "value": mode, "kwargs": {"mode": mode}}
                                for mode in ("perspective", "top")
                            ],
                        },
                        {"type": "separator"},
                        {"title": "Zoom Extents", "command": "viewer.zoom_extents"},
                    ],
                },
                {
                    "title": "Measure",
                    "items": [
                        {"title": "Inspect Distance", "command": "viewer.inspect_distance"},
                        {"title": "Add Fixed Distance Dimension", "command": "viewer.add_fixed_distance_dimension"},
                        {"title": "Add Associative Distance Dimension", "command": "viewer.add_associative_distance_dimension"},
                    ],
                },
            ]
            self.toolbar_items: list[UIItem] = []
        else:
            self.menu_items = default_menu_items()
            self.toolbar_items = default_toolbar_items()
        self.app.styleHints().colorSchemeChanged.connect(self._on_system_color_scheme_changed)
        self.set_appearance(self.config.ui.appearance)
        self.timer = QTimer()
        self.mouse = Mouse()

        self.eventmanager = EventManager()
        self.ui = UI(self._slice_viewport) if self._slice_viewport is not None else UI()
        if self._slice_viewport is not None:
            self._slice_viewport.mouse_released.connect(self._select_at_viewport_release)
            self._slice_viewport.mouse_moved.connect(self._hover_at_viewport_move)
            self._slice_viewport.selection_box_released.connect(self._select_viewport_box)
            self._slice_viewport.camera_changed.connect(self._clear_viewport_measurement_hover)
            for key, command in ((QKeySequence.StandardKey.Undo, "viewer.undo"), (QKeySequence.StandardKey.Redo, "viewer.redo")):
                shortcut = QShortcut(QKeySequence(key), self._slice_viewport)
                shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
                shortcut.activated.connect(self.commands[command])

    @property
    def config(self) -> Config:
        """Config: Startup configuration owned by this viewer.

        The nested configuration values may be adjusted during setup. Replacing
        the complete configuration of an existing viewer is unsupported.
        """
        return self._config

    @property
    def renderer(self) -> Renderer:
        """The renderer displayed by the main viewport."""
        return self.ui.viewport.renderer

    @property
    def scene(self) -> ViewerScene:
        """The active viewer scene, created lazily on first access."""
        if getattr(self, "_scene_display", None) is not None:
            raise RuntimeError("Use the standalone viewport's Core scene attachment.")
        if self._scene is None:
            self._scene = ViewerScene()
            self._scene.attach(self)
        return self._scene

    @scene.setter
    def scene(self, scene: Scene) -> None:
        """Replace the active scene from serialized COMPAS scene data."""
        if getattr(self, "_scene_display", None) is not None:
            raise RuntimeError("Use the standalone viewport's Core scene attachment.")
        self.cancel_measurement()
        if self._scene is not None:
            self._scene.clear(clear_scene=False, clear_context=True, context="Viewer", runtime=self._scene)
        if isinstance(scene, ViewerScene):
            self._scene = scene
        else:
            self._scene = ViewerScene.__from_data__(scene.__data__)
            self._scene.bind_many(scene.item_store.values())
        self._scene.attach(self)
        self._clear_edit_history()
        self.state.annotation_selection.clear()
        self.state.selection.clear()
        if self.running:
            self.renderer.makeCurrent()
            try:
                self._scene.prepare()
                for obj in self._scene.render_objects.values():
                    obj.init()
                for annotation in self._scene.annotation_render_objects.values():
                    annotation.init()
            finally:
                self.renderer.doneCurrent()
            if hasattr(self.ui.sidebar, "data_panel"):
                self.ui.sidebar.data_panel.update()

    @property
    def _document(self) -> Scene:
        display = getattr(self, "_scene_display", None)
        if display is not None and display.scene is not None:
            return display.scene
        return self.scene

    @property
    def _drawing_widget(self) -> "QWidget":
        viewport = getattr(self, "_slice_viewport", None)
        return viewport if viewport is not None else self.renderer

    def _attach_core_scene(self, scene: Scene, *, document_path: Path | None = None, historical: bool = False) -> None:
        """Switch the standalone viewport to a supplied Core Scene by identity."""
        display = self._scene_display
        if display is None:
            raise RuntimeError("Core scene attachment requires the standalone viewport.")
        display.attach(scene)
        self._scene_document_path = document_path
        self._scene_document_historical = historical
        self.cancel_measurement()
        self._clear_edit_history()
        self.state.annotation_selection.clear()
        self.state.selection.clear()
        self._sync_view()

    def _select_at_viewport_release(self, event: "QMouseEvent") -> None:
        if self.state.measurement.active:
            position = event.position()
            self._accept_measurement_at((position.x(), position.y()))
            return
        modifiers = event.modifiers()
        if modifiers == Qt.KeyboardModifier.NoModifier:
            self.commands["viewer.select_object"](event)
        elif modifiers == Qt.KeyboardModifier.ControlModifier:
            self.commands["viewer.select_multiple"](event)

    def _hover_at_viewport_move(self, event: "QMouseEvent") -> None:
        if self.state.measurement.active and event.buttons() in {Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton}:
            position = event.position()
            self._update_measurement_hover((position.x(), position.y()))

    def _clear_viewport_measurement_hover(self) -> None:
        self.state.measurement.update_hover(SnapQuery())

    def _select_viewport_box(self, start: "QPoint", end: "QPoint") -> None:
        display = self._scene_display
        if display is not None and not self.state.measurement.active:
            self.state.selection.replace(display.pick_box(start, end))

    @property
    def overlays(self) -> tuple[Overlay, ...]:
        """Transient screen overlays in their drawing order."""
        return tuple(self._overlay_layer)

    def add_overlay(self, overlay: Overlay) -> None:
        """Add a transient screen overlay.

        Overlays belong to the Viewer rather than the scene. They are not
        serialized, picked, or included in scene selection.

        Parameters
        ----------
        overlay
            Scale bar, categorical legend, or screen text to append to the
            drawing order.

        Raises
        ------
        TypeError
            If `overlay` is not an approved concrete overlay type.
        ValueError
            If the same overlay instance is already present.

        """
        self._overlay_layer.add(overlay)
        if self.running:
            self.ui.viewport.update_overlays()

    def remove_overlay(self, overlay: Overlay) -> bool:
        """Remove a transient screen overlay by identity.

        Parameters
        ----------
        overlay
            Overlay instance to remove.

        Returns
        -------
        bool
            Whether the overlay was present.

        """
        removed = self._overlay_layer.remove(overlay)
        if removed and self.running:
            self.ui.viewport.update_overlays()
        return removed

    def start_distance_inspection(self) -> None:
        """Start a one-shot transient distance inspection.

        The completed inspection remains Viewer-owned transient state until it
        is canceled, another measurement starts, or the scene is replaced.

        """
        self.state.measurement.start("inspection")

    def start_distance_dimension(self, mode: PersistentMeasurementMode = "fixed") -> None:
        """Start a one-shot persistent distance-dimension interaction.

        Parameters
        ----------
        mode
            Fixed or associative anchor acquisition. Associative acquisition
            never falls back to fixed point anchors.

        """
        self.state.measurement.start(mode)

    def cancel_measurement(self) -> bool:
        """Cancel active or retained transient measurement state.

        Returns
        -------
        bool
            Whether measurement state was cleared.

        """
        return self.state.measurement.cancel()

    def inspect_selected_area(self) -> float:
        """Return the exact world-space area of the selected scene object.

        The represented item's public `area` contract defines whether this is
        planar enclosed area or surface area. Render tessellations are never
        used as an approximation.

        Returns
        -------
        float
            Nonnegative finite world-space area.

        Raises
        ------
        ValueError
            If exactly one spatial scene object is not selected, or the item
            returns an invalid scalar.
        NotImplementedError
            If the item or its world transformation cannot provide an exact
            area.

        Notes
        -----
        Exceptions raised by an implemented item `area` operation propagate
        to the caller.

        """
        return self._inspect_selected_scalar("area")

    def inspect_selected_volume(self) -> float:
        """Return the exact world-space volume of the selected scene object.

        The represented item's public `volume` contract supplies the local
        scalar. Render tessellations are never used as an approximation.

        Returns
        -------
        float
            Nonnegative finite world-space volume.

        Raises
        ------
        ValueError
            If exactly one spatial scene object is not selected, or the item
            returns an invalid scalar.
        NotImplementedError
            If the item does not enclose a volume, or its world transformation
            cannot provide an exact volume.

        Notes
        -----
        Exceptions raised by an implemented item `volume` operation propagate
        to the caller.

        """
        return self._inspect_selected_scalar("volume")

    def _inspect_selected_scalar(self, kind: ScalarMeasurementKind) -> float:
        """Cancel distance state and inspect one selected object's scalar."""
        self.cancel_measurement()
        selected = self.state.selection.objects
        if len(selected) != 1:
            raise ScalarMeasurementError(f"Select exactly one scene object to inspect {kind}.")
        return measure_sceneobject_scalar(selected[0], kind)

    def _update_measurement_hover(self, screen_point: tuple[float, float]) -> None:
        """Update the active measurement's winner and point-snap palette."""
        display = getattr(self, "_scene_display", None)
        source = display if display is not None else self.renderer
        query = source.query_snap_context_at(screen_point, SNAP_RADIUS)
        self.state.measurement.update_hover(query)

    def _accept_measurement_at(self, screen_point: tuple[float, float]) -> None:
        """Accept the semantic snap at one screen position."""
        display = getattr(self, "_scene_display", None)
        source = display if display is not None else self.renderer
        query = source.query_snap_context_at(screen_point, SNAP_RADIUS)
        result = self.state.measurement.accept(
            query,
            unit=self.config.measurement.unit,
            precision=self.config.measurement.precision,
        )
        if result is None or isinstance(result, DistanceInspection):
            return
        if not isinstance(result, DistanceDimension):
            raise RuntimeError("Unexpected distance measurement result.")
        if self._effective_appearance() == "light":
            label_background = Color(250 / 255, 250 / 255, 250 / 255, 230 / 255)
        else:
            label_background = Color(16 / 255, 22 / 255, 27 / 255, 230 / 255)
        annotation = self._document.add_annotation(result, label_background=label_background, label_background_padding=2.0)
        if display is not None:
            display.add_annotation(annotation)
            self._sync_view()
        self.state.annotation_selection.replace((annotation,))

    def _has_overlay_content(self) -> bool:
        """Return whether the next display frame needs 2D overlay painting."""
        return bool(self._overlay_layer or self.state.measurement.has_transient_state)

    def _draw_overlays(self, renderer: Renderer | Viewport, painter: "QPainter") -> None:
        """Draw Viewer-owned overlays with the active display-frame painter."""
        width = renderer.width()
        height = renderer.height()
        measurement = self.state.measurement
        if (not self._overlay_layer and not measurement.has_transient_state) or width <= 0 or height <= 0:
            return
        if self._overlay_layer:
            context = _OverlayContext(
                width=width,
                height=height,
                camera_distance=renderer.camera.distance,
                field_of_view=renderer.camera.fov,
                perspective=renderer.view == "perspective",
                unit=self.config.measurement.unit,
                precision=self.config.measurement.precision,
            )
            self._overlay_layer.draw(painter, context)
        if measurement.has_transient_state:
            display = getattr(self, "_scene_display", None)
            guide_image = None
            if display is not None and self._snap_guide_layer is not None and (guid := measurement._guide_object_guid) is not None:
                positions = display.snap_guides(guid)
                guide_image = self._snap_guide_layer.image(positions, width, height, renderer.devicePixelRatioF())
            _draw_measurement_preview(
                painter,
                measurement,
                renderer.project_point,
                unit=self.config.measurement.unit,
                precision=self.config.measurement.precision,
                guide_image=guide_image,
            )

    def create_app(self) -> QApplication:
        """Return the configured Qt application, creating it if necessary.

        Returns
        -------
        QApplication
            Configured application instance.

        Raises
        ------
        RuntimeError
            If a non-GUI Qt core application already exists in the process.

        """
        instance = QApplication.instance()
        if instance is None:
            app = QApplication(sys.argv)
        elif isinstance(instance, QApplication):
            app = instance
        else:
            raise RuntimeError("COMPAS Viewer cannot start after a non-GUI Qt core application has been created.")
        app.setApplicationName(self.config.window.title)
        app.setApplicationDisplayName(self.config.window.title)
        app.setWindowIcon(QIcon(str(self._window_icon_path())))
        return app

    def _window_icon_path(self) -> Path:
        """Return the configured absolute icon path or the packaged default."""
        icon = self.config.window.icon
        if icon is None:
            return HERE / "assets" / "icons" / "compas_icon_white.png"
        return Path(icon)

    def register_command(self, identifier: str, command: Command, *, replace: bool = False) -> None:
        """Register a runtime command and activate its input bindings.

        Parameters
        ----------
        identifier
            Stable, namespaced command identifier.
        command
            Command contributed by the application or a plugin.
        replace
            Whether an existing registration may be replaced.

        """
        replacing = identifier in self.commands
        self.commands.register(identifier, command, replace=replace)
        if replacing:
            self.eventmanager.reload_bindings()
        else:
            self.eventmanager.register_command(command)

    def add_menu_item(self, menu: str, item: UIItem) -> None:
        """Contribute an item to a top-level runtime menu.

        Parameters
        ----------
        menu
            Title of the top-level menu. A new menu is created when necessary.
        item
            Menu item definition, normally referring to a registered command
            through its stable identifier.

        """
        for definition in self.menu_items:
            if definition.get("title") == menu:
                definition.setdefault("items", []).append(item)
                break
        else:
            self.menu_items.append({"title": menu, "items": [item]})
        self.ui.menubar.reload()

    def transform_objects(
        self,
        objects: Iterable[SceneObject],
        transformation: Transformation,
        *,
        space: Literal["world"] = "world",
    ) -> None:
        """Transform scene objects atomically and record one undo transaction.

        The transformation is a world-space delta applied to every object's
        world transformation before any object is mutated. New local
        transformations are derived from the corresponding pre-operation
        parent world transformations. An ancestor and its descendant cannot be
        transformed in the same request because their shared group semantics
        are ambiguous.

        Parameters
        ----------
        objects
            Stable objects from the current Viewer scene. Duplicate objects
            are transformed once in their first input position.
        transformation
            World-space transformation delta.
        space
            Transformation space. Only `"world"` is currently supported.

        Raises
        ------
        TypeError
            If `transformation` is not a COMPAS transformation or a target is
            not a scene object.
        ValueError
            If the space is unsupported, a target is not in the current scene,
            or the targets contain an ancestor and its descendant.

        """
        if not isinstance(transformation, Transformation):
            raise TypeError("Expected a COMPAS Transformation.")
        if space != "world":
            raise ValueError(f"Unsupported transformation space: {space!r}.")

        targets = self._sceneobjects(objects)
        if not targets or transformation == Transformation():
            return

        target_guids = {sceneobject.guid for sceneobject in targets}
        for sceneobject in targets:
            if any(ancestor.guid in target_guids for ancestor in sceneobject.ancestors):
                raise ValueError("Cannot transform an ancestor and its descendant in one operation.")

        before = tuple((sceneobject, copy_transformation(sceneobject.transformation)) for sceneobject in targets)
        after_states: list[tuple[SceneObject, Transformation | None]] = []
        for sceneobject in targets:
            world = sceneobject.worldtransformation.copy()
            parent = sceneobject.parent
            parent_world = parent.worldtransformation.copy() if parent is not None else Transformation()
            local = parent_world.inverse() * (transformation * world)
            after_states.append((sceneobject, local))
        self._record_edit(TransformTransaction(before=before, after=tuple(after_states)))

    def set_mesh_vertex_position(self, sceneobject: SceneObject, vertex: int, position: "PointLike") -> None:
        """Set a mesh vertex's local position and record one undo transaction.

        The edit affects every Scene object sharing the bound mesh. Viewer
        refreshes the mesh and associative annotations. Save publishes the
        current edit to a saved Scene document.

        Parameters
        ----------
        sceneobject
            Stable current Scene object bound to a mesh.
        vertex
            Key of an existing mesh vertex.
        position
            Three finite coordinates in the mesh's local space.

        Raises
        ------
        TypeError
            If the Scene object is not bound to a mesh.
        ValueError
            If the target is outside the active Scene or the position is invalid.
        KeyError
            If the vertex does not exist.

        """
        self._sceneobjects((sceneobject,))
        mesh = sceneobject.item
        if not isinstance(mesh, Mesh):
            raise TypeError("Expected a Scene object bound to a Mesh.")
        x, y, z = (float(value) for value in position)
        if not all(isfinite(value) for value in (x, y, z)):
            raise ValueError("Mesh vertex coordinates must be finite.")
        before = mesh_vertex_state(mesh, vertex)
        old_x, old_y, old_z = mesh.vertex_coordinates(vertex)
        after = (before[0] if x == old_x else x, before[1] if y == old_y else y, before[2] if z == old_z else z)
        if before != after:
            self._record_edit(MeshVertexTransaction(sceneobject, mesh, vertex, before, after))

    def refresh_geometry(self, objects: Iterable[SceneObject] | None = None) -> None:
        """Rebuild render geometry after topology or geometric data changes.

        Parameters
        ----------
        objects
            Changed objects from the current scene. `None` means all objects.
            Geometry buffers are combined, so the first version rebuilds the
            complete buffer set after validating this scope.

        """
        self._sceneobjects(objects)
        display = getattr(self, "_scene_display", None)
        if display is not None:
            display.attach(self._document)
            display.set_selected(self.state.selection.guids)
            self.state.measurement.update_hover(SnapQuery())
        elif self.running:
            self.renderer.rebuild_buffers()
        self._sync_view()

    def refresh_appearance(self, objects: Iterable[SceneObject] | None = None) -> None:
        """Refresh same-topology colors and display settings.

        Parameters
        ----------
        objects
            Changed objects from the current scene. `None` means all objects.

        """
        targets = self._sceneobjects(objects)
        if not self.running:
            return
        manager = self.renderer.buffer_manager
        for sceneobject in targets:
            render_object = self.scene.render_objects.get(sceneobject.guid)
            if render_object is None:
                continue
            manager.update_object_data(render_object)
            manager.update_object_settings(render_object)
        self._sync_view()

    def _refresh_core_object_setting(self, obj: SceneObject, attribute: str, *, settings_only: bool) -> None:
        display = self._scene_display
        assert display is not None
        if display.refresh_object_settings(obj, attribute, settings_only=settings_only):
            display.set_selected(self.state.selection.guids)
        # An edit can also change the visibility of another object's snap by
        # exposing it or occluding it. Keep the first accepted anchor.
        self.state.measurement.update_hover(SnapQuery())

    def refresh_transform(self, objects: Iterable[SceneObject] | None = None) -> None:
        """Refresh transforms after direct untracked scene-object mutation.

        Calling this operation invalidates Viewer undo and redo history.
        Use [`transform_objects`][compas_viewer.Viewer.transform_objects] when
        the change should be reversible.

        Parameters
        ----------
        objects
            Changed objects from the current scene. `None` means all objects.

        """
        targets = self._sceneobjects(objects)
        self._refresh_transform(targets, invalidate_history=True)

    def refresh_hierarchy(self) -> None:
        """Rebuild runtime hierarchy, picking, parent links, and buffers.

        Surviving selected objects retain their order. Hierarchy refreshes
        invalidate edit history because stored local transforms may
        no longer have the same parent meaning.

        """
        self._clear_edit_history()
        surviving = tuple(self.scene.object(guid) for guid in self.state.selection.guids if guid in self.scene.object_store)
        if self.running:
            self.renderer.rebuild_buffers()
        else:
            self.scene.prepare()
        if not self.state.selection.replace(surviving):
            self._sync_view()

    def refresh_annotations(self, entries: Iterable[SceneAnnotation] | None = None) -> None:
        """Refresh annotation graphics without rebuilding spatial buffers.

        Parameters
        ----------
        entries
            Changed annotation entries. `None` means all annotations.

        """
        targets = self._annotations(entries)
        if self.running:
            self.renderer.makeCurrent()
        try:
            for annotation in targets:
                render_object = self.scene.annotation_render_objects.get(annotation.guid)
                if render_object is None:
                    render_object = self.scene.annotation_render_object(annotation)
                if not self.running:
                    continue
                if not render_object._inited:
                    render_object.init()
                else:
                    render_object.update(update_data=True)
        finally:
            if self.running:
                self.renderer.doneCurrent()
        if self.running:
            self.renderer.update()

    def undo(self) -> bool:
        """Undo the most recent reversible Viewer edit.

        Returns
        -------
        bool
            `True` if a transaction was undone, otherwise `False`.

        """
        if not self._undo_edits:
            return False
        transaction = self._undo_edits[-1]
        self._apply_edit_transaction(transaction, forward=False)
        self._undo_edits.pop()
        self._redo_edits.append(transaction)
        return True

    def redo(self) -> bool:
        """Redo the most recently undone Viewer edit.

        Returns
        -------
        bool
            `True` if a transaction was redone, otherwise `False`.

        """
        if not self._redo_edits:
            return False
        transaction = self._redo_edits[-1]
        self._apply_edit_transaction(transaction, forward=True)
        self._redo_edits.pop()
        self._undo_edits.append(transaction)
        return True

    def _sceneobjects(self, objects: Iterable[SceneObject] | None) -> tuple[SceneObject, ...]:
        """Validate and de-duplicate current non-root scene objects."""
        scene = self._document
        candidates = scene.objects if objects is None else objects
        result: list[SceneObject] = []
        seen: set[UUID] = set()
        for sceneobject in candidates:
            if not isinstance(sceneobject, SceneObject):
                raise TypeError("Expected stable COMPAS SceneObject values.")
            if sceneobject.is_root:
                raise ValueError("The Viewer scene root cannot be refreshed or transformed.")
            try:
                current = scene.object(sceneobject.guid)
            except KeyError:
                raise ValueError("The scene object does not belong to the current Viewer scene.") from None
            if current is not sceneobject:
                raise ValueError("The scene object does not belong to the current Viewer scene.")
            if sceneobject.guid not in seen:
                result.append(sceneobject)
                seen.add(sceneobject.guid)
        return tuple(result)

    def _annotations(self, entries: Iterable[SceneAnnotation] | None) -> tuple[SceneAnnotation, ...]:
        """Validate and de-duplicate current annotation entries."""
        candidates = self.scene.annotations if entries is None else entries
        result: list[SceneAnnotation] = []
        seen: set[UUID] = set()
        for annotation in candidates:
            if not isinstance(annotation, SceneAnnotation):
                raise TypeError("Expected stable COMPAS SceneAnnotation values.")
            try:
                current = self.scene.annotation(annotation.guid)
            except KeyError:
                raise ValueError("The annotation does not belong to the current Viewer scene.") from None
            if current is not annotation:
                raise ValueError("The annotation does not belong to the current Viewer scene.")
            if annotation.guid not in seen:
                result.append(annotation)
                seen.add(annotation.guid)
        return tuple(result)

    def _record_edit(self, transaction: EditTransaction) -> None:
        self._apply_edit_transaction(transaction, forward=True)
        self._undo_edits.append(transaction)
        self._redo_edits.clear()

    def _apply_edit_transaction(self, transaction: EditTransaction, *, forward: bool) -> None:
        if isinstance(transaction, TransformTransaction):
            self._apply_transform_transaction(transaction, forward=forward)
        else:
            self._apply_mesh_vertex_transaction(transaction, forward=forward)

    def _apply_mesh_vertex_transaction(self, transaction: MeshVertexTransaction, *, forward: bool) -> None:
        target = transaction.sceneobject
        self._sceneobjects((target,))
        if target.item is not transaction.mesh:
            raise ValueError("The edited mesh is no longer bound to this Scene object.")
        mesh, vertex = transaction.mesh, transaction.vertex
        before, after = (transaction.before, transaction.after) if forward else (transaction.after, transaction.before)
        if mesh_vertex_state(mesh, vertex) != before:
            raise ValueError("The vertex coordinates changed outside Viewer edit history.")
        try:
            apply_mesh_vertex_state(mesh, vertex, after)
            self._refresh_mesh_vertex(target, mesh, vertex)
        except Exception:
            apply_mesh_vertex_state(mesh, vertex, before)
            try:
                self._refresh_mesh_vertex(target, mesh, vertex)
            except Exception:
                pass
            raise

    def _refresh_mesh_vertex(self, target: SceneObject, mesh: Mesh, vertex: int) -> None:
        display = getattr(self, "_scene_display", None)
        if display is None or not display.refresh_mesh_vertex(mesh, vertex):
            self.refresh_geometry((target,))
            return
        self.state.measurement.update_hover(SnapQuery())
        self._sync_view()

    def _apply_transform_transaction(self, transaction: TransformTransaction, *, forward: bool) -> None:
        """Apply one transform snapshot atomically and refresh it once."""
        states = transaction.after if forward else transaction.before
        originals = tuple((sceneobject, copy_transformation(sceneobject.transformation)) for sceneobject, _ in states)
        try:
            for sceneobject, transformation in states:
                sceneobject.transformation = copy_transformation(transformation)
            self._refresh_transform(tuple(sceneobject for sceneobject, _ in states), invalidate_history=False)
        except Exception:
            for sceneobject, transformation in originals:
                sceneobject.transformation = transformation
            try:
                self._refresh_transform(tuple(sceneobject for sceneobject, _ in originals), invalidate_history=False)
            except Exception:
                pass
            raise

    def _refresh_transform(self, targets: tuple[SceneObject, ...], *, invalidate_history: bool) -> None:
        """Refresh local transform buffers and descendant world bounds."""
        if invalidate_history:
            self._clear_edit_history()

        expanded: list[SceneObject] = []
        expanded_guids: set[UUID] = set()
        for sceneobject in targets:
            for affected in (sceneobject, *sceneobject.descendants):
                if affected.guid not in expanded_guids:
                    expanded.append(affected)
                    expanded_guids.add(affected.guid)

        display = getattr(self, "_scene_display", None)
        if display is not None:
            display.refresh_transforms(expanded)
            self.state.measurement.update_hover(SnapQuery())
            self._sync_view()
            return

        if self.running:
            manager = self.renderer.buffer_manager
            for sceneobject in targets:
                render_object = self.scene.render_objects.get(sceneobject.guid)
                if render_object is not None:
                    manager.update_object_transform(render_object)

        for sceneobject in expanded:
            render_object = self.scene.render_objects.get(sceneobject.guid)
            if render_object is not None and render_object._inited:
                self._update_world_bounds(render_object)

        self._sync_view()

    @staticmethod
    def _update_world_bounds(render_object: Any) -> None:
        """Recompute one render helper's world-space bounds."""
        refresh_annotation_bounds = getattr(render_object, "refresh_annotation_bounds", None)
        if refresh_annotation_bounds is not None:
            refresh_annotation_bounds()
            return
        render_object._update_bounding_box()

    def _sync_view(self) -> None:
        """Synchronize the sidebar and viewport once when the Viewer runs."""
        if not self.running:
            return
        self.ui.sidebar.update()
        self._drawing_widget.update()

    def _clear_edit_history(self) -> None:
        """Discard reversible Viewer edits."""
        getattr(self, "_undo_edits", []).clear()
        getattr(self, "_redo_edits", []).clear()

    def set_appearance(self, appearance: Appearance) -> None:
        """Apply a system, light, or dark application appearance.

        Parameters
        ----------
        appearance
            Appearance to apply. System appearance follows the platform color
            scheme and updates when that scheme changes.

        """
        if appearance not in {"system", "light", "dark"}:
            raise ValueError(f"Unsupported appearance: {appearance!r}.")

        if not self.state.set("ui.appearance", appearance):
            self._apply_appearance(appearance)

    def _apply_appearance(self, appearance: Appearance) -> None:
        """Apply an appearance without changing the selected state value."""
        effective = self._effective_appearance(appearance)
        self.app.setPalette(application_palette(effective))
        self.app.setStyleSheet(application_stylesheet(effective))
        if hasattr(self, "ui"):
            self._drawing_widget.update()

    def _effective_appearance(self, appearance: Appearance | None = None) -> Literal["light", "dark"]:
        """Return the effective light or dark scheme for Viewer-owned defaults."""
        selected = self.config.ui.appearance if appearance is None else appearance
        return self._system_appearance() if selected == "system" else selected

    def _content_color(self, role: Literal["viewport", "surface", "line", "point"]) -> Color:
        """Return one Viewer-owned content default for the effective scheme."""
        return Color.from_hex(_CONTENT_PALETTE[self._effective_appearance()][role])

    @property
    def backgroundcolor(self) -> Color:
        """Return the explicit or automatic effective viewport background."""
        return self.config.renderer.backgroundcolor or self._content_color("viewport")

    def _on_state_changed(self, path: str, value: object) -> None:
        """Apply viewer-owned effects for a changed state value."""
        if path == "ui.appearance":
            self._apply_appearance(cast(Appearance, value))
        elif path == "renderer.view" and self._slice_viewport is not None:
            self._slice_viewport._set_view(cast("ViewMode", value))
        elif path == "selection" and hasattr(self, "ui"):
            display = getattr(self, "_scene_display", None)
            if display is not None:
                display.set_selected(self.state.selection.guids)
            self.ui.sidebar.update_spatial_selection()
            self._drawing_widget.update()
        elif path == "annotation_selection" and hasattr(self, "ui"):
            self.ui.sidebar.update_annotation_selection()
            self._drawing_widget.update()
        elif path.startswith("measurement.") and hasattr(self, "ui"):
            layer = getattr(self, "_snap_guide_layer", None)
            if layer is not None and not self.state.measurement.active:
                layer.clear()
            self.ui.viewport.update_overlays()

    def _on_system_color_scheme_changed(self, _scheme: Qt.ColorScheme) -> None:
        """Reapply system appearance after a platform theme change."""
        if self.config.ui.appearance == "system":
            self._apply_appearance("system")

    def _system_appearance(self) -> Literal["light", "dark"]:
        """Return the effective appearance reported by the platform."""
        app = getattr(self, "app", None) or QApplication.instance()
        if not isinstance(app, QApplication):
            return "light"
        scheme = app.styleHints().colorScheme()
        if scheme == Qt.ColorScheme.Dark:
            return "dark"
        if scheme == Qt.ColorScheme.Light:
            return "light"
        return "dark" if app.palette().color(QPalette.ColorRole.Window).lightness() < 128 else "light"

    def show(self) -> None:
        """Initialize the interface and enter the Qt event loop."""
        self.running = True
        self.ui.init()
        try:
            self.app.exec()
        finally:
            viewport = getattr(self, "_slice_viewport", None)
            if viewport is not None:
                viewport.close()

    def save_image(
        self,
        filepath: str | Path,
        width: int | None = None,
        height: int | None = None,
        *,
        zoom_extents: bool = False,
    ) -> Path:
        """Render the current scene to an image without opening the viewer.

        Parameters
        ----------
        filepath
            Destination image path. The suffix determines the image format.
        width
            Image width in pixels. The configured window width is used when
            omitted.
        height
            Image height in pixels. The configured window height is used when
            omitted.
        zoom_extents
            Whether to frame all visible scene objects before rendering.

        Returns
        -------
        Path
            Path of the generated image.

        Raises
        ------
        ValueError
            If the image dimensions are invalid or the path has no suffix.
        RuntimeError
            If Qt cannot save the rendered framebuffer.

        """
        path = Path(filepath)
        if (width is not None and width < 1) or (height is not None and height < 1):
            raise ValueError("Image width and height must be positive integers.")
        if not path.suffix:
            raise ValueError("The image path must include a file extension.")

        renderer = self.renderer
        default_width = renderer.width() if self.running else self.config.window.width
        default_height = renderer.height() if self.running else self.config.window.height
        width = default_width if width is None else width
        height = default_height if height is None else height

        if width < 1 or height < 1:
            raise ValueError("Image width and height must be positive integers.")

        window = self.ui.window.widget

        if self.running:
            if zoom_extents:
                from compas_viewer.commands import zoom_extents as frame_scene

                frame_scene(self)
            image = renderer.grabFramebuffer().scaled(width, height)
        else:
            previous_minimum = renderer.minimumSize()
            previous_maximum = renderer.maximumSize()

            # A QOpenGLWidget needs an exposed native surface to create its GL
            # context. WA_DontShowOnScreen provides that surface without ever
            # presenting the viewer window to the user.
            window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
            renderer.setFixedSize(width, height)
            window.resize(width, height)
            self.running = True

            try:
                window.show()
                self.app.processEvents()
                if zoom_extents:
                    from compas_viewer.commands import zoom_extents as frame_scene

                    frame_scene(self)
                renderer.update()
                self.app.processEvents()
                image = renderer.grabFramebuffer()
            finally:
                window.hide()
                window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, False)
                renderer.setMinimumSize(previous_minimum)
                renderer.setMaximumSize(previous_maximum)
                self.running = False

        if not image.save(str(path)):
            raise RuntimeError(f"Could not save rendered image to {path}.")
        return path

    def record_animation(
        self,
        filepath: str | Path,
        update: Callable[[int], object],
        frames: int,
        *,
        preset: str | AnimationPreset = "documentation",
        width: int | None = None,
        height: int | None = None,
        fps: int | None = None,
        loop: int = 0,
        zoom_extents: bool = False,
    ) -> Path:
        """Record deterministic scene updates as an animated GIF or WebP.

        Parameters
        ----------
        filepath
            Destination ending in ``.gif`` or ``.webp``.
        update
            Callback invoked with the zero-based frame number before each
            frame is rendered.
        frames
            Number of frames to record.
        preset
            ``"preview"``, ``"documentation"``, ``"presentation"``, or a
            custom animation preset.
        width
            Frame width overriding the preset.
        height
            Frame height overriding the preset.
        fps
            Frame rate overriding the preset.
        loop
            Number of animation loops. Zero means forever.
        zoom_extents
            Whether to frame visible objects before recording.

        Returns
        -------
        Path
            Path of the generated animation.

        """
        path = Path(filepath)
        suffix = path.suffix.lower()
        if suffix not in {".gif", ".webp"}:
            raise ValueError("Animation output must use the .gif or .webp extension.")
        if frames < 1:
            raise ValueError("Animation must contain at least one frame.")
        if isinstance(preset, str):
            try:
                settings = ANIMATION_PRESETS[preset]
            except KeyError as error:
                names = ", ".join(ANIMATION_PRESETS)
                raise ValueError(f"Unknown animation preset {preset!r}. Choose from: {names}.") from error
        else:
            settings = preset

        width = settings.width if width is None else width
        height = settings.height if height is None else height
        fps = settings.fps if fps is None else fps
        if width < 1 or height < 1 or fps < 1:
            raise ValueError("Animation width, height, and fps must be positive integers.")
        if loop < 0:
            raise ValueError("Animation loop count cannot be negative.")

        renderer = self.renderer
        window = self.ui.window.widget
        was_running = self.running
        previous_minimum = renderer.minimumSize()
        previous_maximum = renderer.maximumSize()

        if not was_running:
            window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
            renderer.setFixedSize(width, height)
            window.resize(width, height)
            self.running = True

        images = []
        try:
            if not was_running:
                window.show()
                self.app.processEvents()
            if zoom_extents:
                from compas_viewer.commands import zoom_extents as frame_scene

                frame_scene(self)

            for frame in range(frames):
                update(frame)
                renderer.update()
                self.app.processEvents()
                image = renderer.grabFramebuffer()
                if image.width() != width or image.height() != height:
                    image = image.scaled(width, height)
                images.append(_qimage_to_pillow(image))
        finally:
            if not was_running:
                window.hide()
                window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, False)
                renderer.setMinimumSize(previous_minimum)
                renderer.setMaximumSize(previous_maximum)
                self.running = False

        duration = round(1000 / fps)
        first, *remaining = images
        if suffix == ".gif":
            first = first.convert("RGB").quantize(colors=settings.colors)
            remaining = [image.convert("RGB").quantize(colors=settings.colors) for image in remaining]
            first.save(path, save_all=True, append_images=remaining, duration=duration, loop=loop, optimize=settings.optimize, disposal=2)
        else:
            first.save(path, save_all=True, append_images=remaining, duration=duration, loop=loop, quality=settings.quality, method=6)
        return path

    def on(self, interval: int, frames: int | None = None) -> Callable[[Callable[[int], object]], Callable[[int], object]]:
        """Decorate callbacks of a dynamic drawing process with fixed intervals.

        Parameters
        ----------
        interval
            Interval between subsequent calls to this function, in milliseconds.
        frames
            The number of frames of the process.
            If no frame number is provided, the process continues until the viewer is closed.

        Returns
        -------
        Callable
            The original decorated callback.

        """
        self.frame_count = 0

        def decorator(func: Callable[[int], object]) -> Callable[[int], object]:
            def wrapper() -> None:
                if frames is not None and self.frame_count >= frames:
                    self.timer.stop()
                    return
                func(self.frame_count)
                self.frame_count += 1
                self.renderer.update()

            self.timer.timeout.connect(wrapper)
            self.timer.start(interval)
            return func

        return decorator


def _qimage_to_pillow(image: Any) -> Any:
    """Convert a Qt image to a Pillow image without temporary files."""
    from PIL import Image

    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise RuntimeError("Could not encode an animation frame.")
    buffer.close()
    converted = Image.open(BytesIO(data.data()))
    converted.load()
    return converted
