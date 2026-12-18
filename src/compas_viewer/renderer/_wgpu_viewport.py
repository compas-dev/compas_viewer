"""Standalone Qt viewport that draws with wgpu, through pygfx."""

import atexit
import os
import sys
import weakref
from dataclasses import dataclass
from dataclasses import field
from typing import TYPE_CHECKING
from typing import cast

import numpy as np
import pygfx as gfx
import wgpu
from pygfx.renderers.wgpu import get_shared
from pygfx.renderers.wgpu.engine.update import ensure_wgpu_object
from PySide6.QtCore import QPoint
from PySide6.QtCore import QRect
from PySide6.QtCore import Qt
from PySide6.QtCore import QTimer
from PySide6.QtCore import Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtGui import QImage
from rendercanvas import BaseRenderCanvas
from rendercanvas.qt import QRenderWidget

from compas.colors import Color
from compas_viewer.scene.gridobject import GridObject
from compas_viewer.scene.instances import Instances

from ._drawing_data import Drawing
from ._viewport import ViewportBase
from ._wgpu_batch import BatchObject
from ._wgpu_batch import FaceMaterial
from ._wgpu_batch import InstancedObject
from ._wgpu_batch import InstanceShadow
from ._wgpu_batch import LineMaterial
from ._wgpu_batch import PointMaterial
from ._wgpu_batch import ShadowCatcher
from ._wgpu_batch import ShadowCatcherMaterial
from ._wgpu_batch import WgpuBatch
from ._wgpu_batch import instanced_geometry
from ._wgpu_batch import studio_environment

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Hashable
    from collections.abc import Iterable

    from numpy.typing import NDArray
    from PySide6.QtGui import QCloseEvent
    from PySide6.QtGui import QShowEvent

    from compas_viewer.config import RendererConfig
    from compas_viewer.state import ViewerState


# The render modes that light faces with pygfx's own shading, and its lighting model for each.
_LIGHTING = {"pygfx": "phong", "realistic": "pbr"}


def _present_method() -> str:
    """Choose how frames reach the screen.

    Presenting to the widget's native window avoids downloading every frame.
    rendercanvas defaults Qt to copying a bitmap because presenting to screen
    is unreliable on Linux (Wayland, surface handles), so Linux keeps that.
    Qt platforms without native windows, such as ``offscreen``, have no surface
    to present to on any system. ``COMPAS_VIEWER_WGPU_PRESENT`` overrides the choice.
    """
    method = os.environ.get("COMPAS_VIEWER_WGPU_PRESENT")
    if method in {"screen", "bitmap"}:
        return method
    if QGuiApplication.platformName() in {"offscreen", "minimal"}:
        return "bitmap"
    return "bitmap" if sys.platform.startswith("linux") else "screen"


_live_viewports: "weakref.WeakSet[WgpuViewport]" = weakref.WeakSet()


@atexit.register
def _release_live_viewports() -> None:
    """Close viewports that were never closed, while Python is still alive.

    A rendercanvas widget that is not closed leaves Qt events holding Python
    objects, which Qt destroys after the interpreter has finalized: Python
    crashes or hangs on exit.
    """
    for viewport in tuple(_live_viewports):
        viewport._release_gl()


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
    all: list[gfx.WorldObject] = field(default_factory=list)
    opaque_faces: list[BatchObject] = field(default_factory=list)
    translucent_faces: list[BatchObject] = field(default_factory=list)
    pick_faces: list[BatchObject] = field(default_factory=list)
    measurement: list[BatchObject] = field(default_factory=list)
    shadow: gfx.Mesh | None = None


@dataclass
class _InstanceObjects:
    """The pygfx objects that draw one instance set."""

    instances: "Instances"
    geometry: gfx.Geometry
    opaque: InstancedObject
    translucent: InstancedObject
    pick: InstancedObject
    shadow: InstanceShadow
    translucent_rows: bool = False

    @property
    def all(self) -> "tuple[gfx.WorldObject, ...]":
        return (self.opaque, self.translucent, self.pick, self.shadow)


class WgpuViewport(ViewportBase, QRenderWidget):  # pyright: ignore[reportIncompatibleMethodOverride]
    """Display batches with wgpu instead of OpenGL.

    Frames are presented through rendercanvas's Qt widget, straight to the
    widget's native window where the platform allows it (see `_present_method`).
    Picking, snapping and grabbing render offscreen, since they need pixels
    on the CPU anyway.

    World annotations, and the priority of point markers over line ends, are
    not drawn yet.

    """

    mouse_released = Signal(object)
    mouse_moved = Signal(object)
    selection_box_released = Signal(QPoint, QPoint)
    camera_changed = Signal()
    frameSwapped = Signal()

    #: The render modes this viewport draws: OpenGL's, then pygfx's own look and a realistic one.
    render_modes = ("shaded", "lighted", "ghosted", "wireframe", "pygfx", "realistic")

    def __init__(
        self,
        *,
        lighted: bool = False,
        state: "ViewerState | None" = None,
        _automatic_background: "Callable[[], Color] | None" = None,
        _preview_startup: bool = True,
    ) -> None:
        present_method = _present_method()
        super().__init__(
            lighted=lighted,
            state=state,
            _automatic_background=_automatic_background,
            _preview_startup=_preview_startup,
            present_method=present_method,
            update_mode="ondemand",
            # rendercanvas caps on-demand drawing at 30 fps; leave pacing to vsync.
            max_fps=1000,
            vsync=True,
        )
        self._presents_to_screen = present_method == "screen"
        # The viewer owns the viewport's lifetime, not Qt.
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._released = False
        self._screen_renderer: gfx.WgpuRenderer | None = None
        self._renderer: gfx.WgpuRenderer | None = None
        self._renderer_size = (0, 0)
        self._target: gfx.Texture | None = None
        self._pick_renderer: gfx.WgpuRenderer | None = None
        self._pick_size = (0, 0, 1)
        self._gfx_camera = _Camera()

        self._opaque_faces = FaceMaterial()
        self._translucent_faces = FaceMaterial(translucent=True)
        # The realistic look reflects a studio, as well as being lit by it.
        self._opaque_faces.env_map = self._translucent_faces.env_map = studio_environment()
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
        # Lights for the pygfx and realistic render modes. They follow the camera, see `_sync_lights`.
        # The pygfx look is pygfx's usual setup: its default ambient light and a headlight.
        self._headlight = gfx.DirectionalLight()
        self._pygfx_lights = gfx.Group(visible=False)
        self._pygfx_lights.add(gfx.AmbientLight(), self._headlight)
        # The realistic look has a key light from the upper left and a fill light from the right.
        self._key_light = gfx.DirectionalLight(cast_shadow=True)
        self._fill_light = gfx.DirectionalLight()
        self._key_light.intensity, self._fill_light.intensity = 1.8, 0.35
        shadow = self._key_light.shadow
        assert shadow is not None
        # COMPAS scenes are full of open surfaces, which only cast shadows without culling.
        shadow.cull_mode = "none"
        shadow.bias = 0.003
        self._key_shadow = shadow
        self._realistic_lights = gfx.Group(visible=False)
        # The studio environment gives the soft light, so there is no ambient light.
        self._realistic_lights.add(self._key_light, self._fill_light)
        # The key light's shadows fall on the scene and on a ground that shows nothing else.
        self._ground_material = ShadowCatcherMaterial()
        self._ground = ShadowCatcher(None, self._ground_material)
        self._shadow_casters = gfx.Group()
        self._realistic_lights.add(self._ground, self._shadow_casters)
        self._shadow_caster_material = gfx.MeshBasicMaterial(opacity=0.0, alpha_mode="blend", depth_write=False)
        self._display_root.add(self._pygfx_lights, self._realistic_lights)
        self._pick_root = gfx.Scene()
        self._groups: dict[Hashable, _BatchObjects] = {}
        # Instance sets per source: their GPU geometry and the objects that draw it.
        self._instance_objects: dict[Hashable, list[_InstanceObjects]] = {}
        self._shadow_bounds: tuple[NDArray[np.float64], float] = (np.zeros(3), 1.0)
        self._grid: gfx.WorldObject | None = None
        self._grid_settings: tuple[str, tuple[float, int, float, int], bool, tuple[float, float, float, float]] | None = None
        self.request_draw(self._render_to_canvas)
        _live_viewports.add(self)

    def isValid(self) -> bool:
        """Return whether the viewport can draw."""
        return not self._released

    def grabFramebuffer(self) -> QImage:
        """Render the current view to an image in physical pixels."""
        return self._render_image().convertToFormat(QImage.Format.Format_RGB32)

    def showEvent(self, event: "QShowEvent") -> None:
        """Create the canvas renderer once the widget has a window to draw in."""
        if self._screen_renderer is None and not self._released:
            self._screen_renderer = renderer = gfx.WgpuRenderer(self, pixel_scale=1, enable_events=False)
            # Our shaders write display values, like OpenGL does, see `_wgpu_batch`.
            # So the output must not be encoded to sRGB a second time.
            context = cast("wgpu.GPUCanvasContext", self.get_context("wgpu"))
            shared = get_shared()
            assert shared is not None
            target_format = context.get_preferred_format(cast("wgpu.GPUAdapter", shared.adapter))
            if target_format.endswith("-srgb"):
                context.configure(device=renderer.device, format=target_format.removesuffix("-srgb"))
            else:
                renderer.gamma_correction = 2.2  # undo pygfx's fallback encoding
        parent = self.parentWidget()
        if self._presents_to_screen and parent is not None and self._selection_box.parentWidget() is self:
            # macOS paints no child widgets over a natively presented surface,
            # so the selection rectangle is drawn by the parent instead.
            self._selection_box.setParent(parent)
        super().showEvent(event)

    def _render_to_canvas(self) -> None:
        """Render the scene to the canvas; rendercanvas presents it."""
        if self._released or self._screen_renderer is None:
            return
        self._sync_scene()
        self._sync_display()
        self._screen_renderer.render(self._display_root, self._gfx_camera)
        # Overlays are repainted after the scene, as after an OpenGL swap.
        QTimer.singleShot(0, self.frameSwapped.emit)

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

    def set_instances(self, source: "Hashable", instances: "Iterable[tuple[Instances, int]]") -> None:
        """Draw instance sets from their own arrays, each set in one instanced call."""
        entries = tuple(instances)
        for mirror in self._instance_objects.pop(source, ()):
            for obj in mirror.all:
                if obj.parent is not None:
                    obj.parent.remove(obj)
        mirrored = []
        for item, first_pick_id in entries:
            geometry = instanced_geometry(item, first_pick_id)
            mirror = _InstanceObjects(
                item,
                geometry,
                InstancedObject(geometry, self._opaque_faces, render_order=0),
                InstancedObject(geometry, self._translucent_faces, render_order=3),
                InstancedObject(geometry, self._pick_faces, render_order=0),
                InstanceShadow(item, self._shadow_caster_material),
                bool((item.colors[:, 3] < 1.0).any()),
            )
            self._display_root.add(mirror.opaque, mirror.translucent)
            self._pick_root.add(mirror.pick)
            self._shadow_casters.add(mirror.shadow)
            mirrored.append(mirror)
            item._listen(self)
        if mirrored:
            self._instance_objects[source] = mirrored
        super().set_instances(source, entries)

    def _instances_changed(self, item: "Instances", rows: "slice | NDArray[np.intp] | None") -> None:
        """Upload the rows of an instance set that changed."""
        if rows is None:
            start, stop = 0, len(item)
        elif isinstance(rows, slice):
            start, stop, _ = rows.indices(len(item))
        else:
            rows = np.asarray(rows)
            if not rows.size:
                return
            start, stop = int(rows.min()), int(rows.max()) + 1
        if stop <= start:
            return
        for entries in self._instance_objects.values():
            for mirror in entries:
                if mirror.instances is item:
                    for name in ("transforms", "colors", "visible"):
                        getattr(mirror.geometry, name).update_range(start, stop - start)
                    mirror.shadow.update_rows(item, start, stop)
                    mirror.translucent_rows = bool((item.colors[:, 3] < 1.0).any())
        self.update()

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
        lighting = _LIGHTING.get(mode, "")
        self._opaque_faces.lighting = self._translucent_faces.lighting = lighting
        self._pygfx_lights.visible = mode == "pygfx"
        self._realistic_lights.visible = mode == "realistic"
        if mode == "realistic":
            self._sync_shadows()
        if lighting:
            self._sync_lights()
        for entries in self._instance_objects.values():
            for mirror in entries:
                mirror.opaque.visible = mode not in {"wireframe", "ghosted"}
                mirror.translucent.visible = mode == "ghosted" or (mode != "wireframe" and mirror.translucent_rows)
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

    def _sync_shadows(self) -> None:
        """Keep a world-space copy of each batch's opaque faces for the shadow pass, and fit the ground."""
        lower, upper = np.full(3, np.inf), np.full(3, -np.inf)
        for group in self._groups.values():
            geometry = group.batch.shadow_geometry()
            if group.shadow is not None and group.shadow.geometry is not geometry:
                self._shadow_casters.remove(group.shadow)
                group.all.remove(group.shadow)
                group.shadow = None
            if geometry is None:
                continue
            if group.shadow is None:
                group.shadow = gfx.Mesh(geometry, self._shadow_caster_material)
                group.shadow.cast_shadow = True
                self._shadow_casters.add(group.shadow)
                group.all.append(group.shadow)
            positions = geometry.positions.data
            lower, upper = np.minimum(lower, positions.min(axis=0)), np.maximum(upper, positions.max(axis=0))
        for entries in self._instance_objects.values():
            for mirror in entries:
                item = mirror.instances
                shown = item.visible > 0.5
                if not shown.any():
                    continue
                # Each instance's origin, widened by the shape's own reach.
                origins = item.transformations[shown, :3, 3]
                scale = float(np.abs(item.transformations[shown, :3, :3]).sum(axis=2).max())
                reach = float(np.abs(item.vertices).max()) * scale
                lower = np.minimum(lower, origins.min(axis=0) - reach)
                upper = np.maximum(upper, origins.max(axis=0) + reach)
        if not np.isfinite(lower).all():
            self._ground.visible = False
            return
        center = (lower + upper) / 2
        radius = max(float(np.linalg.norm(upper - lower)) / 2, 1e-3)
        self._shadow_bounds = (center, radius)
        self._ground.visible = True
        # Objects usually stand on the XY plane; the ground goes there, or under the lowest object.
        self._ground_material.place((float(center[0]), float(center[1]), min(0.0, float(lower[2]))), 4.0 * radius)

    def _sync_lights(self) -> None:
        """Point the headlight along the view, the key light from above left and the fill light opposite."""
        view = self.camera.viewworld()
        right, up, back = (np.asarray(view[i][:3], dtype=np.float64) for i in range(3))
        directions = ((self._headlight, back), (self._key_light, back + 0.6 * up - 0.7 * right), (self._fill_light, 0.5 * back - 0.2 * up + right))
        center, radius = self._shadow_bounds
        for light, direction in directions:
            # A directional light shines from its position towards its target.
            light.target.local.position = center
            light.local.position = center + 2.0 * radius * direction / np.linalg.norm(direction)
        # The key light's shadow camera covers the scene and the ground around it.
        shadow_camera = self._key_shadow.camera
        shadow_camera.width = shadow_camera.height = 2.4 * radius
        shadow_camera.depth_range = (0.01 * radius, 4.0 * radius)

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
        self._screen_renderer = self._renderer = self._pick_renderer = None
        # Closing the canvas stops rendercanvas's scheduler, whose queued calls
        # would otherwise outlive the interpreter and crash it on exit.
        BaseRenderCanvas.close(self)
        self._groups.clear()
        self._display_root.clear()
        self._pick_root.clear()
        for batch in self._buffers.values():
            batch.clear()
        self._buffers.clear()
        self._dirty.update(self._drawings)
        self._grid = None
