"""Batched drawing for the wgpu viewport: buffers, materials and shaders.

Geometry stays merged, as in the OpenGL backend. Every vertex carries an object
index that looks up the object's transform and settings in storage buffers, so a
batch takes one draw per channel however many objects it holds.

Shaders write display colors without converting them to linear light. Blending
then matches the OpenGL backend, and the viewport reads the result unconverted.
The pygfx and realistic render modes are the exception for faces: pygfx's own
Blinn-Phong or physically based shading lights them in linear light, with the
scene's lights, and the result is encoded to display colors at the end.
"""

from typing import TYPE_CHECKING
from typing import Any
from typing import cast

import numpy as np
import pygfx as gfx
import wgpu
from pygfx.renderers.wgpu import BaseShader
from pygfx.renderers.wgpu import Binding
from pygfx.renderers.wgpu import GfxSampler
from pygfx.renderers.wgpu import GfxTextureView
from pygfx.renderers.wgpu import register_wgpu_render_function

from compas_viewer.scene.buffermanager import BufferManager

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from compas_viewer.scene.instances import Instances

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

    # The lighting uniforms of pygfx's MeshPhongMaterial and MeshStandardMaterial.
    uniform_type = dict(
        _BatchMaterial.uniform_type,
        specular_color="4xf4",
        shininess="f4",
        roughness="f4",
        metalness="f4",
        env_map_intensity="f4",
        env_map_max_mip_level="f4",
    )

    def __init__(self, *, translucent: bool = False, pick: bool = False) -> None:
        super().__init__(pick=pick, alpha_mode="weighted_blend" if translucent else "solid")
        self.translucent = translucent
        self.lighting = ""
        self.env_map = None
        # MeshPhongMaterial's defaults; a little shinier than MeshStandardMaterial's roughness of 1.
        self.set(specular_color=gfx.Color("#494949").rgba, shininess=30.0, roughness=0.45, metalness=0.0, env_map_intensity=0.6)
        if not pick:
            # Keep edges visible on their own faces. Picked depths stay exact for snapping.
            self.depth_bias = 1
            self.depth_bias_slope_scale = 1.0

    @property
    def lighting(self) -> str:
        """pygfx's lighting model for the faces: "phong", "pbr", or "" for the OpenGL look."""
        return self._store.lighting

    @lighting.setter
    def lighting(self, value: str) -> None:
        if value not in {"", "phong", "pbr"}:
            raise ValueError(f"Unknown lighting {value!r}.")
        self._store.lighting = value

    @property
    def env_map(self) -> "gfx.Texture | None":
        """A cube map that lights and reflects in physically based shading, or None."""
        return self._store.env_map

    @env_map.setter
    def env_map(self, texture: "gfx.Texture | None") -> None:
        if texture is not None:
            width, height, _ = texture.size
            self.set(env_map_max_mip_level=float(np.floor(np.log2(max(width, height))) + 1))
        self._store.env_map = texture


def studio_environment(size: int = 128) -> gfx.Texture:
    """Make a studio cube map: a bright sky over a darker floor, with two softboxes.

    The colors are display values. Z is up, as in COMPAS.
    """
    t = (np.arange(size) + 0.5) / size * 2.0 - 1.0
    u, v = np.meshgrid(t, t)
    one = np.ones_like(u)
    # The direction of each texel in the order WebGPU stores cube faces: +X, -X, +Y, -Y, +Z, -Z.
    faces = [(one, -v, -u), (-one, -v, u), (u, one, v), (u, -one, -v), (u, -v, one), (-u, -v, -one)]
    pixels = np.empty((6, size, size, 4), dtype=np.uint8)
    for index, (x, y, z) in enumerate(faces):
        direction = np.stack((x, y, z), axis=-1)
        direction /= np.linalg.norm(direction, axis=-1, keepdims=True)
        # pygfx samples cube maps at (-x, y, z), so undo that flip to get the world direction.
        world = direction * np.array([-1.0, 1.0, 1.0])
        height = world[..., 2]
        sky = np.interp(height, [-1.0, -0.05, 0.0, 0.25, 1.0], [0.32, 0.40, 0.78, 0.86, 0.94])
        rgb = sky[..., None] * np.array([1.0, 1.0, 1.02])
        for center, radius in (((-0.45, -0.35, 0.82), 0.33), ((0.85, 0.30, 0.42), 0.18)):
            axis = np.array(center) / np.linalg.norm(center)
            closeness = (world @ axis - np.cos(radius)) / (1.0 - np.cos(radius))
            rgb = np.maximum(rgb, np.clip(closeness * 4.0, 0.0, 1.0)[..., None])
        pixels[index, ..., :3] = np.round(np.clip(rgb, 0.0, 1.0) * 255)
        pixels[index, ..., 3] = 255
    return gfx.Texture(pixels, dim=2, size=(size, size, 6), generate_mipmaps=True)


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
        self._material_options(material, bindings)
        group = dict(enumerate(bindings))
        self.define_bindings(0, group)
        return {
            0: group,
            1: {
                0: Binding("s_transforms", storage, geometry.transforms, wgpu.ShaderStage.VERTEX),
                1: Binding("s_settings", storage, geometry.settings, wgpu.ShaderStage.VERTEX),
            },
        }

    def _material_options(self, material: Any, bindings: list[Binding]) -> None:
        """Set the template options a material asks for, and bind its environment map."""
        self["pick"] = material.pick
        self["translucent"] = getattr(material, "translucent", False)
        self["lighting"] = "" if material.pick else getattr(material, "lighting", "")
        env_map = getattr(material, "env_map", None)
        if self["lighting"] == "pbr" and env_map is not None:
            bindings.append(Binding("s_env_map", "sampler/filtering", GfxSampler("linear, linear, linear", "clamp, clamp"), wgpu.ShaderStage.FRAGMENT))
            bindings.append(Binding("t_env_map", "texture/auto", GfxTextureView(env_map, view_dim="cube"), wgpu.ShaderStage.FRAGMENT))
            self["USE_IBL"] = True
            self["env_mapping_mode"] = "CUBE-REFLECTION"
        self["receive_shadow"] = self["lighting"] != ""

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

$$ if receive_shadow
{$ include 'pygfx.light_shadow.wgsl' $}
$$ endif
$$ if lighting == 'phong'
{$ include 'pygfx.light_phong.wgsl' $}
$$ elif lighting == 'pbr'
{$ include 'pygfx.light_pbr.wgsl' $}
$$ endif
$$ if lighting
struct ReflectedLight {
    direct_diffuse: vec3<f32>,
    direct_specular: vec3<f32>,
    indirect_diffuse: vec3<f32>,
    indirect_specular: vec3<f32>,
};

$$ if lighting == 'pbr'
// Khronos PBR Neutral tone mapping: highlights roll off instead of clipping, base colors stay true.
fn tone_map(color: vec3<f32>) -> vec3<f32> {
    let start = 0.8 - 0.04;
    let desaturation = 0.15;
    let x = min(color.r, min(color.g, color.b));
    let offset = select(0.04, x - 6.25 * x * x, x < 0.08);
    var c = color - offset;
    let peak = max(c.r, max(c.g, c.b));
    if (peak < start) { return c; }
    let d = 1.0 - start;
    let new_peak = 1.0 - d * d / (peak + d - start);
    c *= new_peak / peak;
    let g = 1.0 - 1.0 / (desaturation * (peak - new_peak) + 1.0);
    return mix(c, vec3<f32>(new_peak), g);
}
$$ endif

// Encode linear light for display, as pygfx's output pass would.
fn physical_to_display(color: vec3<f32>) -> vec3<f32> {
    $$ if lighting == 'pbr'
    let c = clamp(tone_map(color), vec3<f32>(0.0), vec3<f32>(1.0));
    $$ else
    let c = clamp(color, vec3<f32>(0.0), vec3<f32>(1.0));
    $$ endif
    return select(1.055 * pow(c, vec3<f32>(1.0 / 2.4)) - 0.055, 12.92 * c, c <= vec3<f32>(0.0031308));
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
    var varyings: Varyings;
    var normal = vec3<f32>(0.0);
    $$ if lighting
    // pygfx's lighting works in world space.
    let m = s_transforms[object];
    let world_pos = m * vec4<f32>(load_s_positions(vertex), 1.0);
    varyings.world_pos = vec3<f32>(world_pos.xyz / world_pos.w);
    $$ else
    let m = u_stdinfo.cam_transform * s_transforms[object];
    $$ endif
    $$ if use_normals
    // The cofactor matrix transforms normals under any affine transform, reflections included.
    let cofactor = mat3x3<f32>(cross(m[1].xyz, m[2].xyz), cross(m[2].xyz, m[0].xyz), cross(m[0].xyz, m[1].xyz));
    normal = cofactor * load_s_normals(vertex);
    $$ endif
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
    $$ if lighting
    {
        // pygfx's own shading, with the scene's lights. Derivatives need
        // uniform control flow, so this runs for unlit fragments too.
        let flat_world = cross(dpdy(varyings.world_pos), dpdx(varyings.world_pos));
        let smooth_world = varyings.normal;
        var surface_normal = normalize(select(flat_world, smooth_world, dot(smooth_world, smooth_world) > 0.0));
        let view = select(
            normalize(u_stdinfo.cam_transform_inv[3].xyz - varyings.world_pos),
            (u_stdinfo.cam_transform_inv * vec4<f32>(0.0, 0.0, 1.0, 0.0)).xyz,
            is_orthographic()
        );
        // Faces are drawn from both sides, so light the side that faces the camera.
        surface_normal = select(surface_normal, -surface_normal, dot(surface_normal, view) < 0.0);
        let normal = surface_normal;
        let physical_albedo = srgb2physical(rgb);
        var reflected_light: ReflectedLight = ReflectedLight(vec3<f32>(0.0), vec3<f32>(0.0), vec3<f32>(0.0), vec3<f32>(0.0));
        var geometry: GeometricContext;
        geometry.position = varyings.world_pos;
        geometry.normal = normal;
        geometry.view_dir = view;
        $$ if lighting == 'phong'
        let specular_strength = 1.0;
        {$ include 'pygfx.light_phong_fragment.wgsl' $}
        $$ else
        {$ include 'pygfx.light_pbr_fragment.wgsl' $}
        $$ endif
        {$ include 'pygfx.light_punctual.wgsl' $}
        var irradiance = getAmbientLightIrradiance(u_ambient_light.color.rgb);
        $$ if USE_IBL is defined
        irradiance += getIBLIrradiance(normal);
        $$ endif
        RE_IndirectDiffuse(irradiance, geometry, material, &reflected_light);
        $$ if USE_IBL is defined
        RE_IndirectSpecular(getIBLRadiance(view, normal, material.roughness), getIBLIrradiance(normal), vec3<f32>(0.0), geometry, material, &reflected_light);
        $$ endif
        let physical_color = reflected_light.direct_diffuse + reflected_light.direct_specular + reflected_light.indirect_diffuse + reflected_light.indirect_specular;
        rgb = select(physical_to_display(physical_color), rgb, varyings.unlit != 0.0);
    }
    $$ else
    if (u_material.lighted > 0 && varyings.unlit == 0.0) {
        let smooth_normal = varyings.normal;
        let normal = normalize(select(flat_normal, smooth_normal, dot(smooth_normal, smooth_normal) > 0.0));
        let light = select(normalize(-varyings.view_pos), vec3<f32>(0.0, 0.0, 1.0), u_material.orthographic > 0);
        rgb *= max(dot(normal, light), 0.0);
    }
    $$ endif
    out.color = vec4<f32>(rgb, alpha);
    $$ endif
    return out;
}
"""
        )


class InstancedObject(gfx.WorldObject):
    """All instances of one instance set, drawn in one call."""


_INSTANCED_VERTEX = """
@vertex
fn vs_main(@builtin(vertex_index) index: u32, @builtin(instance_index) instance: u32) -> Varyings {
    let vertex = i32(load_s_indices(i32(index)));
    // The matrices are row-major, as in COMPAS; WGSL reads them by column.
    let model = transpose(s_transforms[instance]);
    let world = model * vec4<f32>(load_s_positions(vertex), 1.0);
    let view_pos = u_stdinfo.cam_transform * world;
    let shown = load_s_visible(i32(instance)) > 0.5;
    var varyings: Varyings;
    $$ if lighting
    varyings.world_pos = vec3<f32>(world.xyz / world.w);
    let m = model;
    $$ else
    let m = u_stdinfo.cam_transform * model;
    $$ endif
    let cofactor = mat3x3<f32>(cross(m[1].xyz, m[2].xyz), cross(m[2].xyz, m[0].xyz), cross(m[0].xyz, m[1].xyz));
    let range = load_s_range(0);
    var color = load_s_colors(i32(instance));
    if (range.y != 0u) {
        color = vec4<f32>(u_material.selection_color.rgb, color.a);
    }
    varyings.position = vec4<f32>(select(NOWHERE, u_stdinfo.projection_transform * view_pos, shown));
    varyings.view_pos = vec3<f32>(view_pos.xyz);
    varyings.normal = vec3<f32>(cofactor * load_s_normals(vertex));
    varyings.unlit = f32(0.0);
    varyings.color = vec4<f32>(color.rgb, color.a * u_material.opacity);
    varyings.id = u32(range.x + instance);
    return varyings;
}

"""


@register_wgpu_render_function(InstancedObject, FaceMaterial)
class InstancedFaceShader(FaceShader):
    """Draw every instance of a shape with the faces' own lighting and picking.

    The face shader's code is reused as it is; only the vertex stage differs. It reads the
    instance's matrix, color and visibility from the instance set's own arrays.
    """

    def get_bindings(self, wobject: InstancedObject, shared: Any, scene: Any) -> dict[int, dict[int, Binding]]:
        geometry: Any = wobject.geometry
        material: Any = wobject.material
        storage = "buffer/read_only_storage"
        bindings = [
            Binding("u_stdinfo", "buffer/uniform", shared.uniform_buffer),
            Binding("u_wobject", "buffer/uniform", wobject.uniform_buffer),
            Binding("u_material", "buffer/uniform", material.uniform_buffer),
            Binding("s_positions", storage, geometry.positions, wgpu.ShaderStage.VERTEX),
            Binding("s_normals", storage, geometry.normals, wgpu.ShaderStage.VERTEX),
            Binding("s_indices", storage, geometry.indices, wgpu.ShaderStage.VERTEX),
            Binding("s_colors", storage, geometry.colors, wgpu.ShaderStage.VERTEX),
            Binding("s_visible", storage, geometry.visible, wgpu.ShaderStage.VERTEX),
            Binding("s_range", storage, geometry.range, wgpu.ShaderStage.VERTEX),
        ]
        self["use_normals"] = True
        self["use_arrowheads"] = False
        self._material_options(material, bindings)
        group = dict(enumerate(bindings))
        self.define_bindings(0, group)
        return {
            0: group,
            1: {
                0: Binding("s_transforms", storage, geometry.transforms, wgpu.ShaderStage.VERTEX),
                1: Binding("s_settings", storage, geometry.settings, wgpu.ShaderStage.VERTEX),
            },
        }

    def get_code(self) -> str:
        code = super().get_code()
        start, end = code.index("@vertex"), code.index("@fragment")
        return code[:start] + _INSTANCED_VERTEX + code[end:]

    def get_render_info(self, wobject: InstancedObject, shared: Any) -> dict[str, Any]:
        geometry: Any = wobject.geometry
        return {"indices": (geometry.indices.nitems, geometry.transforms.nitems)}


class InstanceShadow(gfx.InstancedMesh):
    """Casts the shadows of an instance set in pygfx's shadow pass.

    pygfx's own constructor claims an object ID per instance in a Python loop, and has
    room for about a million; shadows need none, so the instance matrices are filled at
    once instead. Hidden instances get a zero matrix, which draws nothing.
    """

    def __init__(self, instances: "Instances", material: gfx.Material) -> None:
        geometry = gfx.Geometry(positions=gfx.Buffer(instances.vertices), indices=gfx.Buffer(instances.triangles.reshape(-1, 3)))
        gfx.WorldObject.__init__(self, geometry, material)
        self._morph_target_influences = None
        self._morph_target_names = []
        self._idmap = {}
        dtype = np.dtype([("matrix", np.float32, (4, 4)), ("global_id", np.uint32), ("_12_bytes_padding", np.uint8, (12,))])
        self._store.instance_buffer = gfx.Buffer(np.zeros(len(instances), dtype), nitems=len(instances), force_contiguous=True)
        self.cast_shadow = True
        self.update_rows(instances, 0, len(instances))

    def update_rows(self, instances: "Instances", start: int, stop: int) -> None:
        """Copy the matrices of rows ``start:stop``, transposed as pygfx reads them."""
        rows = slice(start, stop)
        matrices = instances.transformations[rows].transpose(0, 2, 1) * (instances.visible[rows] > 0.5)[:, None, None]
        self.instance_buffer.data["matrix"][rows] = matrices
        self.instance_buffer.update_range(start, stop - start)

    def __del__(self) -> None:
        gfx.WorldObject.__del__(self)


def instanced_geometry(instances: "Instances", first_pick_id: int) -> gfx.Geometry:
    """Wrap an instance set's arrays as GPU buffers without copying them."""
    return gfx.Geometry(
        positions=gfx.Buffer(instances.vertices),
        normals=gfx.Buffer(instances.normals),
        indices=gfx.Buffer(instances.triangles),
        transforms=gfx.Buffer(instances.transformations),
        colors=gfx.Buffer(instances.colors),
        visible=gfx.Buffer(instances.visible),
        # The first pick ID, and whether the set is selected.
        range=gfx.Buffer(np.array([[first_pick_id, 0, 0, 0]], dtype=np.uint32)),
        # The shared face code declares the batches' settings; instances do not read them.
        settings=gfx.Buffer(np.zeros((1, 12), dtype=np.float32)),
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


class ShadowCatcherMaterial(gfx.Material):
    """Darken the ground where the first directional light casts a shadow, and nothing else."""

    uniform_type = dict(gfx.Material.uniform_type, ground="4xf4", shadow_color="4xf4")

    def __init__(self) -> None:
        super().__init__(alpha_mode="blend", depth_write=False)
        data: Any = self.uniform_buffer.data
        data["shadow_color"] = (0.0, 0.0, 0.0, 0.42)
        self.place((0.0, 0.0, 0.0), 1.0)

    def place(self, center: "tuple[float, float, float]", radius: float) -> None:
        """Put the ground under the scene, at the height of the center."""
        data: Any = self.uniform_buffer.data
        data["ground"] = (*center, radius)
        self.uniform_buffer.update_full()


class ShadowCatcher(gfx.WorldObject):
    """A ground plane that only shows shadows."""


@register_wgpu_render_function(ShadowCatcher, ShadowCatcherMaterial)
class ShadowCatcherShader(BaseShader):
    type = "render"

    def get_bindings(self, wobject: ShadowCatcher, shared: Any, scene: Any) -> dict[int, dict[int, Binding]]:
        bindings = [
            Binding("u_stdinfo", "buffer/uniform", shared.uniform_buffer),
            Binding("u_wobject", "buffer/uniform", wobject.uniform_buffer),
            Binding("u_material", "buffer/uniform", cast("ShadowCatcherMaterial", wobject.material).uniform_buffer),
        ]
        group = dict(enumerate(bindings))
        self.define_bindings(0, group)
        return {0: group}

    def get_pipeline_info(self, wobject: ShadowCatcher, shared: Any) -> dict[str, Any]:
        return {"primitive_topology": wgpu.PrimitiveTopology.triangle_list, "cull_mode": wgpu.CullMode.none}

    def get_render_info(self, wobject: ShadowCatcher, shared: Any) -> dict[str, Any]:
        return {"indices": (6, 1)}

    def get_code(self) -> str:
        return """
{$ include 'pygfx.std.wgsl' $}
{$ include 'pygfx.light_common.wgsl' $}
{$ include 'pygfx.light_shadow.wgsl' $}

@vertex
fn vs_main(@builtin(vertex_index) index: u32) -> Varyings {
    var corners = array<vec2<f32>, 6>(vec2(-1.0, -1.0), vec2(1.0, -1.0), vec2(1.0, 1.0), vec2(-1.0, -1.0), vec2(1.0, 1.0), vec2(-1.0, 1.0));
    let corner = corners[index];
    let ground = u_material.ground;
    let world = vec3<f32>(ground.xy + corner * ground.w, ground.z);
    var varyings: Varyings;
    varyings.position = vec4<f32>(u_stdinfo.projection_transform * u_stdinfo.cam_transform * vec4<f32>(world, 1.0));
    varyings.world_pos = vec3<f32>(world);
    varyings.corner = vec2<f32>(corner);
    return varyings;
}

@fragment
fn fs_main(varyings: Varyings) -> FragmentOutput {
    var out: FragmentOutput;
    var lit = 1.0;
    $$ if num_dir_lights > 0
    let light = u_directional_lights[0];
    if (light.cast_shadow != 0) {
        let coords = light.light_view_proj_matrix * vec4<f32>(varyings.world_pos, 1.0);
        lit = get_shadow(u_shadow_map_dir_light, u_shadow_sampler, 0, coords, light.shadow_bias);
    }
    $$ endif
    // Fade towards the rim, so the ground has no visible edge.
    let fade = 1.0 - smoothstep(0.55, 1.0, length(varyings.corner));
    let color = u_material.shadow_color;
    out.color = vec4<f32>(color.rgb, color.a * (1.0 - lit) * fade);
    return out;
}
"""


class WgpuBatch(BufferManager):
    """Collect drawings like the OpenGL batch, and keep their data in pygfx buffers."""

    def __init__(self) -> None:
        super().__init__(_dynamic_face_opacity=True)
        self.geometries: dict[str, gfx.Geometry] = {}
        self._transform_data: NDArray[np.float32] = np.empty((0, 4, 4), dtype=np.float32)
        self._settings_data: NDArray[np.float32] = np.empty((0, 12), dtype=np.float32)
        self.measurement_geometry: gfx.Geometry | None = None
        self._shadow_geometry: gfx.Geometry | None = None
        self._shadow_dirty = True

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

    def shadow_geometry(self) -> "gfx.Geometry | None":
        """The visible opaque faces in world coordinates, for pygfx's shadow pass.

        That pass draws one transform per object, while a batch keeps a transform per drawing.
        """
        if not self._shadow_dirty:
            return self._shadow_geometry
        self._shadow_dirty = False
        self._shadow_geometry = None
        channel = "_frontfaces_data"
        elements = self.elements.get(channel)
        if elements is None or not elements.size or channel not in self.positions:
            return None
        positions = self.positions[channel].reshape(-1, 3).astype(np.float64)
        objects = self.object_indices[channel].astype(np.intp)
        # The transforms are stored transposed, as WGSL reads matrices by column.
        matrices = self._transform_data[objects].astype(np.float64)
        world = np.einsum("nji,nj->ni", matrices[:, :3, :3], positions) + matrices[:, 3, :3]
        visible = self._settings_data[:, 0] * self._settings_data[:, 3] * (self._settings_data[:, _OPACITY] >= 1.0) > 0
        triangles = elements.reshape(-1, 3)
        triangles = triangles[visible[objects[triangles[:, 0]]]]
        if not triangles.size:
            return None
        self._shadow_geometry = gfx.Geometry(positions=world.astype(np.float32), indices=triangles.astype(np.uint32))
        return self._shadow_geometry

    def _clear_gpu_buffers(self) -> None:
        self.geometries.clear()
        self.measurement_geometry = None
        self._shadow_geometry = None
        self._shadow_dirty = True

    def _upload_transform(self, index: int, matrix: "NDArray[np.float32]") -> None:
        self._transform_data[index] = matrix.reshape(4, 4).T
        self._transform_buffer.update_range(index, 1)
        self._shadow_dirty = True

    def _upload_settings(self, index: int, settings: "NDArray[np.float32]") -> None:
        self._settings_data[index] = settings.ravel()
        self._settings_buffer.update_range(index, 1)
        self._shadow_dirty = True

    def _upload_position(self, channel: str, vertex: int, position: tuple[float, float, float]) -> None:
        if (geometry := self.geometries.get(channel)) is not None:
            geometry.positions.data[vertex] = position
            geometry.positions.update_range(vertex, 1)
            self._shadow_dirty = True
