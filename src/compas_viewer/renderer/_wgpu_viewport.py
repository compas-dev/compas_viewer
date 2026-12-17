"""Standalone Qt viewport that draws with wgpu, through pygfx."""

from dataclasses import dataclass
from dataclasses import field
from typing import TYPE_CHECKING
from typing import cast

import numpy as np
import pygfx as gfx
import wgpu
from pygfx.renderers.wgpu.engine.update import ensure_wgpu_object
from PySide6.QtCore import QPoint
from PySide6.QtCore import QRect
from PySide6.QtCore import Qt
from PySide6.QtCore import Signal
from PySide6.QtGui import QImage
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QWidget

from compas.colors import Color
from compas_viewer.scene.gridobject import GridObject

from ._drawing_data import Drawing
from ._viewport import ViewportBase
from ._wgpu_batch import BatchObject
from ._wgpu_batch import FaceMaterial
from ._wgpu_batch import LineMaterial
from ._wgpu_batch import PointMaterial
from ._wgpu_batch import WgpuBatch

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Hashable

    from numpy.typing import NDArray
    from PySide6.QtGui import QCloseEvent
    from PySide6.QtGui import QPaintEvent

    from compas_viewer.config import RendererConfig
    from compas_viewer.state import ViewerState

# OpenGL clip space has depths from -w to w, WebGPU from 0 to w.
_CLIP_DEPTH = np.array([[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 0.5, 0.5], [0, 0, 0, 1]], dtype=np.float64)


class _Camera(gfx.Camera):
    """Pass the viewer camera's matrices to pygfx unchanged."""

    def __init__(self) -> None:
        super().__init__()
        self._projection = np.eye(4)

    def set_matrices(self, view: "NDArray[np.floating]", projection: "NDArray[np.floating]") -> None:
        self.world.matrix = np.linalg.inv(view.astype(np.float64))
        self._projection = _CLIP_DEPTH @ projection.astype(np.float64)
        self.flag_update()

    def _update_projection_matrix(self) -> "NDArray[np.float64]":
        return self._projection


@dataclass(slots=True)
class _BatchObjects:
    """The pygfx objects that draw one batch, grouped by when they are shown."""

    batch: WgpuBatch
    all: list[BatchObject] = field(default_factory=list)
    opaque_faces: list[BatchObject] = field(default_factory=list)
    translucent_faces: list[BatchObject] = field(default_factory=list)
    pick_faces: list[BatchObject] = field(default_factory=list)
    measurement: list[BatchObject] = field(default_factory=list)


class WgpuViewport(ViewportBase, QWidget):  # pyright: ignore[reportIncompatibleMethodOverride]
    """Display batches with wgpu instead of OpenGL.

    Each Qt paint event renders offscreen and paints the image, so overlays
    compose with the scene and Qt alone decides when to draw.

    World annotations, and the priority of point markers over line ends, are
    not drawn yet.

    """

    mouse_released = Signal(object)
    mouse_moved = Signal(object)
    selection_box_released = Signal(QPoint, QPoint)
    camera_changed = Signal()
    frameSwapped = Signal()

    def __init__(
        self,
        *,
        lighted: bool = False,
        state: "ViewerState | None" = None,
        _automatic_background: "Callable[[], Color] | None" = None,
        _preview_startup: bool = True,
    ) -> None:
        super().__init__(lighted=lighted, state=state, _automatic_background=_automatic_background, _preview_startup=_preview_startup)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._released = False
        self._renderer: gfx.WgpuRenderer | None = None
        self._renderer_size = (0, 0)
        self._target: gfx.Texture | None = None
        self._pick_renderer: gfx.WgpuRenderer | None = None
        self._pick_size = (0, 0, 1)
        self._gfx_camera = _Camera()

        self._opaque_faces = FaceMaterial()
        self._translucent_faces = FaceMaterial(translucent=True)
        self._lines = LineMaterial(alpha_mode="auto")
        self._points = PointMaterial(alpha_mode="auto")
        self._grid_lines = LineMaterial(alpha_mode="blend", depth_write=False)
        self._display_materials = (self._opaque_faces, self._translucent_faces, self._lines, self._points)
        self._pick_faces = FaceMaterial(pick=True)
        self._pick_lines = LineMaterial(pick=True, alpha_mode="solid")
        self._pick_points = PointMaterial(pick=True, alpha_mode="solid")
        self._measurement_points = PointMaterial(pick=True, alpha_mode="solid")
        self._measurement_points.set(measurement=True)

        self._background = gfx.BackgroundMaterial("#000")
        self._display_root = gfx.Scene()
        self._display_root.add(gfx.Background(None, self._background))
        self._pick_root = gfx.Scene()
        self._groups: dict[Hashable, _BatchObjects] = {}
        self._grid: gfx.WorldObject | None = None
        self._grid_settings: tuple[str, tuple[float, int, float, int], bool, tuple[float, float, float, float]] | None = None

    def isValid(self) -> bool:
        """Return whether the viewport can draw."""
        return not self._released

    def grabFramebuffer(self) -> QImage:
        """Render the current view to an image in physical pixels."""
        return self._render_image().convertToFormat(QImage.Format.Format_RGB32)

    def paintEvent(self, event: "QPaintEvent") -> None:
        """Render and paint the scene, then let overlays follow it."""
        if self._released:
            return
        painter = QPainter(self)
        painter.drawImage(self.rect(), self._render_image())
        painter.end()
        self.frameSwapped.emit()

    def closeEvent(self, event: "QCloseEvent") -> None:
        """Release the viewport's GPU resources."""
        self._release_gl()
        super().closeEvent(event)

    def _create_batch(self) -> WgpuBatch:
        return WgpuBatch()

    def _render_image(self) -> QImage:
        """Render the scene at physical resolution and download it."""
        ratio = self.devicePixelRatioF()
        size = round(self.width() * ratio), round(self.height() * ratio)
        if self._released or not all(size):
            return QImage()
        if self._renderer is None or self._renderer_size != size:
            self._renderer_size = size
            self._target = gfx.Texture(dim=2, size=(*size, 1), format="rgba8unorm", usage=wgpu.TextureUsage.COPY_SRC)
            self._renderer = gfx.WgpuRenderer(self._target, pixel_scale=1, enable_events=False)
        self._sync_scene()
        self._sync_display()
        # The texture has no logical size of its own; give screen-space sizes the widget's.
        self._gfx_camera.set_view_offset(self.width(), self.height(), 0, 0, self.width(), self.height())
        try:
            self._renderer.render(self._display_root, self._gfx_camera)
        finally:
            self._gfx_camera.clear_view_offset()
        # The renderer's own snapshot would convert the colors, see `_wgpu_batch`.
        texture = {"texture": ensure_wgpu_object(self._target), "origin": (0, 0, 0)}
        layout = {"bytes_per_row": 4 * size[0], "rows_per_image": size[1]}
        pixels = self._renderer.device.queue.read_texture(texture, layout, (*size, 1))
        # QImage keeps a reference to the buffer. The scene is opaque, so Qt need not blend.
        return QImage(pixels, *size, 4 * size[0], QImage.Format.Format_RGBX8888)

    def _sync_scene(self) -> None:
        """Upload changed drawings and mirror the batches as pygfx objects."""
        self._upload_drawings()
        # Nothing draws annotations yet, so retired ones hold no GPU resources.
        self._retired_annotations.clear()
        for source, group in tuple(self._groups.items()):
            if self._buffers.get(source) is not group.batch:
                for obj in group.all:
                    if obj.parent is not None:
                        obj.parent.remove(obj)
                del self._groups[source]
        for source, batch in self._buffers.items():
            if source not in self._groups:
                assert isinstance(batch, WgpuBatch)
                self._groups[source] = self._create_objects(batch)
        width, height = self.width(), self.height()
        self._gfx_camera.set_matrices(self.camera.viewworld(), self.camera.projection(width, height))

    def _create_objects(self, batch: WgpuBatch) -> _BatchObjects:
        group = _BatchObjects(batch)

        def add(root: gfx.Scene, geometry: gfx.Geometry, material: gfx.Material, order: int) -> BatchObject:
            obj = BatchObject(geometry, material, render_order=order)
            root.add(obj)
            group.all.append(obj)
            return obj

        for channel in ("_frontfaces_data", "_backfaces_data"):
            if (geometry := batch.geometries.get(channel)) is not None:
                group.opaque_faces.append(add(self._display_root, geometry, self._opaque_faces, 0))
                group.translucent_faces.append(add(self._display_root, geometry, self._translucent_faces, 3))
                group.pick_faces.append(add(self._pick_root, geometry, self._pick_faces, 0))
        if (geometry := batch.geometries.get("_lines_data")) is not None:
            add(self._display_root, geometry, self._lines, 1)
            add(self._pick_root, geometry, self._pick_lines, 1)
        if (geometry := batch.geometries.get("_points_data")) is not None:
            add(self._display_root, geometry, self._points, 2)
            add(self._pick_root, geometry, self._pick_points, 2)
        if batch.measurement_geometry is not None:
            group.measurement.append(add(self._pick_root, batch.measurement_geometry, self._measurement_points, 2))
        return group

    def _sync_display(self) -> None:
        """Apply the render mode, selection colors, background and grid."""
        config = self._state.config.renderer if self._state is not None else None
        mode = self.rendermode
        selection = config.selectioncolor if config is not None else Color.yellow()
        for material in self._display_materials:
            material.opacity = config.ghostopacity if mode == "ghosted" and config is not None else 1.0
            material.set(
                selection_color=selection.rgba,
                selection_contrast=selection.contrast.rgba,
                use_contrast=mode != "wireframe",
                lighted=mode == "lighted",
                orthographic=self.view != "perspective",
            )
        for group in self._groups.values():
            for obj in group.opaque_faces:
                obj.visible = mode not in {"wireframe", "ghosted"}
            for obj in group.translucent_faces:
                obj.visible = mode == "ghosted" or (mode != "wireframe" and group.batch.has_translucent_faces)
        # pygfx converts this color to linear light, so start from what that undoes.
        background = gfx.Color.from_physical(*self.backgroundcolor.rgb)
        if self._background.color_bottom_left != background:
            self._background.set_colors(background)
        self._sync_grid(config)

    def _sync_grid(self, config: "RendererConfig | None") -> None:
        if config is None or not config.show_grid:
            if self._grid is not None:
                self._grid.visible = False
            return
        settings = (config.gridmode, config.gridsize, config.show_gridz, config.gridcolor.rgba)
        if self._grid is None or settings != self._grid_settings:
            if self._grid is not None:
                self._display_root.remove(self._grid)
            source = GridObject(gridmode=config.gridmode, framesize=config.gridsize, show_framez=config.show_gridz, linecolor=config.gridcolor)
            batch = WgpuBatch()
            batch.add_object(Drawing(_lines_data=source._read_lines_data(), show_lines=True))
            batch.create_buffers()
            # The grid is a backdrop: it never hides geometry.
            grid = BatchObject(batch.geometries["_lines_data"], self._grid_lines, render_order=-1)
            self._display_root.add(grid)
            self._grid, self._grid_settings = grid, settings
        self._grid.visible = True

    def _read_instances(self, areas: list[QRect], *, measurement: bool = False) -> "list[tuple[NDArray[np.uint8], NDArray[np.float32]]]":
        """Draw the ID pass at logical resolution and read colors and depths per area."""
        size = self.width(), self.height(), 1
        renderer = self._pick_renderer
        if renderer is None or self._pick_size != size:
            self._pick_size = size
            self._pick_renderer = renderer = gfx.WgpuRenderer(gfx.Texture(dim=2, size=size, format="rgba8unorm"), pixel_scale=1, ppaa="none", enable_events=False)
        self._sync_scene()
        self._pick_lines.set(measurement=measurement)
        for group in self._groups.values():
            for obj in group.pick_faces:
                obj.visible = self.rendermode != "wireframe"
            for obj in group.measurement:
                obj.visible = measurement
        renderer.render(self._pick_root, self._gfx_camera)

        # pygfx only exposes single pick pixels, so regions come straight from its pick texture.
        texture = renderer._blender.get_texture("pick")
        results = []
        for area in areas:
            width, height = area.width(), area.height()
            if area.isEmpty() or texture is None:
                results.append((np.zeros((0, 0, 3), dtype=np.uint8), np.ones((0, 0), dtype=np.float32)))
                continue
            source = {"texture": texture, "origin": (area.x(), area.y(), 0)}
            data = renderer.device.queue.read_texture(source, {"bytes_per_row": 8 * width, "rows_per_image": height}, (width, height, 1))
            packed = np.frombuffer(cast("memoryview", data), dtype="<u2").reshape(height, width, 4).astype(np.uint32)
            ids = packed[..., 0] | packed[..., 1] << 16
            colors = np.stack((ids >> 16, ids >> 8, ids), axis=-1).astype(np.uint8)
            depths = (packed[..., 2] | packed[..., 3] << 16).view(np.float32)
            results.append((colors, np.where(packed.any(axis=-1), depths, np.float32(1.0))))
        return results

    def _pick_pixels(self, *regions: QRect) -> "list[NDArray[np.uint8]]":
        areas = [region.intersected(self.rect()) for region in regions]
        if not self.isValid() or all(area.isEmpty() for area in areas):
            return [np.empty((0, 3), dtype=np.uint8) for _ in regions]
        return [colors.reshape(-1, 3) for colors, _ in self._read_instances(areas)]

    def _acquire_snap_buffers(self, area: QRect) -> "tuple[NDArray[np.uint8], NDArray[np.float32]]":
        return self._read_instances([area], measurement=True)[0]

    def _release_gl(self) -> None:
        """Drop the GPU resources.

        The name matches the OpenGL backend's hook. A released viewport cannot
        draw again.

        """
        if self._released:
            return
        self._released = True
        self._renderer = self._pick_renderer = None
        self._groups.clear()
        self._display_root.clear()
        self._pick_root.clear()
        for batch in self._buffers.values():
            batch.clear()
        self._buffers.clear()
        self._dirty.update(self._drawings)
        self._grid = None
