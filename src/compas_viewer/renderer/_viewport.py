"""Standalone Qt viewport for indexed drawing data."""

from contextlib import contextmanager
from functools import singledispatch
from math import ceil
from math import floor
from math import radians
from math import tan
from typing import TYPE_CHECKING
from typing import Any
from typing import cast

import numpy as np
from numpy import float64
from OpenGL import GL
from PySide6.QtCore import QPoint
from PySide6.QtCore import QRect
from PySide6.QtCore import Qt
from PySide6.QtCore import Signal
from PySide6.QtGui import QSurfaceFormat
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QRubberBand
from PySide6.QtWidgets import QWidget

from compas.colors import Color
from compas.scene import ComponentAnchor
from compas.scene import GeometryObject
from compas.scene import GraphObject
from compas.scene import MeshObject
from compas_viewer.scene.instances import Instances
from compas_viewer.config import CameraConfig
from compas_viewer.config import Config
from compas_viewer.gl import OffscreenBufferContext
from compas_viewer.scene.annotationobject import DistanceDimensionRenderObject
from compas_viewer.scene.buffermanager import BufferManager
from compas_viewer.scene.gridobject import GridObject
from compas_viewer.scene.runtime import create_annotation_render_object
from compas_viewer.selection import _window_instance_colors
from compas_viewer.snapping import SnapQuery
from compas_viewer.snapping import _query_snaps

from ._drawing import _BrepTopologyVisibility
from ._drawing import _drawing_settings
from ._drawing import scene_drawing
from ._drawing import visible_scene_objects
from ._drawing import scene_drawings
from ._drawing import unsupported_drawing
from ._mesh_snapping import MeshSnapProjection
from ._mesh_snapping import _is_point_visible
from .camera import Camera
from .camera import _project_world_point
from .shaders import Shader

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Collection
    from collections.abc import Hashable
    from collections.abc import Iterable
    from collections.abc import Iterator
    from uuid import UUID

    from numpy.typing import NDArray
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QCloseEvent
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtGui import QWheelEvent

    from compas.datastructures import Mesh
    from compas.geometry import Point
    from compas.scene import Scene
    from compas.scene import SceneAnnotation
    from compas.scene import SceneObject
    from compas_viewer.config import RendererConfig
    from compas_viewer.scene.annotationobject import WorldAnnotationRenderObject
    from compas_viewer.snapping import ProjectedPoint
    from compas_viewer.state import ViewerState

    from ._drawing import Drawing
    from ._drawing import _DrawingSettings
    from ._wgpu_viewport import WgpuViewport
    from .renderer import RenderMode
    from .renderer import ViewMode

    # Backends add the real Qt widget next to the shared base.
    _Widget = QWidget
else:
    _Widget = object


def _viewport_surface_format() -> QSurfaceFormat:
    surface_format = QSurfaceFormat()
    surface_format.setVersion(3, 3)
    surface_format.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    surface_format.setDepthBufferSize(24)
    surface_format.setSamples(4)
    return surface_format


class ViewportBase(_Widget):
    """Hold the drawings, camera and interaction shared by the viewport backends.

    A backend combines this class with a Qt widget, declares the signals, and
    implements `_create_batch` and `_pick_pixels`.

    """

    mouse_released: Signal
    mouse_moved: Signal
    selection_box_released: Signal
    camera_changed: Signal

    _NAVIGATION_BUTTONS = Qt.MouseButton.RightButton | Qt.MouseButton.MiddleButton

    def __init__(
        self,
        *,
        lighted: bool = False,
        state: "ViewerState | None" = None,
        _automatic_background: "Callable[[], Color] | None" = None,
        _preview_startup: bool = True,
        **widget_options: Any,
    ) -> None:
        super().__init__(**widget_options)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self._selection_box_start: QPoint | None = None
        self._selection_box = QRubberBand(QRubberBand.Shape.Rectangle, self)
        self._navigation_position: QPointF | None = None

        self._state = state
        defaults = CameraConfig()
        camera_config = state.config.camera if state is not None else defaults
        default_pose = camera_config.position == defaults.position and camera_config.target == defaults.target
        self._view: ViewMode = state.config.renderer.view if state is not None else "top"
        if _preview_startup and default_pose and self._view == "perspective":
            self._view = "top"
        position = [0.0, 0.0, 5.0] if self._view == "top" and default_pose else camera_config.position
        self.camera = Camera(
            self,
            fov=camera_config.fov,
            near=camera_config.near,
            far=camera_config.far,
            position=position,
            target=camera_config.target,
            scale=camera_config.scale,
            zoomdelta=camera_config.zoomdelta,
            rotationdelta=camera_config.rotationdelta,
            pandelta=camera_config.pandelta,
        )
        self.camera._orthographic_depth = self.camera.far
        if default_pose and self._view != "perspective":
            self.camera.reset_position()
        self._rendermode: RenderMode = "lighted" if lighted else "shaded"
        self._backgroundcolor = Color.black()
        self._automatic_background = _automatic_background

        self._drawings: dict[Hashable, tuple[Drawing, ...]] = {}
        self._buffers: dict[Hashable, BufferManager] = {}
        self._world_annotations: dict[Hashable, tuple[WorldAnnotationRenderObject, ...]] = {}
        # Instance sets per source, each with the first of its consecutive pick IDs.
        self._instances: dict[Hashable, tuple[tuple[Instances, int], ...]] = {}
        self._retired_annotations: list[WorldAnnotationRenderObject] = []
        self._dirty: set[Hashable] = set()
        self._transform_updates: dict[Hashable, set[Drawing]] = {}
        self._position_updates: dict[Hashable, list[tuple[Drawing, str, NDArray[np.intp], tuple[float, float, float]]]] = {}
        self._settings_dirty: dict[Hashable, set[Drawing]] = {}

    def set_drawings(
        self,
        source: "Hashable",
        drawings: "Iterable[Drawing]",
        *,
        annotations: "Iterable[WorldAnnotationRenderObject]" = (),
    ) -> None:
        """Replace one source's geometry and world annotations on the next frame."""
        self._set_world_annotations(source, annotations)
        self._set_geometry(source, drawings)

    def set_instances(self, source: "Hashable", instances: "Iterable[tuple[Instances, int]]") -> None:
        """Replace one source's instance sets, each with the first of its consecutive pick IDs."""
        entries = tuple(instances)
        if entries:
            self._instances[source] = entries
        else:
            self._instances.pop(source, None)
        self.update()

    def _set_world_annotations(self, source: "Hashable", annotations: "Iterable[WorldAnnotationRenderObject]") -> None:
        world_annotations = tuple(annotations)
        previous = self._world_annotations.pop(source, ())
        self._retired_annotations.extend(annotation for annotation in previous if annotation._inited)
        if world_annotations:
            self._world_annotations[source] = world_annotations
        self.update()

    def _set_geometry(self, source: "Hashable", drawings: "Iterable[Drawing]") -> None:
        entries = tuple(drawings)
        if entries:
            self._drawings[source] = entries
        else:
            self._drawings.pop(source, None)
        self._dirty.add(source)
        self._transform_updates.pop(source, None)
        self._position_updates.pop(source, None)
        self._settings_dirty.pop(source, None)
        self.update()

    def _append_world_annotation(self, source: "Hashable", annotation: "WorldAnnotationRenderObject") -> None:
        self._world_annotations[source] = (*self._world_annotations.get(source, ()), annotation)
        self.update()

    def update_transforms(self, source: "Hashable", drawings: "Iterable[Drawing]") -> None:
        """Queue transform changes independently of geometry uploads."""
        self._transform_updates.setdefault(source, set()).update(drawings)
        self.update()

    def update_positions(self, source: "Hashable", drawing: "Drawing", rows: "dict[str, NDArray[np.intp]]", position: tuple[float, float, float]) -> None:
        if source not in self._dirty and rows:
            self._position_updates.setdefault(source, []).extend((drawing, channel, indices, position) for channel, indices in rows.items())
        self.update()

    def update_settings(self, source: "Hashable", drawings: "Collection[Drawing]") -> None:
        """Queue drawing settings changes independently of geometry uploads."""
        if drawings and source not in self._dirty:
            self._settings_dirty.setdefault(source, set()).update(drawings)
            self.update()

    def project_point(self, point: "Point") -> "ProjectedPoint | None":
        """Project a world point to logical viewport pixels."""
        width, height = self.width(), self.height()
        if not width or not height:
            return None
        projection = self.camera.projection(width, height).astype(float64)
        viewworld = self.camera.viewworld().astype(float64)
        return _project_world_point(point, projection @ viewworld, width, height)

    @property
    def view(self) -> "ViewMode":
        """Return the active camera view."""
        return self._view

    @view.setter
    def view(self, view: "ViewMode") -> None:
        if self._state is None:
            self._set_view(view)
        else:
            self._state.set("renderer.view", view)

    @property
    def rendermode(self) -> "RenderMode":
        """Return the display mode used to draw the scene."""
        return self._rendermode if self._state is None else self._state.config.renderer.rendermode

    @rendermode.setter
    def rendermode(self, mode: "RenderMode") -> None:
        if self._state is None:
            self._rendermode = mode
            self.update()
        else:
            self._state.set("renderer.rendermode", mode)

    @property
    def backgroundcolor(self) -> Color:
        """Return the explicit background or the current automatic color."""
        if self._state is not None and self._state.config.renderer.backgroundcolor is not None:
            return self._state.config.renderer.backgroundcolor
        return self._automatic_background() if self._automatic_background is not None else self._backgroundcolor

    @backgroundcolor.setter
    def backgroundcolor(self, color: Color) -> None:
        if self._state is None:
            self._backgroundcolor = color
            self.update()
        else:
            self._state.config.renderer.backgroundcolor = color

    def zoom_extents(self, drawings: "Iterable[Drawing] | None" = None) -> None:
        """Fit the visible geometry to the viewport in its current orientation."""
        if self._fit_geometry(drawings):
            self._camera_updated()

    def _set_view(self, view: "ViewMode") -> None:
        if self.view == view:
            return
        self._view = view
        target = list(self.camera.target)
        self.camera.reset_position()
        self.camera.target = target
        self._fit_geometry()
        self._camera_updated()

    def _fit_geometry(self, drawings: "Iterable[Drawing] | None" = None) -> bool:
        width, height = self.width(), self.height()
        if not width or not height:
            return False

        camera = self.camera
        axes = camera.viewworld()[:3, :3].astype(float64)
        lower, upper = np.full(3, np.inf), np.full(3, -np.inf)
        if drawings is None:
            drawings = (drawing for batch in self._drawings.values() for drawing in batch)
        for drawing in drawings:
            for points in drawing._visible_positions():
                oriented = points @ axes.T
                lower = np.minimum(lower, oriented.min(axis=0))
                upper = np.maximum(upper, oriented.max(axis=0))
        if not np.isfinite(lower).all() or not np.isfinite(upper).all():
            return False

        half_extents = (upper - lower) / 2
        half_width, half_height, half_depth = half_extents
        aspect = width / height
        if self.view == "perspective":
            # Fit the projected footprint at the nearest depth of the bounds.
            distance = 1.1 * (half_depth + max(half_width / aspect, half_height) / tan(radians(camera.fov) / 2))
        else:
            distance = 1.1 * max(half_width, half_height * aspect)
        camera.target = (axes.T @ ((lower + upper) / 2)).tolist()
        if distance > 0.0:
            camera.distance = float(distance)
            camera.scale = camera.distance / 10
        camera._orthographic_depth = max(camera.far * camera.scale, 2 * float(np.linalg.norm(half_extents)))
        return True

    def pick_color(self, x: int, y: int) -> tuple[int, int, int] | None:
        """Read one instance pixel in the widget's logical coordinates."""
        (pixels,) = self._pick_pixels(QRect(x, y, 1, 1))
        if not pixels.size:
            return None
        red, green, blue = pixels[0]
        return int(red), int(green), int(blue)

    def mousePressEvent(self, event: "QMouseEvent") -> None:
        """Start camera navigation or a Shift-modified primary selection box."""
        if event.button() & self._NAVIGATION_BUTTONS:
            self._navigation_position = event.position()
            event.accept()
        elif event.button() == Qt.MouseButton.LeftButton and event.modifiers() == Qt.KeyboardModifier.ShiftModifier:
            self._selection_box_start = event.position().toPoint()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event: "QMouseEvent") -> None:
        """Navigate the camera, update the selection rectangle, or deliver hover."""
        if self._selection_box_start is not None:
            box = self._selection_box
            area = QRect(self._selection_box_start, event.position().toPoint()).normalized()
            if (parent := box.parentWidget()) is not None and parent is not self:
                area.translate(self.mapTo(parent, QPoint(0, 0)))
            box.setGeometry(area)
            box.show()
            box.raise_()
            event.accept()
        elif (previous := self._navigation_position) is not None and event.buttons() & self._NAVIGATION_BUTTONS:
            self._navigation_position = event.position()
            delta = self._navigation_position - previous
            event.accept()
            if not delta.isNull():
                if event.buttons() & Qt.MouseButton.MiddleButton or event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                    self.camera.pan(delta.x(), delta.y())
                elif self.view in {"perspective", "ortho"}:
                    self.camera.rotate(delta.x(), delta.y())
                else:
                    return
                self._camera_updated()
        else:
            self._navigation_position = None
            self.mouse_moved.emit(event)
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: "QMouseEvent") -> None:
        """Deliver a primary click or completed box to the viewport's consumer."""
        if event.button() & self._NAVIGATION_BUTTONS:
            self._navigation_position = event.position() if event.buttons() & self._NAVIGATION_BUTTONS else None
            event.accept()
            return
        if event.button() != Qt.MouseButton.LeftButton:
            super().mouseReleaseEvent(event)
            return
        if (start := self._selection_box_start) is None:
            self.mouse_released.emit(event)
        else:
            self._selection_box_start = None
            self._selection_box.hide()
            end = event.position().toPoint()
            if abs((end.x() - start.x()) * (end.y() - start.y())) > 4:
                self.selection_box_released.emit(start, end)
        event.accept()

    def wheelEvent(self, event: "QWheelEvent") -> None:
        """Zoom around the camera target using mouse or trackpad scrolling."""
        pixels, angle = event.pixelDelta().y(), event.angleDelta().y()
        if not pixels and not angle:
            event.ignore()
            return

        camera = self.camera
        steps = pixels / 40 if pixels else angle / 120
        # Combine fractional wheel steps without allowing a large delta to cross the target.
        factor = (1 - camera.zoomdelta) ** min(20.0, max(-20.0, steps))
        distance = min(camera.far * camera.scale / 2, max(camera.near * camera.scale * 2, camera.distance * factor))
        if distance != camera.distance:
            camera.distance = distance
            self._camera_updated()
        event.accept()

    def _camera_updated(self) -> None:
        self.camera_changed.emit()
        self.update()

    def _upload_drawings(self) -> None:
        for source in tuple(self._dirty):
            previous = self._buffers.get(source)
            drawings = self._drawings.get(source)
            if drawings:
                replacement = self._create_batch()
                for entry in drawings:
                    replacement.add_object(entry)
                replacement.create_buffers()
                self._buffers[source] = replacement
            else:
                self._buffers.pop(source, None)
            if previous is not None:
                previous.clear()
            self._dirty.remove(source)

        for source, changes in self._position_updates.items():
            buffers = self._buffers[source]
            for drawing, channel, rows, position in changes:
                buffers.update_positions(drawing, channel, rows, position)
        self._position_updates.clear()

        for source, drawings in self._transform_updates.items():
            if buffers := self._buffers.get(source):
                for drawing in drawings:
                    buffers.update_object_transform(drawing)
        self._transform_updates.clear()
        for source, drawings in self._settings_dirty.items():
            if buffers := self._buffers.get(source):
                for drawing in drawings:
                    buffers.update_object_settings(drawing)
        self._settings_dirty.clear()

    def _create_batch(self) -> BufferManager:
        """Return an empty batch that uploads to this backend."""
        raise NotImplementedError

    def _pick_pixels(self, *regions: QRect) -> "list[NDArray[np.uint8]]":
        """Read clipped logical regions from the same depth-tested instance pass."""
        raise NotImplementedError

    def _acquire_snap_buffers(self, area: QRect) -> "tuple[NDArray[np.uint8], NDArray[np.float32]]":
        """Read instance colors and window depths for snapping, top row first."""
        raise NotImplementedError


class Viewport(ViewportBase, QOpenGLWidget):
    """Display independently replaceable batches using the same drawing path."""

    mouse_released = Signal(object)
    mouse_moved = Signal(object)
    selection_box_released = Signal(QPoint, QPoint)
    camera_changed = Signal()

    def __init__(
        self,
        *,
        lighted: bool = False,
        state: "ViewerState | None" = None,
        _automatic_background: "Callable[[], Color] | None" = None,
        _preview_startup: bool = True,
    ) -> None:
        super().__init__(lighted=lighted, state=state, _automatic_background=_automatic_background, _preview_startup=_preview_startup)
        self.setFormat(_viewport_surface_format())
        self._grid: GridObject | None = None
        self._grid_settings: tuple[str, tuple[float, int, float, int], bool, tuple[float, float, float, float]] | None = None
        self._vao = 0
        self._shaders: list[Shader] = []
        self._annotation_shaders: dict[str, Shader] = {}

    @property
    def shader_world_arrow(self) -> Shader:
        """Return the current annotation line program."""
        return self._annotation_shader("arrowoverlay")

    @property
    def shader_world_text(self) -> Shader:
        """Return the current annotation text program."""
        return self._annotation_shader("tag")

    def _pick_pixels(self, *regions: QRect) -> "list[NDArray[np.uint8]]":
        """Read clipped logical regions from the same depth-tested instance pass."""
        areas = [region.intersected(self.rect()) for region in regions]
        empty = np.empty((0, 3), dtype=np.uint8)
        if not self._vao or all(area.isEmpty() for area in areas):
            return [empty for _ in regions]

        pixels = []
        with self._instance_frame():
            for area in areas:
                if area.isEmpty():
                    pixels.append(empty)
                    continue
                data = self._read_pick_region(area, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE)
                pixels.append(np.frombuffer(data, dtype=np.uint8).reshape(-1, 4)[:, :3])
        return pixels

    def _acquire_snap_buffers(self, area: QRect) -> "tuple[NDArray[np.uint8], NDArray[np.float32]]":
        with self._instance_frame(area):
            colors = self._read_pick_region(area, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE)
            depths = self._read_pick_region(area, GL.GL_DEPTH_COMPONENT, GL.GL_FLOAT)
        size = area.height(), area.width()
        return np.frombuffer(colors, dtype=np.uint8).reshape(*size, 4)[::-1, :, :3], np.frombuffer(depths, dtype=np.float32).reshape(size)[::-1]

    def _read_pick_region(self, area: QRect, pixel_format: int, pixel_type: int) -> bytes:
        return cast(bytes, GL.glReadPixels(area.x(), self.height() - area.bottom() - 1, area.width(), area.height(), pixel_format, pixel_type))

    @contextmanager
    def _instance_frame(self, snap_area: QRect | None = None) -> "Iterator[None]":
        width, height = self.width(), self.height()
        self.makeCurrent()
        try:
            with OffscreenBufferContext(width, height):
                disabled = [feature for feature in (GL.GL_BLEND, GL.GL_DITHER, GL.GL_FRAMEBUFFER_SRGB) if GL.glIsEnabled(feature)]
                state = None
                if snap_area is not None:
                    state = (
                        bool(GL.glIsEnabled(GL.GL_SCISSOR_TEST)),
                        GL.glGetIntegerv(GL.GL_SCISSOR_BOX),
                        int(GL.glGetIntegerv(GL.GL_DEPTH_FUNC)),
                        float(GL.glGetFloatv(GL.GL_POLYGON_OFFSET_FACTOR)),
                        float(GL.glGetFloatv(GL.GL_POLYGON_OFFSET_UNITS)),
                    )
                for feature in disabled:
                    GL.glDisable(feature)
                try:
                    if snap_area is not None:
                        GL.glEnable(GL.GL_SCISSOR_TEST)
                        GL.glScissor(snap_area.x(), height - snap_area.bottom() - 1, snap_area.width(), snap_area.height())
                        GL.glDepthFunc(GL.GL_LEQUAL)
                        GL.glPolygonOffset(0.0, 0.0)
                    self._render_frame(width, height, is_instance=True, measurement=snap_area is not None)
                    yield
                finally:
                    if state is not None:
                        scissor_enabled, scissor, depth_func, offset_factor, offset_units = state
                        GL.glScissor(*scissor)
                        if not scissor_enabled:
                            GL.glDisable(GL.GL_SCISSOR_TEST)
                        GL.glDepthFunc(depth_func)
                        GL.glPolygonOffset(offset_factor, offset_units)
                    for feature in disabled:
                        GL.glEnable(feature)
        finally:
            self.doneCurrent()

    def initializeGL(self) -> None:
        """Initialize resources for the Qt widget's current context."""
        self.context().aboutToBeDestroyed.connect(self._release_gl)
        self._initialize_gl()

    def paintGL(self) -> None:
        """Upload changed batches and draw using the viewport camera."""
        if not self._vao:
            self._initialize_gl()

        width, height = self.width(), self.height()
        if not width or not height:
            return
        ratio = self.devicePixelRatioF()
        GL.glViewport(0, 0, round(width * ratio), round(height * ratio))
        self._render_frame(width, height)

    def closeEvent(self, event: "QCloseEvent") -> None:
        """Release the viewport's resources even if Qt keeps its context alive."""
        self._release_gl()
        super().closeEvent(event)

    def _initialize_gl(self) -> None:
        self._vao = int(GL.glGenVertexArrays(1))
        try:
            GL.glEnable(GL.GL_DEPTH_TEST)
            GL.glEnable(GL.GL_CULL_FACE)
            GL.glEnable(GL.GL_BLEND)
            GL.glEnable(GL.GL_MULTISAMPLE)
            GL.glEnable(GL.GL_PROGRAM_POINT_SIZE)
            GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)
            GL.glPolygonOffset(1.0, 1.0)
            # Keep point-only fragment inputs out of the triangle program.
            self._shaders.append(Shader("model", round_points=False))
            self._shaders.append(Shader("model"))
            self._shaders.append(Shader("modellines"))
        except Exception:
            self._delete_resources()
            raise

    def _render_frame(self, width: int, height: int, *, is_instance: bool = False, measurement: bool = False) -> None:
        GL.glClearColor(*(Color.black() if is_instance else self.backgroundcolor).rgba)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)  # pyright: ignore[reportOperatorIssue]
        GL.glBindVertexArray(self._vao)
        try:
            self._upload_drawings()
            self._release_retired_annotations()
            self._draw_batches(width, height, is_instance=is_instance, measurement=measurement)
            if not is_instance:
                self._draw_world_annotations()
        finally:
            GL.glBindVertexArray(0)

    def _draw_batches(self, width: int, height: int, *, is_instance: bool = False, measurement: bool = False) -> None:
        projection = self.camera.projection(width, height)
        view = self.camera.viewworld()
        model, points, lines = self._shaders
        # OpenGL has neither pygfx look; light them as in lighted mode.
        mode = "lighted" if self.rendermode in {"pygfx", "realistic"} else self.rendermode
        renderer_config = self._state.config.renderer if self._state is not None else None
        opacity = renderer_config.ghostopacity if not is_instance and mode == "ghosted" and renderer_config is not None else 1.0
        selection_color = renderer_config.selectioncolor if renderer_config is not None else Color.yellow()
        selection_contrast = selection_color.contrast.rgb
        for shader in self._shaders:
            shader.bind()
            shader.uniform4x4("projection", projection)
            shader.uniform4x4("viewworld", view)
            shader.uniform1f("opacity", opacity)
            shader.uniform1i("is_instance", int(is_instance))
            shader.uniform3f("selection_color", selection_color.rgb)
            shader.uniform3f("selection_contrast", selection_contrast)
            shader.uniform1i("use_selection_color_directly", 1)
            shader.uniform1i("use_selection_contrast", mode != "wireframe")
            if shader is model:
                shader.uniform1i("orthographic_light", self.view != "perspective")
            shader.release()
        lines.bind()
        lines.uniform2f("viewport", (width, height))
        ratio = 1.0 if is_instance else self.devicePixelRatioF()
        lines.uniform2f("framebuffer_size", (round(width * ratio), round(height * ratio)))
        lines.uniform1i("preserve_point_markers", not measurement)
        lines.uniform1i("round_pick_caps", is_instance and not measurement)
        lines.release()

        if not is_instance and renderer_config is not None and renderer_config.show_grid:
            self._draw_grid(model, renderer_config)

        batches = [self._buffers[source] for source in self._drawings]
        for buffers in batches:
            with self._bind_batch(buffers, model, points, lines):
                buffers._draw_opaque(model, lines, mode, is_instance=is_instance, point_shader=points)
                if measurement:
                    buffers._draw_measurement_points(points, faces_visible=mode != "wireframe")

        if not is_instance and mode != "wireframe":
            for buffers in batches:
                with self._bind_batch(buffers, model):
                    buffers._draw_transparent_faces(model, mode == "lighted", mode == "ghosted", view)

    def _draw_grid(self, shader: Shader, config: "RendererConfig") -> None:
        settings = (config.gridmode, config.gridsize, config.show_gridz, config.gridcolor.rgba)
        grid = self._grid
        if grid is None or settings != self._grid_settings:
            replacement = GridObject(gridmode=config.gridmode, framesize=config.gridsize, show_framez=config.show_gridz, linecolor=config.gridcolor)
            replacement.init()
            if grid is not None:
                grid.clear()
            self._grid = grid = replacement
            self._grid_settings = settings

        shader.bind()
        try:
            grid.draw(shader)
        finally:
            for attribute in tuple(shader.locations):
                shader.disable_attribute(attribute)
            shader.uniform1i("is_grid", 0)
            shader.release()

    @contextmanager
    def _bind_batch(self, buffers: BufferManager, *shaders: Shader) -> "Iterator[None]":
        try:
            for shader in shaders:
                shader.bind()
                shader.uniformBuffer("transformBuffer", buffers.transform_texture, unit=0)
                shader.uniformBuffer("settingsBuffer", buffers.settings_texture, unit=1)
            yield
        finally:
            # Programs share the VAO. Retire their attribute bindings before
            # a later refresh can release the buffers they reference.
            for shader in shaders:
                for attribute in tuple(shader.locations):
                    shader.disable_attribute(attribute)
            shaders[-1].release()

    def _annotation_shader(self, name: str) -> Shader:
        shader = self._annotation_shaders.get(name)
        if shader is None:
            shader = self._annotation_shaders[name] = Shader(name)
        shader.bind()
        shader.uniform4x4("projection", self.camera.projection(self.width(), self.height()))
        shader.uniform3f("selection_color", (1.0, 1.0, 0.0))
        shader.release()
        return shader

    def _draw_world_annotations(self) -> None:
        if not self._world_annotations:
            return
        viewworld = self.camera.viewworld()
        annotations = [annotation for group in self._world_annotations.values() for annotation in group if annotation.show]
        depth_function = int(GL.glGetIntegerv(GL.GL_DEPTH_FUNC))
        depth_test = bool(GL.glIsEnabled(GL.GL_DEPTH_TEST))
        depth_mask = bool(GL.glGetBooleanv(GL.GL_DEPTH_WRITEMASK))
        try:
            GL.glEnable(GL.GL_DEPTH_TEST)
            GL.glDepthFunc(GL.GL_LEQUAL)
            for always_visible in (False, True):
                if always_visible:
                    GL.glDisable(GL.GL_DEPTH_TEST)
                    GL.glDepthMask(GL.GL_FALSE)
                for annotation in annotations:
                    if isinstance(annotation, DistanceDimensionRenderObject) != always_visible:
                        continue
                    if not annotation._inited:
                        try:
                            annotation.init()
                        except Exception:
                            annotation.clear()
                            raise
                    annotation.draw_world_annotation(self, viewworld)
        finally:
            GL.glDepthFunc(depth_function)
            GL.glDepthMask(depth_mask)
            (GL.glEnable if depth_test else GL.glDisable)(GL.GL_DEPTH_TEST)

    def _release_retired_annotations(self) -> None:
        for annotation in self._retired_annotations:
            annotation.clear()
        self._retired_annotations.clear()

    def _release_gl(self) -> None:
        if self._vao:
            self.makeCurrent()
            try:
                self._delete_resources()
            finally:
                self.doneCurrent()

    def _delete_resources(self) -> None:
        GL.glBindVertexArray(self._vao)
        self._release_retired_annotations()
        for annotations in self._world_annotations.values():
            for annotation in annotations:
                annotation.clear()
        for buffers in self._buffers.values():
            buffers.clear()
        self._buffers.clear()
        if self._grid is not None:
            self._grid.clear()
            self._grid = None
            self._grid_settings = None
        self._dirty.update(self._drawings)
        self._transform_updates.clear()
        self._position_updates.clear()
        self._settings_dirty.clear()
        GL.glUseProgram(0)
        for shader in (*self._shaders, *self._annotation_shaders.values()):
            GL.glDeleteProgram(shader.program)
        self._shaders.clear()
        self._annotation_shaders.clear()
        GL.glBindVertexArray(0)
        GL.glDeleteVertexArrays(1, [self._vao])
        self._vao = 0

    def _create_batch(self) -> BufferManager:
        return BufferManager(_dynamic_face_opacity=True, _line_point_priority=True)


class SceneDisplay:
    """Attach a Core scene as one independently managed viewport drawing."""

    def __init__(
        self, viewport: "Viewport | WgpuViewport", *, vectorsize: float = Config.vectorsize, annotation_selected: "Callable[[SceneAnnotation], bool] | None" = None
    ) -> None:
        self._viewport = viewport
        self._vectorsize = vectorsize
        self._annotation_selected = annotation_selected
        self._convert_extension = singledispatch(unsupported_drawing)
        self._source = object()
        self._scene: Scene | None = None
        self._drawings: dict[UUID, Drawing] = {}
        self._pick_colors: dict[tuple[int, int, int], UUID] = {}
        # Instance sets: the first pick ID, the number of instances, and the object.
        self._instance_ranges: list[tuple[int, int, UUID]] = []
        self._brep_topology: dict[UUID, _BrepTopologyVisibility] = {}
        self._snap_projection: MeshSnapProjection | None = None

    @property
    def scene(self) -> "Scene | None":
        """Return the attached Core Scene by identity."""
        return self._scene

    def register_drawing_converter[T: SceneObject](self, sceneobject_type: type[T], converter: "Callable[[T], Drawing | None]") -> None:
        """Register CPU drawing conversion for one type on this display."""
        self._convert_extension.register(sceneobject_type, converter)

    def attach(self, scene: "Scene | None") -> None:
        """Draw a Scene's geometry and annotations, or clear its drawing with None."""
        drawings = scene_drawings(scene, self._convert_extension, vectorsize=self._vectorsize) if scene is not None else {}
        annotations = tuple(self._annotation_drawing(entry, scene) for entry in scene.annotations if entry.item_guid in scene.item_store) if scene is not None else ()
        topology_by_guid = self._brep_topology if scene is self._scene else {}
        pick_colors: dict[tuple[int, int, int], UUID] = {}
        for index, (guid, drawing) in enumerate(drawings.items(), start=1):
            if (topology := topology_by_guid.get(guid)) is not None:
                topology.apply(drawing)
            red, green, blue = index.to_bytes(3, byteorder="big")
            drawing.instance_color = Color.from_rgb255(red, green, blue)
            pick_colors[red, green, blue] = guid
        # Each instance set takes a run of pick IDs after the drawings, one per instance.
        instance_ranges: list[tuple[int, int, UUID]] = []
        instance_sets: list[tuple[Instances, int]] = []
        start = len(drawings) + 1
        for target in visible_scene_objects(scene) if scene is not None else ():
            if isinstance(item := target.item, Instances):
                instance_ranges.append((start, len(item), target.guid))
                instance_sets.append((item, start))
                start += len(item)
        if start > 1 << 24:
            raise ValueError("A scene can pick at most 16,777,215 objects and instances.")
        self._viewport.set_drawings(self._source, drawings.values(), annotations=annotations)
        self._viewport.set_instances(self._source, instance_sets)
        self._scene = scene
        self._drawings = drawings
        self._pick_colors = pick_colors
        self._instance_ranges = instance_ranges
        self._brep_topology = topology_by_guid
        self._snap_projection = None

    def brep_topology_visibility(self, obj: "SceneObject") -> _BrepTopologyVisibility:
        """Return the transient edge and vertex flags for one BRep occurrence."""
        return self._brep_topology.setdefault(obj.guid, _BrepTopologyVisibility())

    def add_annotation(self, entry: "SceneAnnotation") -> None:
        """Draw a new annotation from the attached Scene."""
        scene = self._scene
        if scene is None or entry.scene is not scene:
            raise ValueError("The annotation must belong to the attached Scene.")
        self._viewport._append_world_annotation(self._source, self._annotation_drawing(entry, scene))

    def refresh_annotations(self) -> None:
        """Refresh the attached Scene's annotations without replacing geometry."""
        scene = self._scene
        if scene is not None:
            annotations = (self._annotation_drawing(entry, scene) for entry in scene.annotations if entry.item_guid in scene.item_store)
            self._viewport._set_world_annotations(self._source, annotations)

    def _annotation_drawing(self, entry: "SceneAnnotation", scene: "Scene") -> "WorldAnnotationRenderObject":
        drawing = create_annotation_render_object(entry, scene)
        drawing._selection_contains = self._annotation_selected
        return drawing

    def zoom_selected(self, guids: "Collection[UUID]") -> None:
        """Frame selected drawings and geometry under selected groups."""
        scene = self._scene
        if scene is not None:
            self._viewport.zoom_extents(
                drawing for guid, drawing in self._drawings.items() if guid in guids or any(parent.guid in guids for parent in scene.object(guid).ancestors)
            )

    def refresh_object_settings(self, obj: "SceneObject", attribute: str, *, settings_only: bool) -> bool:
        """Refresh the affected drawing settings and initialize any newly needed channels."""
        scene = self._scene
        if scene is None or obj.scene is not scene:
            raise ValueError("The object must belong to the attached Scene.")

        targets = (obj, *obj.descendants) if attribute == "show" else (obj,)
        updates: list[tuple[Drawing, bool, _DrawingSettings | None]] = []
        replacements: dict[UUID, Drawing] = {}
        for target in targets:
            drawing = self._drawings.get(target.guid)
            topology = self._brep_topology.get(target.guid)
            visible = target.show and all(ancestor.show for ancestor in target.ancestors)
            if not visible and attribute == "show":
                if drawing is not None and drawing.show:
                    updates.append((drawing, False, None))
                continue
            if not visible and drawing is None:
                continue
            if drawing is not None and (settings := _drawing_settings(target, topology) if settings_only else None) is not None and settings.has_channels(drawing):
                updates.append((drawing, visible, settings))
            elif (replacement := scene_drawing(scene, target, self._convert_extension, vectorsize=self._vectorsize)) is not None:
                if topology is not None:
                    topology.apply(replacement)
                replacement.show = visible
                replacement.is_selected = drawing.is_selected if drawing is not None else False
                replacements[target.guid] = replacement

        # Prepare all conversions before touching the live drawing. A failed
        # reveal can then leave the previous representation and pick IDs intact.
        for drawing, visible, settings in updates:
            drawing.show = visible
            if settings is not None:
                settings.apply(drawing)
        if replacements:
            self._replace_object_drawings(scene, replacements)
            return True
        self._viewport.update_settings(self._source, [drawing for drawing, _, _ in updates])
        return False

    def _replace_object_drawings(self, scene: "Scene", replacements: "dict[UUID, Drawing]") -> None:
        if self._snap_projection is not None and self._snap_projection.guid in replacements:
            self._snap_projection = None
        for guid, drawing in replacements.items():
            if (previous := self._drawings.get(guid)) is not None:
                drawing.instance_color = previous.instance_color
            else:
                red, green, blue = (len(self._pick_colors) + 1).to_bytes(3, byteorder="big")
                drawing.instance_color = Color.from_rgb255(red, green, blue)
                self._pick_colors[red, green, blue] = guid
            self._drawings[guid] = drawing

        # Keep box selection and equal-depth drawing in Scene order even when
        # an initially hidden object acquires a pick ID after attachment.
        order = {obj.guid: index for index, obj in enumerate(scene.objects)}
        self._drawings = dict(sorted(self._drawings.items(), key=lambda item: order.get(item[0], len(order))))
        self._pick_colors = dict(sorted(self._pick_colors.items(), key=lambda item: order.get(item[1], len(order))))
        self._viewport._set_geometry(self._source, self._drawings.values())

    def pick(self, x: int, y: int) -> "SceneObject | None":
        """Resolve the hit at a logical viewport pixel in the attached Scene."""
        hit = self.pick_instance(x, y)
        return hit[0] if hit is not None else None

    def pick_instance(self, x: int, y: int) -> "tuple[SceneObject, int | None] | None":
        """Resolve the hit at a logical viewport pixel, with the instance index for instance sets."""
        if self._scene is None or not (self._pick_colors or self._instance_ranges):
            return None
        color = self._viewport.pick_color(x, y)
        if color is None:
            return None
        if (guid := self._pick_colors.get(color)) is not None:
            obj = self._scene.object_store.get(guid)
            return (obj, None) if obj is not None else None
        red, green, blue = color
        found = self._instance_at((red << 16) | (green << 8) | blue)
        if found is None:
            return None
        guid, index = found
        obj = self._scene.object_store.get(guid)
        return (obj, index) if obj is not None else None

    def _instance_at(self, pick_id: int) -> "tuple[UUID, int] | None":
        for start, count, guid in self._instance_ranges:
            if start <= pick_id < start + count:
                return guid, pick_id - start
        return None

    def pick_box(self, start: QPoint, end: QPoint) -> "tuple[SceneObject, ...]":
        """Resolve contained or intersecting drawings in Scene order."""
        if self._scene is None or not self._pick_colors:
            return ()
        regions = [QRect(start, end).normalized()]
        if start.x() <= end.x():
            regions.append(self._viewport.rect())
        inside, *full = self._viewport._pick_pixels(*regions)
        colors = _window_instance_colors(self._pick_colors, inside, full[0] if full else None)
        objects = self._scene.object_store
        picked = [obj for color, guid in self._pick_colors.items() if color in colors and (obj := objects.get(guid)) is not None]
        if self._instance_ranges and inside.size:
            # An instance set is picked as a whole when any of its instances lies inside the box.
            ids = set(((inside[:, 0].astype(np.uint32) << 16) | (inside[:, 1].astype(np.uint32) << 8) | inside[:, 2]).tolist())
            for start, count, guid in self._instance_ranges:
                if any(start <= pick_id < start + count for pick_id in ids) and (obj := objects.get(guid)) is not None:
                    picked.append(obj)
        return tuple(picked)

    def query_snap_context_at(self, cursor: tuple[float, float], radius: float) -> SnapQuery:
        """Find the current discrete snap using the native color and depth pass."""
        viewport = self._viewport
        if self._scene is None or not self._pick_colors or not viewport.isValid():
            return SnapQuery()
        area = QRect(QPoint(floor(cursor[0] - radius), floor(cursor[1] - radius)), QPoint(ceil(cursor[0] + radius), ceil(cursor[1] + radius)))
        area = area.intersected(viewport.rect())
        if area.isEmpty():
            return SnapQuery()
        colors, depths = viewport._acquire_snap_buffers(area)
        # Scene IDs are assigned consecutively starting at 1. Zero is the
        # background and the default ID of direct, non-pickable drawing.
        red, green, blue = colors.astype(np.uint32).transpose(2, 0, 1)
        ids = (red << 16) + (green << 8) + blue
        valid = (ids > 0) & (ids <= len(self._pick_colors))
        if not valid.any():
            return SnapQuery()
        y, x = np.ogrid[: area.height(), : area.width()]
        distances = (x + area.x() + 0.5 - cursor[0]) ** 2 + (y + area.y() + 0.5 - cursor[1]) ** 2
        row, column = np.unravel_index(np.argmin(np.where(valid, distances, np.inf)), valid.shape)
        color = tuple(int(channel) for channel in colors[row, column])
        guid = self._pick_colors.get((color[0], color[1], color[2]))
        obj = self._scene.object_store.get(guid) if guid is not None else None
        if obj is None:
            return SnapQuery()
        object_pixels = ids == ids[row, column]
        origin = area.x(), area.y()
        if isinstance(obj, MeshObject):
            winner = self._mesh_projection(obj).nearest(cursor, radius, origin, depths, object_pixels)
            return SnapQuery(winner, _guide_object_guid=obj.guid)
        if not isinstance(obj, (GeometryObject, GraphObject)):
            return SnapQuery()

        width, height = viewport.width(), viewport.height()
        camera = viewport.camera
        matrix = camera.projection(width, height).astype(float64) @ camera.viewworld().astype(float64)
        return _query_snaps(
            (obj,),
            cursor,
            radius=radius,
            project=lambda point: _project_world_point(point, matrix, width, height),
            is_visible=lambda point: _is_point_visible(point.x, point.y, point.depth, origin, depths, object_pixels),
            include_viewport_points=True,
        )

    def snap_guides(self, guid: "UUID") -> "tuple[QPointF, ...]":
        obj = self._scene.object_store.get(guid) if self._scene is not None else None
        return self._mesh_projection(obj).guides if isinstance(obj, MeshObject) else ()

    def _mesh_projection(self, obj: MeshObject) -> MeshSnapProjection:
        size = self._viewport.width(), self._viewport.height()
        camera = self._viewport.camera
        matrix = camera.projection(*size).astype(float64) @ camera.viewworld().astype(float64)
        projection = self._snap_projection
        if projection is None or projection.guid != obj.guid:
            self._snap_projection = projection = MeshSnapProjection(obj, matrix, size)
        else:
            projection.set_view(matrix, size)
        return projection

    def refresh_transforms(self, targets: "Iterable[SceneObject]") -> None:
        """Queue new world transforms for the supplied scene objects."""
        changed = []
        for target in targets:
            if target.scene is self._scene and (drawing := self._drawings.get(target.guid)) is not None:
                drawing.transformation = target.worldtransformation
                changed.append(drawing)
        if changed:
            self._snap_projection = None
            self._viewport.update_transforms(self._source, changed)

    def refresh_mesh_vertex(self, mesh: "Mesh", vertex: int) -> bool:
        """Update all drawings of the edited mesh when their vertex rows are stable."""
        if self._scene is None:
            return False
        targets = {obj.guid: obj for obj in self._scene.objects if obj.item_guid == mesh.guid}
        drawings = [self._drawings[guid] for guid in targets if guid in self._drawings]
        if any(drawing._mesh_vertices is None for drawing in drawings):
            return False

        x, y, z = mesh.vertex_coordinates(vertex)
        position = x, y, z
        for drawing in drawings:
            rows = drawing.move_vertex(vertex, position)
            self._viewport.update_positions(self._source, drawing, rows, position)
        projection = self._snap_projection
        if projection is not None and isinstance(target := targets.get(projection.guid), MeshObject):
            projection.move_vertex(vertex, position, target.worldtransformation)

        for annotation in self._viewport._world_annotations.get(self._source, ()):
            if isinstance(annotation, DistanceDimensionRenderObject) and any(
                isinstance(anchor, ComponentAnchor) and anchor.object_guid in targets for anchor in (annotation.dimension.start, annotation.dimension.end)
            ):
                annotation.refresh_annotation_bounds()
        return True

    def set_selected(self, guids: "Iterable[UUID]") -> None:
        """Reflect current selection in the drawing settings."""
        if self._scene is None:
            return
        selected = set(guids)
        changed = []
        for guid, drawing in self._drawings.items():
            obj = self._scene.object_store.get(guid)
            active = obj is not None and (guid in selected or any(ancestor.guid in selected for ancestor in obj.ancestors))
            if drawing.is_selected != active:
                drawing.is_selected = active
                changed.append(drawing)
        self._viewport.update_settings(self._source, changed)
