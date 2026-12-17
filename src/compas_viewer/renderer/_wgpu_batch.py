"""Batched drawing for the wgpu viewport: buffers, materials and shaders.

Geometry stays merged, as in the OpenGL backend. Every vertex carries an object
index that looks up the object's transform and settings in storage buffers, so a
batch takes one draw per channel however many objects it holds.

Shaders write display colors without converting them to linear light. Blending
then matches the OpenGL backend, and the viewport reads the result unconverted.
"""

from typing import TYPE_CHECKING
from typing import Any

import numpy as np
import pygfx as gfx
import wgpu
from pygfx.renderers.wgpu import BaseShader
from pygfx.renderers.wgpu import Binding
from pygfx.renderers.wgpu import register_wgpu_render_function

from compas_viewer.scene.buffermanager import BufferManager

if TYPE_CHECKING:
    from numpy.typing import NDArray

_FACES = ("_frontfaces_data", "_backfaces_data")
_OPACITY = 9  # Position of the opacity in an object's flattened settings rows.


class BatchObject(gfx.WorldObject):
    """One merged channel of a batch."""


class _BatchMaterial(gfx.Material):
    """Viewport-wide display state shared by all batches."""

    uniform_type = dict(
        gfx.Material.uniform_type,
        selection_color="4xf4",
        selection_contrast="4xf4",
        use_contrast="i4",
        lighted="i4",
        orthographic="i4",
        measurement="i4",
    )

    def __init__(self, *, pick: bool = False, **kwargs: Any) -> None:
        super().__init__(**{"depth_compare": "<=", "pick_write": pick, **kwargs})
        self.pick = pick

    def set(self, **values: Any) -> None:
        """Change uniforms, uploading only when a value differs."""
        data: Any = self.uniform_buffer.data
        for name, value in values.items():
            current = data[name]
            if not np.array_equal(current, np.asarray(value, dtype=current.dtype)):
                data[name] = value
                self.uniform_buffer.update_full()


class FaceMaterial(_BatchMaterial):
    """Draw either the opaque or the translucent fragments of the faces."""

    def __init__(self, *, translucent: bool = False, pick: bool = False) -> None:
        super().__init__(pick=pick, alpha_mode="weighted_blend" if translucent else "solid")
        self.translucent = translucent
        if not pick:
            # Keep edges visible on their own faces. Picked depths stay exact for snapping.
            self.depth_bias = 1
            self.depth_bias_slope_scale = 1.0


class LineMaterial(_BatchMaterial):
    """Draw segments as screen-space quads."""


class PointMaterial(_BatchMaterial):
    """Draw points as round screen-space quads."""


_COMMON = """
{$ include 'pygfx.std.wgsl' $}

struct Settings {
    visible: vec4<f32>,  // object, points, lines, faces
    pick_selected: vec4<f32>,  // instance color, is_selected
    style: vec4<f32>,  // parent, opacity, pointsize, linewidth
};
@group(1) @binding(0) var<storage, read> s_transforms: array<mat4x4<f32>>;
@group(1) @binding(1) var<storage, read> s_settings: array<Settings>;

const NOWHERE = vec4<f32>(2.0, 2.0, 2.0, 1.0);

fn vertex_to_view(vertex: i32, object: u32) -> vec4<f32> {
    return u_stdinfo.cam_transform * s_transforms[object] * vec4<f32>(load_s_positions(vertex), 1.0);
}

fn display_color(color: vec4<f32>, object: u32, is_face: bool) -> vec4<f32> {
    let settings = s_settings[object];
    var rgb = color.rgb;
    var alpha = u_material.opacity * settings.style.y * color.a;
    if (settings.pick_selected.w > 0.5) {
        let contrast = u_material.use_contrast > 0 && settings.visible.w > 0.5 && !is_face;
        rgb = select(u_material.selection_color.rgb, u_material.selection_contrast.rgb, contrast);
        alpha = max(alpha, 0.5);
    }
    return vec4<f32>(rgb, alpha);
}

// Half a physical pixel, in logical pixels. Strokes and markers fade over this margin.
fn half_pixel() -> f32 {
    return 0.5 * u_stdinfo.logical_size.x / u_stdinfo.physical_size.x;
}

fn instance_id(object: u32) -> u32 {
    let color = vec3<u32>(round(s_settings[object].pick_selected.rgb * 255.0));
    return (color.r << 16u) | (color.g << 8u) | color.b;
}

// The ID pass stores the window depth next to the instance color, for snapping.
fn pack_pick(id: u32, depth: f32) -> vec4<u32> {
    let bits = bitcast<u32>(depth);
    return vec4<u32>(id & 0xffffu, id >> 16u, bits & 0xffffu, bits >> 16u);
}
"""


class _BatchShader(BaseShader):
    type = "render"
    vertices_per_index = 1
    cull_mode = wgpu.CullMode.none

    def get_bindings(self, wobject: BatchObject, shared: Any, scene: Any) -> dict[int, dict[int, Binding]]:
        geometry: Any = wobject.geometry
        material: Any = wobject.material
        storage = "buffer/read_only_storage"
        bindings = [
            Binding("u_stdinfo", "buffer/uniform", shared.uniform_buffer),
            Binding("u_wobject", "buffer/uniform", wobject.uniform_buffer),
            Binding("u_material", "buffer/uniform", material.uniform_buffer),
            Binding("s_positions", storage, geometry.positions, wgpu.ShaderStage.VERTEX),
            Binding("s_colors", storage, geometry.colors, wgpu.ShaderStage.VERTEX),
            Binding("s_objects", storage, geometry.objects, wgpu.ShaderStage.VERTEX),
            Binding("s_indices", storage, geometry.indices, wgpu.ShaderStage.VERTEX),
        ]
        normals = getattr(geometry, "normals", None)
        self["use_normals"] = normals is not None
        if normals is not None:
            bindings.append(Binding("s_normals", storage, normals, wgpu.ShaderStage.VERTEX))
        arrowheads = getattr(geometry, "arrowheads", None)
        self["use_arrowheads"] = arrowheads is not None
        if arrowheads is not None:
            bindings.append(Binding("s_arrowheads", storage, arrowheads, wgpu.ShaderStage.VERTEX))
        self["pick"] = material.pick
        self["translucent"] = getattr(material, "translucent", False)
        group = dict(enumerate(bindings))
        self.define_bindings(0, group)
        return {
            0: group,
            1: {
                0: Binding("s_transforms", storage, geometry.transforms, wgpu.ShaderStage.VERTEX),
                1: Binding("s_settings", storage, geometry.settings, wgpu.ShaderStage.VERTEX),
            },
        }

    def get_pipeline_info(self, wobject: BatchObject, shared: Any) -> dict[str, Any]:
        return {"primitive_topology": wgpu.PrimitiveTopology.triangle_list, "cull_mode": self.cull_mode}

    def get_render_info(self, wobject: BatchObject, shared: Any) -> dict[str, Any]:
        geometry: Any = wobject.geometry
        return {"indices": (geometry.indices.nitems * self.vertices_per_index, 1)}


@register_wgpu_render_function(BatchObject, FaceMaterial)
class FaceShader(_BatchShader):
    """Draw merged triangles with smooth or flat headlight shading."""

    cull_mode = wgpu.CullMode.back

    def get_code(self) -> str:
        return (
            _COMMON
            + """
$$ if use_arrowheads
// Turn an arrowhead towards the camera. The tip has a zero offset, and the two base
// corners hold the vector from the base to the tip and their signed width.
fn arrowhead_corner(base: vec4<f32>, base_to_tip: vec3<f32>, width_scale: f32) -> vec4<f32> {
    let head_length = length(base_to_tip);
    if (head_length == 0.0) { return base; }
    let tip = base.xyz + base_to_tip;
    var projected_base = base.xy;
    if (u_stdinfo.projection_transform[3][3] == 0.0 && base.z < -1e-6 && tip.z < -1e-6) {
        // Keep the base aligned with the shaft endpoint in perspective.
        projected_base *= tip.z / base.z;
    }
    let shaft = tip.xy - projected_base;
    let projected_length = length(shaft);
    let along = select(vec2<f32>(0.0, 1.0), shaft / max(projected_length, 1e-12), projected_length > 1e-5 * head_length);
    let across = vec2<f32>(-along.y, along.x);
    // An end-on view still needs a triangle with nonzero screen area.
    let height = max(projected_length, 0.25 * head_length);
    return vec4<f32>(tip.xy - along * height + across * (width_scale * height), tip.z, base.w);
}
$$ endif

@vertex
fn vs_main(@builtin(vertex_index) index: u32) -> Varyings {
    let vertex = i32(load_s_indices(i32(index)));
    let object = u32(load_s_objects(vertex));
    let visible = s_settings[object].visible;
    var view_pos = vertex_to_view(vertex, object);
    var unlit = 0.0;
    $$ if use_arrowheads
    let arrowhead = load_s_arrowheads(vertex);
    if (arrowhead.w != 0.0) {
        let model_view = u_stdinfo.cam_transform * s_transforms[object];
        view_pos = arrowhead_corner(view_pos, (model_view * vec4<f32>(arrowhead.xyz, 0.0)).xyz, arrowhead.w);
        unlit = 1.0;
    }
    $$ endif
    var normal = vec3<f32>(0.0);
    $$ if use_normals
    // The cofactor matrix transforms normals under any affine transform, reflections included.
    let m = u_stdinfo.cam_transform * s_transforms[object];
    let cofactor = mat3x3<f32>(cross(m[1].xyz, m[2].xyz), cross(m[2].xyz, m[0].xyz), cross(m[0].xyz, m[1].xyz));
    normal = cofactor * load_s_normals(vertex);
    $$ endif
    var varyings: Varyings;
    varyings.position = vec4<f32>(select(NOWHERE, u_stdinfo.projection_transform * view_pos, visible.x * visible.w > 0.0));
    varyings.view_pos = vec3<f32>(view_pos.xyz);
    varyings.normal = vec3<f32>(normal);
    varyings.unlit = f32(unlit);
    varyings.color = vec4<f32>(display_color(load_s_colors(vertex), object, true));
    varyings.id = u32(instance_id(object));
    return varyings;
}

@fragment
fn fs_main(varyings: Varyings) -> FragmentOutput {
    var out: FragmentOutput;
    // Screen y points down in WebGPU, hence the order of the derivatives.
    let flat_normal = cross(dpdy(varyings.view_pos), dpdx(varyings.view_pos));
    $$ if pick
    out.color = vec4<f32>(1.0);
    out.pick = pack_pick(varyings.id, varyings.position.z);
    $$ else
    let alpha = varyings.color.a;
    $$ if translucent
    if (alpha >= 1.0) { discard; }
    $$ else
    if (alpha < 1.0) { discard; }
    $$ endif
    var rgb = varyings.color.rgb;
    if (u_material.lighted > 0 && varyings.unlit == 0.0) {
        let smooth_normal = varyings.normal;
        let normal = normalize(select(flat_normal, smooth_normal, dot(smooth_normal, smooth_normal) > 0.0));
        let light = select(normalize(-varyings.view_pos), vec3<f32>(0.0, 0.0, 1.0), u_material.orthographic > 0);
        rgb *= max(dot(normal, light), 0.0);
    }
    out.color = vec4<f32>(rgb, alpha);
    $$ endif
    return out;
}
"""
        )


@register_wgpu_render_function(BatchObject, LineMaterial)
class LineShader(_BatchShader):
    """Expand each segment to a quad. WebGPU has no geometry shaders."""

    vertices_per_index = 3  # Two indices make one segment of six vertices.

    def get_code(self) -> str:
        return (
            _COMMON
            + """
@vertex
fn vs_main(@builtin(vertex_index) index: u32) -> Varyings {
    let segment = index / 6u;
    let first = i32(load_s_indices(i32(2u * segment)));
    let second = i32(load_s_indices(i32(2u * segment + 1u)));
    let object = u32(load_s_objects(first));
    let settings = s_settings[object];
    let projection = u_stdinfo.projection_transform;
    var clip = array<vec4<f32>, 2>(projection * vertex_to_view(first, object), projection * vertex_to_view(second, object));
    // Clip at the near plane, where the perspective division breaks down.
    let hidden = clip[0].z < 0.0 && clip[1].z < 0.0;
    if (clip[0].z < 0.0) { clip[0] = mix(clip[0], clip[1], clip[0].z / (clip[0].z - clip[1].z)); }
    else if (clip[1].z < 0.0) { clip[1] = mix(clip[1], clip[0], clip[1].z / (clip[1].z - clip[0].z)); }

    var corners = array<vec2<f32>, 6>(
        vec2(0.0, -1.0), vec2(1.0, -1.0), vec2(1.0, 1.0), vec2(0.0, -1.0), vec2(1.0, 1.0), vec2(0.0, 1.0),
    );
    let corner = corners[index % 6u];
    let half_size = u_stdinfo.logical_size / 2.0;
    let delta = (clip[1].xy / clip[1].w - clip[0].xy / clip[0].w) * half_size;
    let extent = length(delta);
    let along = delta / max(extent, 1e-6);
    let across = vec2<f32>(-along.y, along.x);

    var radius = settings.style.w / 2.0;
    var cap = 0.0;
    $$ if pick
    // Make thin lines easier to acquire without changing visible rendering.
    radius = max(radius, 4.0);
    cap = select(radius, 0.0, u_material.measurement > 0);
    let outer = radius;
    $$ else
    let outer = radius + half_pixel();
    $$ endif
    let end = clip[i32(corner.x)];
    let offset = across * corner.y * outer + along * (2.0 * corner.x - 1.0) * cap;

    var varyings: Varyings;
    let shown = settings.visible.x * settings.visible.z > 0.0 && !hidden && extent > 0.0;
    varyings.position = vec4<f32>(select(NOWHERE, vec4<f32>(end.xy + offset / half_size * end.w, end.zw), shown));
    varyings.color = vec4<f32>(display_color(load_s_colors(select(first, second, corner.x > 0.5)), object, false));
    varyings.id = u32(instance_id(object));
    // Position along and across the segment in logical pixels, for pick caps and antialiasing.
    varyings.stroke = vec2<f32>(corner.x * extent + (2.0 * corner.x - 1.0) * cap, corner.y * outer) * end.w;
    varyings.stroke_w = f32(end.w);
    varyings.extent = f32(extent);
    varyings.radius = f32(radius);
    return varyings;
}

@fragment
fn fs_main(varyings: Varyings) -> FragmentOutput {
    var out: FragmentOutput;
    let stroke = varyings.stroke / varyings.stroke_w;
    $$ if pick
    let beyond = stroke.x - clamp(stroke.x, 0.0, varyings.extent);
    if (beyond != 0.0 && length(vec2<f32>(beyond, stroke.y)) > varyings.radius) { discard; }
    out.color = vec4<f32>(1.0);
    out.pick = pack_pick(varyings.id, varyings.position.z);
    $$ else
    let margin = half_pixel();
    let coverage = clamp((varyings.radius + margin - abs(stroke.y)) / (2.0 * margin), 0.0, 1.0);
    if (coverage == 0.0) { discard; }
    out.color = vec4<f32>(varyings.color.rgb, varyings.color.a * coverage);
    $$ endif
    return out;
}
"""
        )


@register_wgpu_render_function(BatchObject, PointMaterial)
class PointShader(_BatchShader):
    """Expand each point to a round marker."""

    vertices_per_index = 6

    def get_code(self) -> str:
        return (
            _COMMON
            + """
@vertex
fn vs_main(@builtin(vertex_index) index: u32) -> Varyings {
    let vertex = i32(load_s_indices(i32(index / 6u)));
    let object = u32(load_s_objects(vertex));
    let settings = s_settings[object];
    let center = u_stdinfo.projection_transform * vertex_to_view(vertex, object);
    var corners = array<vec2<f32>, 6>(
        vec2(-1.0, -1.0), vec2(1.0, -1.0), vec2(1.0, 1.0), vec2(-1.0, -1.0), vec2(1.0, 1.0), vec2(-1.0, 1.0),
    );
    let corner = corners[index % 6u];
    var size = settings.style.z;
    var shown = settings.visible.y > 0.0;
    $$ if pick
    // Make small points easier to acquire without changing visible rendering.
    size = max(size, 12.0);
    // While measuring, hidden vertices of visible edges and faces can be snapped to.
    shown = shown || (u_material.measurement > 0 && settings.visible.z + settings.visible.w > 0.0);
    let outer = size / 2.0;
    $$ else
    let outer = size / 2.0 + half_pixel();
    $$ endif
    var varyings: Varyings;
    let position = vec4<f32>(center.xy + corner * 2.0 * outer / u_stdinfo.logical_size * center.w, center.zw);
    varyings.position = vec4<f32>(select(NOWHERE, position, shown && settings.visible.x > 0.0));
    varyings.offset = vec2<f32>(corner * outer);
    varyings.radius = f32(size / 2.0);
    varyings.color = vec4<f32>(display_color(load_s_colors(vertex), object, false));
    varyings.id = u32(instance_id(object));
    return varyings;
}

@fragment
fn fs_main(varyings: Varyings) -> FragmentOutput {
    let distance = length(varyings.offset);
    var out: FragmentOutput;
    $$ if pick
    if (distance > varyings.radius) { discard; }
    out.color = vec4<f32>(1.0);
    out.pick = pack_pick(varyings.id, varyings.position.z);
    $$ else
    let margin = half_pixel();
    let coverage = clamp((varyings.radius + margin - distance) / (2.0 * margin), 0.0, 1.0);
    if (coverage == 0.0) { discard; }
    out.color = vec4<f32>(varyings.color.rgb, varyings.color.a * coverage);
    $$ endif
    return out;
}
"""
        )


class WgpuBatch(BufferManager):
    """Collect drawings like the OpenGL batch, and keep their data in pygfx buffers."""

    def __init__(self) -> None:
        super().__init__(_dynamic_face_opacity=True)
        self.geometries: dict[str, gfx.Geometry] = {}
        self._transform_data: NDArray[np.float32] = np.empty((0, 4, 4), dtype=np.float32)
        self._settings_data: NDArray[np.float32] = np.empty((0, 12), dtype=np.float32)
        self.measurement_geometry: gfx.Geometry | None = None

    @property
    def has_translucent_faces(self) -> bool:
        """Whether any face needs the translucent pass."""
        # Runs every frame, so it must not visit the objects in Python.
        return any(self.elements[channel + "_transparent"].size for channel in _FACES) or bool((self._settings_data[:, _OPACITY] < 1.0).any())

    def _create_buffers(self) -> None:
        if not self.transforms:
            return
        transforms = np.asarray(self.transforms, dtype=np.float32).reshape(-1, 4, 4).transpose(0, 2, 1)
        self._transform_data = np.ascontiguousarray(transforms)
        self._settings_data = np.array(self.settings, dtype=np.float32).reshape(-1, 12)
        self._transform_buffer = gfx.Buffer(self._transform_data)
        self._settings_buffer = gfx.Buffer(self._settings_data)
        for channel, positions in self.positions.items():
            elements = self.elements[channel]
            if channel in _FACES:
                elements = np.concatenate((elements, self.elements[channel + "_transparent"]))
            if not elements.size:
                continue
            geometry = self.geometries[channel] = gfx.Geometry(
                positions=gfx.Buffer(positions.reshape(-1, 3)),
                colors=gfx.Buffer(self.colors[channel].reshape(-1, 4)),
                objects=gfx.Buffer(self.object_indices[channel].astype(np.uint32)),
                indices=gfx.Buffer(elements.astype(np.uint32)),
                transforms=self._transform_buffer,
                settings=self._settings_buffer,
            )
            if (normals := self.face_normals.get(channel)) is not None:
                geometry.normals = gfx.Buffer(normals.reshape(-1, 3))
        if self.arrowheads is not None and (geometry := self.geometries.get("_frontfaces_data")) is not None:
            geometry.arrowheads = gfx.Buffer(self.arrowheads.reshape(-1, 4))
        if self.measurement_point_elements.size:
            points = self.geometries["_points_data"]
            self.measurement_geometry = gfx.Geometry(
                positions=points.positions,
                colors=points.colors,
                objects=points.objects,
                indices=gfx.Buffer(self.measurement_point_elements.astype(np.uint32)),
                transforms=self._transform_buffer,
                settings=self._settings_buffer,
            )

    def _clear_gpu_buffers(self) -> None:
        self.geometries.clear()
        self.measurement_geometry = None

    def _upload_transform(self, index: int, matrix: "NDArray[np.float32]") -> None:
        self._transform_data[index] = matrix.reshape(4, 4).T
        self._transform_buffer.update_range(index, 1)

    def _upload_settings(self, index: int, settings: "NDArray[np.float32]") -> None:
        self._settings_data[index] = settings.ravel()
        self._settings_buffer.update_range(index, 1)

    def _upload_position(self, channel: str, vertex: int, position: tuple[float, float, float]) -> None:
        if (geometry := self.geometries.get(channel)) is not None:
            geometry.positions.data[vertex] = position
            geometry.positions.update_range(vertex, 1)
