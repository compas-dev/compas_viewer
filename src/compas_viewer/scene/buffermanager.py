from collections.abc import Iterator
from contextlib import contextmanager
from ctypes import c_void_p
from typing import TYPE_CHECKING
from typing import Any

import numpy as np
import OpenGL.GL as GL
from numpy.typing import ArrayLike
from numpy.typing import NDArray

from compas.colors import Color
from compas_viewer.gl import delete_texture_buffer
from compas_viewer.gl import make_index_buffer
from compas_viewer.gl import make_texture_buffer
from compas_viewer.gl import make_vertex_buffer
from compas_viewer.gl import update_texture_buffer
from compas_viewer.gl import update_vertex_buffer

from .meshobject import MeshObject

if TYPE_CHECKING:
    from compas_viewer.renderer.shaders import Shader

type FloatArray = NDArray[np.float32]
type IntArray = NDArray[np.int32]
type SettingsRow = list[float | bool]
type ObjectSettings = list[SettingsRow]
type _IndexRange = tuple[str, int, int]
type _FaceRanges = tuple[tuple[_IndexRange, ...], _IndexRange]

_FACE_CHANNELS = ("_backfaces_data", "_frontfaces_data")


class BufferManager:
    """Combine object buffers to reduce rendering state changes and draw calls."""

    def __init__(self, *, _dynamic_face_opacity: bool = False, _line_point_priority: bool = False) -> None:
        self._dynamic_face_opacity = _dynamic_face_opacity
        self._line_point_priority = _line_point_priority
        self._face_ranges: dict[int, dict[str, _FaceRanges]] = {}
        self._face_centers: dict[int, FloatArray] = {}
        # Shader buffer data
        self.positions: dict[str, FloatArray] = {}
        self.colors: dict[str, FloatArray] = {}
        self.face_normals: dict[str, FloatArray] = {}
        self.arrowheads: FloatArray | None = None
        self.line_point_ends: FloatArray | None = None
        self.elements: dict[str, IntArray] = {}
        self.object_indices: dict[str, FloatArray] = {}
        self.objects: dict[Any, int] = {}
        self.measurement_point_elements: IntArray = np.array([], dtype=np.int32)

        # OpenGL buffer IDs
        self.buffer_ids: dict[str, dict[str, int]] = {}

        # Transform data
        self.transforms: list[FloatArray] = []

        # Settings data
        self.settings: list[ObjectSettings] = []
        self.object_settings_cache: dict[Any, ObjectSettings] = {}

        # Initialize empty buffers for each geometry type
        for buffer_type in ["_points_data", "_lines_data", "_frontfaces_data", "_backfaces_data"]:
            self.positions[buffer_type] = np.array([], dtype=np.float32)
            self.colors[buffer_type] = np.array([], dtype=np.float32)
            self.elements[buffer_type] = np.array([], dtype=np.int32)
            if buffer_type == "_frontfaces_data" or buffer_type == "_backfaces_data":
                self.elements[buffer_type + "_transparent"] = np.array([], dtype=np.int32)
                if self._dynamic_face_opacity:
                    self.elements[buffer_type + "_all"] = np.array([], dtype=np.int32)
            self.object_indices[buffer_type] = np.array([], dtype=np.float32)
            self.buffer_ids[buffer_type] = {}

    def add_object(self, obj: Any) -> None:
        """Add an object's data to the combined buffers.

        Parameters
        ----------
        obj
            Viewer scene object whose render data should be buffered.

        """
        self.objects[obj] = len(self.transforms)

        # Process geometry data
        for data_type in ["_points_data", "_lines_data", "_frontfaces_data", "_backfaces_data"]:
            if hasattr(obj, data_type) and getattr(obj, data_type):
                point_start = len(self.positions[data_type]) // 3
                self._add_buffer_data(obj, data_type)
                if data_type == "_points_data" and (isinstance(obj, MeshObject) or getattr(obj, "_measurement_points", False)):
                    point_count = len(self.positions[data_type]) // 3 - point_start
                    self.measurement_point_elements = np.append(
                        self.measurement_point_elements,
                        np.arange(point_start, point_start + point_count, dtype=np.int32),
                    )

        if obj.transformation is not None:
            matrix = np.array(obj.transformation.matrix, dtype=np.float32).flatten()
        else:
            matrix = np.identity(4, dtype=np.float32).flatten()
        self.transforms.append(matrix)

        if hasattr(obj, "instance_color"):
            instance_color = obj.instance_color.rgb
        else:
            instance_color = [0.0, 0.0, 0.0]

        # Get parent index
        parent_index = -1.0
        if hasattr(obj, "parent") and obj.parent in self.objects:
            parent_index = float(self.objects[obj.parent])

        obj_settings = [
            [
                obj.show,
                bool(obj.show_points) and self._has_elements(obj, "_points_data"),
                bool(obj.show_lines) and self._has_elements(obj, "_lines_data"),
                bool(obj.show_faces) and (self._has_elements(obj, "_frontfaces_data") or self._has_elements(obj, "_backfaces_data")),
            ],  # Row 1
            [*instance_color, obj.is_selected],  # Row 2
            [parent_index, obj.opacity, obj.pointsize, getattr(obj, "linewidth", 1.0)],  # Row 3
        ]
        self.settings.append(obj_settings)

    @staticmethod
    def _has_elements(obj: Any, data_type: str) -> bool:
        data = getattr(obj, data_type, None)
        return data is not None and len(data[2]) > 0

    def _add_buffer_data(self, obj: Any, buffer_type: str) -> None:
        """Add buffer data for a specific geometry type."""
        positions, colors, elements = getattr(obj, buffer_type)
        pos_array = np.asarray(positions, dtype=np.float32).reshape(-1)
        if pos_array.size % 3:
            raise ValueError(f"Buffer positions should contain complete xyz coordinates, got {pos_array.size} values.")
        vertex_count = pos_array.size // 3
        colors = list(colors)

        if len(colors) > vertex_count:
            print(f"WARNING: Buffer type: {buffer_type} colors length: {len(colors)} greater than vertex count: {vertex_count} for {obj},the remaining colors will be ignored")
            colors = colors[:vertex_count]
        elif len(colors) < vertex_count:
            print(f"WARNING: Buffer type: {buffer_type} colors length: {len(colors)} less than vertex count: {vertex_count} for {obj}, last color will be repeated")
            colors = colors + [colors[-1]] * (vertex_count - len(colors))

        # Convert to numpy arrays
        col_array = np.array([c.rgba for c in colors] if len(colors) > 0 and isinstance(colors[0], Color) else colors, dtype=np.float32).flatten()
        elem_array = np.array(elements, dtype=np.int32).flatten()

        opaque_element_indices: list[int] = []
        transparent_element_indices: list[int] = []
        all_face_indices: list[int] = []
        if buffer_type == "_frontfaces_data" or buffer_type == "_backfaces_data":
            if elem_array.size % 3:
                raise ValueError(f"Face elements should contain complete triangle triplets, got {elem_array.size} indices.")
            for triangle in elem_array.reshape((-1, 3)):
                if any(e < 0 or e >= len(colors) for e in triangle):
                    # print("WARNING: Element index out of range", obj) # TODO: Fix BREP from IFC
                    continue
                alphas = [color.a if isinstance(color := colors[e], Color) else color[3] for e in triangle]
                translucent = (not self._dynamic_face_opacity and obj.opacity < 1.0) or any(alpha < 1.0 for alpha in alphas)
                target = transparent_element_indices if translucent else opaque_element_indices
                indices = [int(e) for e in triangle]
                target.extend(indices)
                if self._dynamic_face_opacity:
                    all_face_indices.extend(indices)
            self._add_face_normals(buffer_type, pos_array.size, getattr(obj, buffer_type.removesuffix("_data") + "_normals", None))
            if buffer_type == "_frontfaces_data":
                self._add_arrowheads(vertex_count, getattr(obj, "_arrowhead_data", None))

        # Update elements to account for offset
        start_idx = len(self.positions[buffer_type]) // 3
        if buffer_type == "_lines_data" and self._line_point_priority:
            matches = self._line_point_matches(obj, pos_array)
            if self.line_point_ends is not None or matches is not None:
                previous = self.line_point_ends if self.line_point_ends is not None else np.zeros(start_idx, dtype=np.float32)
                self.line_point_ends = np.append(previous, matches if matches is not None else np.zeros(vertex_count, dtype=np.float32))
        elem_array += start_idx

        # Create vertex indices
        object_index = len(self.transforms)
        obj_indices = np.full(vertex_count, object_index, dtype=np.float32)

        # Append to existing buffers
        self.positions[buffer_type] = np.append(self.positions[buffer_type], pos_array)
        self.colors[buffer_type] = np.append(self.colors[buffer_type], col_array)
        self.object_indices[buffer_type] = np.append(self.object_indices[buffer_type], obj_indices)

        if buffer_type == "_frontfaces_data" or buffer_type == "_backfaces_data":
            opaque_elements = np.array(opaque_element_indices, dtype=np.int32)
            transparent_elements = np.array(transparent_element_indices, dtype=np.int32)
            opaque_elements += start_idx
            transparent_elements += start_idx
            transparent_key = buffer_type + "_transparent"
            if opaque_elements.size or transparent_elements.size:
                transparent_range: _IndexRange = ("elements_transparent", len(self.elements[transparent_key]), transparent_elements.size)
                opaque_range: _IndexRange = ("elements", len(self.elements[buffer_type]), opaque_elements.size)
                if self._dynamic_face_opacity and opaque_elements.size and transparent_elements.size:
                    all_elements = np.asarray(all_face_indices, dtype=np.int32) + start_idx
                    all_key = buffer_type + "_all"
                    all_ranges: tuple[_IndexRange, ...] = (("elements_all", len(self.elements[all_key]), all_elements.size),)
                    self.elements[all_key] = np.append(self.elements[all_key], all_elements)
                else:
                    all_ranges = tuple(item for item in (transparent_range, opaque_range) if item[2])
                self._face_ranges.setdefault(object_index, {})[buffer_type] = (all_ranges, transparent_range)

            self.elements[buffer_type] = np.append(self.elements[buffer_type], opaque_elements)
            self.elements[buffer_type + "_transparent"] = np.append(self.elements[buffer_type + "_transparent"], transparent_elements)
        else:
            self.elements[buffer_type] = np.append(self.elements[buffer_type], elem_array)

    def _add_face_normals(self, buffer_type: str, coordinate_count: int, normals: ArrayLike | None) -> None:
        previous = self.face_normals.get(buffer_type)
        if normals is None:
            if previous is not None:
                self.face_normals[buffer_type] = np.append(previous, np.zeros(coordinate_count, dtype=np.float32))
            return

        values = np.asarray(normals, dtype=np.float32).reshape(-1)
        if values.size != coordinate_count:
            raise ValueError("Face normals require one xyz normal per position.")
        if previous is None:
            previous = np.zeros(self.positions[buffer_type].size, dtype=np.float32)
        self.face_normals[buffer_type] = np.append(previous, values)

    def _add_arrowheads(self, vertex_count: int, data: ArrayLike | None) -> None:
        previous = self.arrowheads
        if data is None:
            if previous is not None:
                self.arrowheads = np.append(previous, np.zeros(4 * vertex_count, dtype=np.float32))
            return

        values = np.asarray(data, dtype=np.float32).reshape(-1)
        if values.size != 4 * vertex_count:
            raise ValueError("Arrowheads require one xyzw attribute per front-face position.")
        if previous is None:
            previous = np.zeros(4 * (self.positions["_frontfaces_data"].size // 3), dtype=np.float32)
        self.arrowheads = np.append(previous, values)

    @staticmethod
    def _line_point_matches(obj: Any, line_positions: FloatArray) -> FloatArray | None:
        if (data := getattr(obj, "_points_data", None)) is None or not len(data[2]):
            return None
        positions, colors, indices = data
        visible = []
        for index in np.asarray(indices, dtype=np.intp).reshape(-1):
            color = colors[min(index, len(colors) - 1)]
            if (color.a if isinstance(color, Color) else color[3]) > 0:
                visible.append(index)
        channels = getattr(obj, "_mesh_vertices", None)
        if channels is not None and "_points_data" in channels and "_lines_data" in channels:
            # These associations survive in-place vertex moves, including initially coincident vertices.
            markers = set(channels["_points_data"][1][visible])
            ends = channels["_lines_data"][1]
            return np.fromiter((key in markers for key in ends), dtype=np.float32, count=len(ends))
        xyz = np.asarray(positions, dtype=np.float32).reshape(-1, 3)
        coordinates = {tuple(xyz[index]) for index in visible}
        return np.fromiter((tuple(position) in coordinates for position in line_positions.reshape(-1, 3)), dtype=np.float32, count=line_positions.size // 3)

    def create_buffers(self) -> None:
        """Replace the OpenGL buffers with the collected data."""
        self._clear_gpu_buffers()
        try:
            self._create_buffers()
        except BaseException:
            self._clear_gpu_buffers()
            raise

    def _create_buffers(self) -> None:
        # Create transform buffer and texture
        if len(self.transforms) > 0:
            transforms_array = np.array(self.transforms, dtype=np.float32)
        else:
            # Create a dummy transform matrix for empty scenes
            transforms_array = np.identity(4, dtype=np.float32).flatten().reshape(1, -1)
        self.transform_texture, self.transform_buffer = make_texture_buffer(transforms_array)

        if len(self.settings) > 0:
            settings_array = np.array(self.settings, dtype=np.float32)
        else:
            # Create dummy settings for empty scenes
            # Format: [show, show_points, show_lines, show_faces], [r, g, b, is_selected], [parent_index, opacity, pointsize, linewidth]
            dummy_settings = [[[False, False, False, False], [0.0, 0.0, 0.0, False], [-1.0, 1.0, 1.0, 1.0]]]
            settings_array = np.array(dummy_settings, dtype=np.float32)
        self.settings_texture, self.settings_buffer = make_texture_buffer(settings_array)

        for buffer_type in self.positions:
            if len(self.positions[buffer_type]):
                self.buffer_ids[buffer_type]["positions"] = make_vertex_buffer(self.positions[buffer_type])
                self.buffer_ids[buffer_type]["colors"] = make_vertex_buffer(self.colors[buffer_type])
                self.buffer_ids[buffer_type]["object_indices"] = make_vertex_buffer(self.object_indices[buffer_type])
                if buffer_type in self.face_normals:
                    self.buffer_ids[buffer_type]["normals"] = make_vertex_buffer(self.face_normals[buffer_type])
                if buffer_type == "_frontfaces_data" and self.arrowheads is not None:
                    self.buffer_ids[buffer_type]["arrowheads"] = make_vertex_buffer(self.arrowheads)
                if buffer_type == "_lines_data" and self.line_point_ends is not None:
                    self.buffer_ids[buffer_type]["point_ends"] = make_vertex_buffer(self.line_point_ends)
                if buffer_type == "_frontfaces_data" or buffer_type == "_backfaces_data":
                    self.buffer_ids[buffer_type]["elements"] = make_index_buffer(self.elements[buffer_type])
                    self.buffer_ids[buffer_type]["elements_transparent"] = make_index_buffer(self.elements[buffer_type + "_transparent"])
                    if self._dynamic_face_opacity and self.elements[buffer_type + "_all"].size:
                        self.buffer_ids[buffer_type]["elements_all"] = make_index_buffer(self.elements[buffer_type + "_all"])
                else:
                    self.buffer_ids[buffer_type]["elements"] = make_index_buffer(self.elements[buffer_type])
        if self.measurement_point_elements.size:
            self.buffer_ids["_points_data"]["measurement_elements"] = make_index_buffer(self.measurement_point_elements)

    @contextmanager
    def _face_attributes(self, shader: "Shader", buffers: dict[str, int], *, lighted: bool) -> Iterator[None]:
        shader.bind_attribute("position", buffers["positions"])
        shader.bind_attribute("color", buffers["colors"], step=4)
        shader.bind_attribute("object_index", buffers["object_indices"], step=1)
        normals = buffers.get("normals") if lighted else None
        arrowheads = buffers.get("arrowheads")
        shader.uniform1i("use_vertex_normals", normals is not None)
        shader.uniform1i("use_arrowheads", arrowheads is not None)

        enabled = []
        try:
            for name, buffer, step in (("vertex_normal", normals, 3), ("arrowhead", arrowheads, 4)):
                if buffer is not None:
                    shader.enable_attribute(name)
                    enabled.append(name)
                    shader.bind_attribute(name, buffer, step=step)
            yield
        finally:
            for name in reversed(enabled):
                shader.disable_attribute(name)

    def _draw_faces(self, shader: "Shader", is_instance: bool, is_lighted: bool, is_ghosted: bool, is_wireframe: bool) -> None:
        GL.glEnable(GL.GL_POLYGON_OFFSET_FILL)
        if not is_wireframe and (not is_ghosted or is_instance):
            shader.uniform1i("is_lighted", is_lighted)
            shader.uniform1i("element_type", 2)
            if self._dynamic_face_opacity and not is_instance:
                shader.uniform1i("opaque_face_pass", True)
            for face_type in ["_frontfaces_data", "_backfaces_data"]:
                if buffers := self.buffer_ids[face_type]:
                    with self._face_attributes(shader, buffers, lighted=is_lighted and not is_instance):
                        shader.draw_triangles(elements=buffers["elements"], n=len(self.elements[face_type]))
                        if is_instance:
                            shader.draw_triangles(elements=buffers["elements_transparent"], n=len(self.elements[face_type + "_transparent"]))
        GL.glDisable(GL.GL_POLYGON_OFFSET_FILL)

    def _draw_points(self, shader: "Shader") -> None:
        shader.uniform1i("element_type", 0)
        if self.buffer_ids["_points_data"]:
            shader.bind_attribute("position", self.buffer_ids["_points_data"]["positions"])
            shader.bind_attribute("color", self.buffer_ids["_points_data"]["colors"], step=4)
            shader.bind_attribute("object_index", self.buffer_ids["_points_data"]["object_indices"], step=1)
            shader.draw_points(elements=self.buffer_ids["_points_data"]["elements"], n=len(self.elements["_points_data"]))

    def _draw_measurement_points(self, shader: "Shader", *, faces_visible: bool) -> None:
        points = self.buffer_ids["_points_data"]
        if "measurement_elements" not in points:
            return
        self._bind_model_shader(shader)
        shader.uniform1i("element_type", 3)
        shader.uniform1i("measurement_faces_visible", faces_visible)
        shader.bind_attribute("position", points["positions"])
        shader.bind_attribute("color", points["colors"], step=4)
        shader.bind_attribute("object_index", points["object_indices"], step=1)
        shader.draw_points(elements=points["measurement_elements"], n=len(self.measurement_point_elements))
        shader.release()

    def _draw_lines(self, line_shader: "Shader") -> None:
        GL.glDisable(GL.GL_CULL_FACE)
        line_shader.bind()
        line_shader.uniform1i("is_lighted", False)
        line_shader.uniform1i("element_type", 1)
        if buffers := self.buffer_ids["_lines_data"]:
            line_shader.enable_attribute("position")
            line_shader.enable_attribute("color")
            line_shader.enable_attribute("object_index")
            line_shader.bind_attribute("position", buffers["positions"])
            line_shader.bind_attribute("color", buffers["colors"], step=4)
            line_shader.bind_attribute("object_index", buffers["object_indices"], step=1)
            point_ends = buffers.get("point_ends")
            line_shader.uniform1i("use_point_ends", point_ends is not None)
            if point_ends is not None:
                line_shader.enable_attribute("point_end")
                line_shader.bind_attribute("point_end", point_ends, step=1)
            try:
                line_shader.draw_lines(elements=buffers["elements"], n=len(self.elements["_lines_data"]))
            finally:
                if point_ends is not None:
                    line_shader.disable_attribute("point_end")
                for attribute in ("object_index", "color", "position"):
                    line_shader.disable_attribute(attribute)
        line_shader.release()
        GL.glEnable(GL.GL_CULL_FACE)

    def _bind_model_shader(self, shader: "Shader") -> None:
        shader.bind()
        shader.uniform1i("is_grid", False)
        for attribute in ("position", "color", "object_index"):
            shader.enable_attribute(attribute)

    def _draw_transparent_faces(self, shader: "Shader", is_lighted: bool, is_ghosted: bool, viewworld: NDArray[np.floating] | None = None) -> None:
        if not is_ghosted and not any(self.elements[channel + "_transparent"].size for channel in _FACE_CHANNELS):
            if not (self._dynamic_face_opacity and any(show[0] and show[3] and appearance[1] < 1.0 for show, _, appearance in self.settings)):
                return
        draw_order = []
        for index, channels in self._face_ranges.items():
            visibility, _, appearance = self.settings[index]
            if not visibility[0] or not visibility[3]:
                continue
            use_all = is_ghosted or (self._dynamic_face_opacity and appearance[1] < 1.0)
            ranges = []
            for channel in _FACE_CHANNELS:
                if channel in channels:
                    all_ranges, transparent_range = channels[channel]
                    selected = all_ranges if use_all else (transparent_range,)
                    ranges.extend((channel, key, start, count) for key, start, count in selected if count)
            if ranges:
                depth = self._face_depth(index, viewworld) if viewworld is not None else 0.0
                draw_order.append((depth, ranges))
        if not draw_order:
            return

        self._bind_model_shader(shader)
        shader.uniform1i("is_lighted", is_lighted)
        shader.uniform1i("element_type", 2)
        if self._dynamic_face_opacity:
            shader.uniform1i("opaque_face_pass", False)
        depth_mask = bool(GL.glGetBooleanv(GL.GL_DEPTH_WRITEMASK))
        GL.glDepthMask(GL.GL_FALSE)
        try:
            # Camera-space Z decreases with distance. Blend both channels of
            # each occurrence together, with its back faces first.
            for _, ranges in sorted(draw_order, key=lambda entry: entry[0]):
                for channel, key, start, count in ranges:
                    buffers = self.buffer_ids[channel]
                    with self._face_attributes(shader, buffers, lighted=is_lighted):
                        GL.glBindBuffer(GL.GL_ELEMENT_ARRAY_BUFFER, buffers[key])
                        GL.glDrawElements(GL.GL_TRIANGLES, count, GL.GL_UNSIGNED_INT, c_void_p(start * np.dtype(np.int32).itemsize))
        finally:
            GL.glDepthMask(depth_mask)

    def _face_depth(self, index: int, viewworld: NDArray[np.floating]) -> float:
        if (center := self._face_centers.get(index)) is None:
            bounds = []
            for channel in self._face_ranges[index]:
                start, stop = np.searchsorted(self.object_indices[channel], (index, index + 1))
                vertices = self.positions[channel].reshape(-1, 3)[start:stop]
                bounds.append((vertices.min(axis=0), vertices.max(axis=0)))
            low = np.min([minimum for minimum, _ in bounds], axis=0)
            high = np.max([maximum for _, maximum in bounds], axis=0)
            center = np.ones(4, dtype=np.float32)
            center[:3] = (low + high) / 2
            self._face_centers[index] = center

        # Use the same transform chain as the model shader. Opt-in drawings
        # already carry their world transform and have no buffered parent.
        while index >= 0:
            center = self.transforms[index].reshape(4, 4) @ center
            index = int(self.settings[index][2][0])
        return float(viewworld[2] @ center)

    def draw(self, shader: "Shader", line_shader: "Shader", rendermode: str, is_instance: bool = False, *, viewworld: NDArray[np.floating] | None = None) -> None:
        """Draw all objects using the combined buffers.

        Parameters
        ----------
        shader
            Shader used for points and faces.
        line_shader
            Shader used for line geometry.
        rendermode
            Active renderer display mode.
        is_instance
            Draw unique instance colors for selection.
        viewworld
            World-to-camera transform for ordering translucent faces.

        """
        self._draw_opaque(shader, line_shader, rendermode, is_instance=is_instance)
        if not is_instance and rendermode != "wireframe":
            self._draw_transparent_faces(shader, rendermode == "lighted", rendermode == "ghosted", viewworld)

    def _draw_opaque(self, shader: "Shader", line_shader: "Shader", rendermode: str, *, is_instance: bool, point_shader: "Shader | None" = None) -> None:
        if not any(self.buffer_ids[buffer_type] for buffer_type in ("_points_data", "_frontfaces_data", "_backfaces_data", "_lines_data")):
            return

        self._bind_model_shader(shader)
        self._draw_faces(shader, is_instance, rendermode == "lighted", rendermode == "ghosted", rendermode == "wireframe")
        if point_shader is not None and self.buffer_ids["_points_data"]:
            shader.release()
            shader = point_shader
            self._bind_model_shader(shader)
        self._draw_points(shader)
        shader.release()
        self._draw_lines(line_shader)

    def clear(self) -> None:
        """Release OpenGL buffers and clear the collected data."""
        self._clear_gpu_buffers()
        self.face_normals.clear()
        self.arrowheads = None
        self.line_point_ends = None
        for buffer_type in self.positions:
            self.positions[buffer_type] = np.array([], dtype=np.float32)
            self.colors[buffer_type] = np.array([], dtype=np.float32)
            self.elements[buffer_type] = np.array([], dtype=np.int32)
            # Clear transparent elements for face data types
            if buffer_type == "_frontfaces_data" or buffer_type == "_backfaces_data":
                self.elements[buffer_type + "_transparent"] = np.array([], dtype=np.int32)
                if self._dynamic_face_opacity:
                    self.elements[buffer_type + "_all"] = np.array([], dtype=np.int32)
            self.object_indices[buffer_type] = np.array([], dtype=np.float32)

        self.objects = {}
        self._face_ranges.clear()
        self._face_centers.clear()
        self.measurement_point_elements = np.array([], dtype=np.int32)
        self.transforms = []
        self.settings = []
        self.object_settings_cache = {}

    def _clear_gpu_buffers(self) -> None:
        for buffers in self.buffer_ids.values():
            if buffers:
                GL.glDeleteBuffers(len(buffers), list(buffers.values()))
                buffers.clear()

        if hasattr(self, "transform_texture"):
            delete_texture_buffer(self.transform_texture, self.transform_buffer)
            del self.transform_texture, self.transform_buffer
        if hasattr(self, "settings_texture"):
            delete_texture_buffer(self.settings_texture, self.settings_buffer)
            del self.settings_texture, self.settings_buffer

    def update_object_transform(self, obj: Any) -> None:
        """Update the transformation matrix for a single object.

        Parameters
        ----------
        obj : Any
            The object whose transform should be updated.

        """
        if obj not in self.objects:
            return

        index = self.objects[obj]
        if obj.transformation is not None:
            matrix = np.array(obj.transformation.matrix, dtype=np.float32).flatten()
        else:
            matrix = np.identity(4, dtype=np.float32).flatten()
        self.transforms[index] = matrix
        self._upload_transform(index, matrix)

    def update_positions(self, obj: Any, channel: str, rows: NDArray[np.intp], position: tuple[float, float, float]) -> None:
        """Write one changed mesh vertex to its buffer rows."""
        index = self.objects[obj]
        if channel in _FACE_CHANNELS:
            self._face_centers.pop(index, None)
        # Combined channels append each object's rows in object-index order.
        start = int(np.searchsorted(self.object_indices[channel], index))
        for row in rows:
            vertex = start + int(row)
            self.positions[channel][vertex * 3 : vertex * 3 + 3] = position
            self._upload_position(channel, vertex, position)

    def update_object_data(self, obj: Any) -> None:
        """Update the position and color buffers for a single object.

        Parameters
        ----------
        obj
            Buffered viewer scene object to update.

        """
        if obj not in self.objects:
            return

        index = self.objects[obj]
        self._face_centers.pop(index, None)

        # Update each buffer type that the object has
        data_types = ["_points_data", "_lines_data", "_frontfaces_data", "_backfaces_data"]
        for data_type in data_types:
            if hasattr(obj, data_type) and getattr(obj, data_type):
                setattr(obj, data_type, getattr(obj, f"_read{data_type}")())
                data = getattr(obj, data_type)

                if not self.buffer_ids[data_type]:
                    continue

                positions, colors, _ = data  # We don't update elements as topology stays the same

                if len(colors) > len(positions):
                    print(
                        f"WARNING: Buffer type: {data_type} colors length: {len(colors)} greater than positions length: {len(positions)} for {obj},"
                        "the remaining colors will be ignored"
                    )
                    colors = colors[: len(positions)]
                elif len(colors) < len(positions):
                    print(f"WARNING: Buffer type: {data_type} colors length: {len(colors)} less than positions length: {len(positions)} for {obj},last color will be repeated")
                    colors = colors + [colors[-1]] * (len(positions) - len(colors))

                # Convert to numpy arrays
                pos_array = np.array(positions, dtype=np.float32).flatten()
                col_array = np.array([c.rgba for c in colors] if len(colors) > 0 and isinstance(colors[0], Color) else colors, dtype=np.float32).flatten()

                # Find the start and end indices for this object in the buffer
                start_idx = 0
                for i in range(len(self.object_indices[data_type])):
                    if self.object_indices[data_type][i] == index:
                        start_idx = i
                        break

                # Update the position buffer
                if data_type in _FACE_CHANNELS:
                    start = start_idx * 3
                    self.positions[data_type][start : start + pos_array.size] = pos_array
                pos_byte_offset = start_idx * 3 * 4  # 3 floats per vertex * 4 bytes per float
                update_vertex_buffer(pos_array, self.buffer_ids[data_type]["positions"], offset=pos_byte_offset)

                # Update the color buffer
                col_byte_offset = start_idx * 4 * 4  # 4 floats per color * 4 bytes per float
                update_vertex_buffer(col_array, self.buffer_ids[data_type]["colors"], offset=col_byte_offset)

    def update_settings(self) -> None:
        """Update the settings for all objects."""
        for obj in self.objects:
            self.update_object_settings(obj)

    def update_object_settings(self, obj: Any) -> None:
        """Update the settings for a single object.

        Parameters
        ----------
        obj
            Buffered viewer scene object whose settings changed.

        """
        if obj not in self.objects:
            return

        if hasattr(obj, "instance_color"):
            instance_color = obj.instance_color.rgb
        else:
            instance_color = [0.0, 0.0, 0.0]

        # Get parent index
        parent_index = -1.0
        if hasattr(obj, "parent") and obj.parent in self.objects:
            parent_index = float(self.objects[obj.parent])

        obj_settings = [
            [
                obj.show,
                bool(obj.show_points) and self._has_elements(obj, "_points_data"),
                bool(obj.show_lines) and self._has_elements(obj, "_lines_data"),
                bool(obj.show_faces) and (self._has_elements(obj, "_frontfaces_data") or self._has_elements(obj, "_backfaces_data")),
            ],  # Row 1
            [*instance_color, obj.is_selected],  # Row 2
            [parent_index, obj.opacity, obj.pointsize, getattr(obj, "linewidth", 1.0)],  # Row 3: parent index and padding
        ]

        # Check against cache to avoid unnecessary GPU updates
        if self.object_settings_cache.get(obj) == obj_settings:
            return

        # If settings have changed, update the GPU buffer and the cache
        self.object_settings_cache[obj] = obj_settings
        index = self.objects[obj]
        self.settings[index] = obj_settings
        self._upload_settings(index, np.array(obj_settings, dtype=np.float32))

    def _upload_transform(self, index: int, matrix: FloatArray) -> None:
        update_texture_buffer(matrix, self.transform_buffer, offset=index * matrix.nbytes)

    def _upload_settings(self, index: int, settings: FloatArray) -> None:
        update_texture_buffer(settings, self.settings_buffer, offset=index * settings.nbytes)

    def _upload_position(self, channel: str, vertex: int, position: tuple[float, float, float]) -> None:
        update_vertex_buffer(position, self.buffer_ids[channel]["positions"], offset=vertex * 3 * np.dtype(np.float32).itemsize)
