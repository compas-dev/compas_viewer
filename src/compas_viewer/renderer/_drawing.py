"""CPU drawing inputs and conversion from a Core Scene."""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field
from itertools import product
from math import hypot
from typing import TYPE_CHECKING
from typing import NamedTuple

import numpy as np

from compas.colors import Color
from compas.datastructures import Graph
from compas.datastructures import Mesh
from compas.datastructures import VolMesh
from compas.geometry import Arc
from compas.geometry import Bezier
from compas.geometry import Box
from compas.geometry import Brep
from compas.geometry import Capsule
from compas.geometry import Circle
from compas.geometry import Cone
from compas.geometry import ConicalSurface
from compas.geometry import Curve
from compas.geometry import Cylinder
from compas.geometry import CylindricalSurface
from compas.geometry import Ellipse
from compas.geometry import Frame
from compas.geometry import Hyperbola
from compas.geometry import Line
from compas.geometry import LineCurve
from compas.geometry import NurbsCurve
from compas.geometry import NurbsSurface
from compas.geometry import Parabola
from compas.geometry import PlanarRegion
from compas.geometry import PlanarSurface
from compas.geometry import Plane
from compas.geometry import Point
from compas.geometry import Pointcloud
from compas.geometry import Polygon
from compas.geometry import PolygonalSurface
from compas.geometry import Polyhedron
from compas.geometry import Polyline
from compas.geometry import Sphere
from compas.geometry import SphericalSurface
from compas.geometry import Surface
from compas.geometry import ToroidalSurface
from compas.geometry import Torus
from compas.geometry import Vector
from compas.geometry import transform_points_numpy
from compas.itertools import linspace
from compas.scene import FrameObject
from compas.scene import GeometryObject
from compas.scene import GraphObject as CoreGraphObject
from compas.scene import MeshObject as CoreMeshObject
from compas.scene import PlaneObject
from compas.scene import ShapeObject
from compas.scene import SurfaceObject
from compas.scene import VectorObject
from compas.scene import VolMeshObject
from compas_viewer._scene_document import visible_scene_objects
from compas_viewer.config import Config
from compas_viewer.scene.graphobject import GraphObject
from compas_viewer.scene.meshobject import MeshObject

from ._glyphs import _glyph_drawing
from ._volmesh import _volmesh_drawing

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Iterator
    from collections.abc import Sequence
    from uuid import UUID

    from numpy.typing import NDArray

    from compas.geometry import Transformation
    from compas.scene import Scene
    from compas.scene import SceneObject
    from compas.typing import RealInput
    from compas_viewer.scene.sceneobject import ShaderDataType


_PARAMETRIC_SURFACES = (PlanarSurface, CylindricalSurface, ConicalSurface, SphericalSurface, ToroidalSurface, NurbsSurface)


@dataclass(eq=False, slots=True)
class Drawing:
    """CPU geometry channels and settings consumed by the buffer manager."""

    _frontfaces_data: ShaderDataType | None = None
    _backfaces_data: ShaderDataType | None = None
    _lines_data: ShaderDataType | None = None
    _points_data: ShaderDataType | None = None
    _frontfaces_normals: NDArray[np.float32] | None = None
    _backfaces_normals: NDArray[np.float32] | None = None
    _arrowhead_data: tuple[tuple[float, float, float, float], ...] | None = None
    _measurement_points: bool = False
    transformation: Transformation | None = None
    show: bool = True
    show_faces: bool = True
    show_lines: bool = False
    show_points: bool = False
    opacity: float = 1.0
    pointsize: float = 1.0
    linewidth: float = 1.0
    is_selected: bool = False
    instance_color: Color = field(default_factory=Color.black)
    _mesh_vertices: dict[str, tuple[NDArray[np.float64], NDArray[np.object_]]] | None = None

    def _visible_positions(self) -> Iterator[NDArray[np.float64]]:
        if not self.show:
            return
        for enabled, data in (
            (self.show_points, self._points_data),
            (self.show_lines, self._lines_data),
            (self.show_faces, self._frontfaces_data),
            (self.show_faces, self._backfaces_data),
        ):
            if not enabled or data is None or not len(data[2]):
                continue
            positions = np.asarray(data[0], dtype=np.float64).reshape(-1, 3)
            used = np.zeros(len(positions), dtype=bool)
            used[np.asarray(data[2], dtype=np.intp).ravel()] = True
            points = positions[used]
            if self.transformation is not None:
                points = transform_points_numpy(points, self.transformation.matrix)
            yield points
            if data is self._frontfaces_data and self._arrowhead_data is not None:
                tip, base, _ = points
                # Account for the shader's projected width and end-on length in Zoom Extents.
                radius = float(np.linalg.norm(tip - base)) * hypot(self._arrowhead_data[1][3], 0.25)
                yield base + radius * np.asarray(list(product((-1, 1), repeat=3)))

    def move_vertex(self, vertex: int, position: tuple[float, float, float]) -> dict[str, NDArray[np.intp]]:
        assert self._mesh_vertices is not None
        changed = {}
        for channel, (positions, keys) in self._mesh_vertices.items():
            rows = np.flatnonzero(keys == vertex)
            if rows.size:
                positions[rows] = position
                changed[channel] = rows
        return changed


class _DrawingSettings(NamedTuple):
    points: bool
    lines: bool
    faces: bool
    pointsize: float
    linewidth: float
    opacity: float

    def apply(self, drawing: Drawing) -> None:
        drawing.show_points, drawing.show_lines, drawing.show_faces, drawing.pointsize, drawing.linewidth, drawing.opacity = self

    def has_channels(self, drawing: Drawing) -> bool:
        return (
            (not self.points or drawing._points_data is not None)
            and (not self.lines or drawing._lines_data is not None)
            and (not self.faces or drawing._frontfaces_data is not None)
        )


@dataclass(slots=True)
class _BrepTopologyVisibility:
    show_edges: bool = False
    show_vertices: bool = False

    def apply(self, drawing: Drawing) -> None:
        drawing.show_lines = self.show_edges
        drawing.show_points = self.show_vertices


def _drawing_settings(target: SceneObject, brep_topology: _BrepTopologyVisibility | None = None) -> _DrawingSettings | None:
    if isinstance(target, CoreMeshObject):
        return _DrawingSettings(bool(target.show_vertices), bool(target.show_edges), bool(target.show_faces), target.vertexsize, target.edgewidth, target.opacity)
    if isinstance(target, CoreGraphObject):
        return _DrawingSettings(bool(target.show_nodes), bool(target.show_edges), False, target.nodesize, target.edgewidth, target.opacity)
    if isinstance(target, VolMeshObject):
        return _DrawingSettings(
            bool(target.show_vertices), bool(target.show_edges), bool(target.show_faces or target.show_cells), target.vertexsize, target.edgewidth, target.opacity
        )
    if isinstance(target, FrameObject):
        return _DrawingSettings(target.show_points, target.show_lines, False, target.pointsize, target.linewidth, target.opacity)
    if isinstance(target, VectorObject):
        return _DrawingSettings(False, target.show_lines, target.show_surfaces, target.pointsize, target.linewidth, target.opacity)
    if isinstance(target, GeometryObject):
        item = target.item
        if isinstance(item, (Point, Pointcloud)):
            return _DrawingSettings(target.show_points, False, False, target.pointsize, target.linewidth, target.opacity)
        if isinstance(item, (Capsule, Cone, Cylinder, Torus)):
            return _DrawingSettings(target.show_points, False, target.show_surfaces, target.pointsize, target.linewidth, target.opacity)
        if isinstance(item, Brep):
            return _DrawingSettings(
                brep_topology.show_vertices if brep_topology else False,
                brep_topology.show_edges if brep_topology else False,
                target.show_surfaces,
                target.pointsize,
                target.linewidth,
                target.opacity,
            )
        if isinstance(target, SurfaceObject) and isinstance(item, _PARAMETRIC_SURFACES):
            return _DrawingSettings(False, False, target.show_surfaces, target.pointsize, target.linewidth, target.opacity)
        if isinstance(item, Curve):
            return _DrawingSettings(target.show_points, True, False, target.pointsize, target.linewidth, target.opacity)
        faces = target.show_surfaces and not isinstance(item, (Line, Polyline))
        return _DrawingSettings(target.show_points, target.show_lines, faces, target.pointsize, target.linewidth, target.opacity)
    return None


def unsupported_drawing(target: SceneObject) -> Drawing | None:
    """Report a visible object for which the viewport has no converter."""
    raise TypeError(f"Standalone viewport cannot draw {type(target.item).__name__} for scene object {target.name!r}.")


def scene_drawings(
    scene: Scene, convert_extension: Callable[[SceneObject], Drawing | None] = unsupported_drawing, *, vectorsize: float = Config.vectorsize
) -> dict[UUID, Drawing]:
    """Convert supported visible geometry using its authored scene settings."""
    return {target.guid: drawing for target in visible_scene_objects(scene) if (drawing := scene_drawing(scene, target, convert_extension, vectorsize=vectorsize)) is not None}


def scene_drawing(scene: Scene, target: SceneObject, convert_extension: Callable[[SceneObject], Drawing | None], *, vectorsize: float = Config.vectorsize) -> Drawing | None:
    item = target.item
    if item is None:
        return None
    if isinstance(target, ShapeObject) and isinstance(item, Sphere):
        drawing = _sphere_drawing(target, item)
    elif isinstance(target, ShapeObject) and isinstance(item, Box):
        drawing = _box_drawing(target, item)
    elif isinstance(target, ShapeObject) and isinstance(item, Cone):
        drawing = _cone_drawing(target, item)
    elif isinstance(target, ShapeObject) and isinstance(item, Cylinder):
        drawing = _cylinder_drawing(target, item)
    elif isinstance(target, ShapeObject) and isinstance(item, Capsule):
        drawing = _capsule_drawing(target, item)
    elif isinstance(target, ShapeObject) and isinstance(item, Torus):
        drawing = _torus_drawing(target, item)
    elif isinstance(target, SurfaceObject) and isinstance(item, _PARAMETRIC_SURFACES):
        drawing = _parametric_surface_drawing(target, item)
    elif isinstance(target, GeometryObject) and isinstance(item, Brep):
        drawing = _brep_drawing(target, item)
    elif isinstance(target, GeometryObject) and isinstance(item, (Point, Pointcloud)):
        drawing = _point_drawing(target, item.points if isinstance(item, Pointcloud) else (item,))
    elif isinstance(target, GeometryObject) and isinstance(item, (Arc, Circle, Ellipse)):
        drawing = _point_drawing(target, (item.center,))
        # Core still stores zero-sweep arcs, but they have no stroke to sample.
        points = [] if isinstance(item, Arc) and item.angle == 0.0 else [list(point) for point in item.to_polyline()]
        drawing._lines_data = _line_data(target, points)
    elif isinstance(target, GeometryObject) and isinstance(item, (Bezier, Hyperbola, LineCurve, NurbsCurve, Parabola)):
        if isinstance(item, LineCurve):
            polyline = item.to_polyline(n=1)
        elif isinstance(item, (Parabola, Hyperbola)):
            polyline = item.to_polyline(domain=(-1.0, 1.0))
        else:
            polyline = item.to_polyline()
        start, end = polyline.start, polyline.end
        endpoints = (start,) if tuple(start) == tuple(end) else (start, end)
        drawing = _point_drawing(target, endpoints)
        drawing._lines_data = _line_data(target, [list(point) for point in polyline])
    elif isinstance(target, GeometryObject) and isinstance(item, (Line, Polyline)):
        drawing = _linear_drawing(target, item)
    elif isinstance(target, GeometryObject) and isinstance(item, (Polygon, PlanarRegion)):
        drawing = _polygon_drawing(target, item)
    elif isinstance(target, GeometryObject) and isinstance(item, Polyhedron):
        drawing = _polygonal_surface_drawing(target, item.boundary)
    elif isinstance(target, GeometryObject) and isinstance(item, PolygonalSurface):
        drawing = _polygonal_surface_drawing(target, item)
    elif (
        (isinstance(target, FrameObject) and isinstance(item, Frame))
        or (isinstance(target, PlaneObject) and isinstance(item, Plane))
        or (isinstance(target, VectorObject) and isinstance(item, Vector))
    ):
        drawing = _glyph_drawing(target, vectorsize=vectorsize)
    elif isinstance(target, CoreMeshObject) and isinstance(item, Mesh):
        drawing = _mesh_drawing(scene, target)
    elif isinstance(target, CoreGraphObject) and isinstance(item, Graph):
        drawing = _graph_drawing(scene, target)
    elif isinstance(target, VolMeshObject) and isinstance(item, VolMesh):
        drawing = _volmesh_drawing(target)
    else:
        return convert_extension(target)
    settings = _drawing_settings(target)
    assert settings is not None
    settings.apply(drawing)
    return drawing


def _point_drawing(target: GeometryObject, points: Sequence[Point]) -> Drawing:
    return Drawing(
        _points_data=([list(point) for point in points], [target.pointcolor or target.color] * len(points), range(len(points))),
        transformation=target.worldtransformation,
    )


def _line_data(target: GeometryObject, points: list[list[float]]) -> ShaderDataType:
    segments = [(i - 1, i) for i in range(1, len(points)) if points[i - 1] != points[i]]
    return points, [target.linecolor or target.color] * len(points), segments


def _linear_drawing(target: GeometryObject, item: Line | Polyline) -> Drawing:
    points = [list(point) for point in item]
    return Drawing(
        _lines_data=_line_data(target, points),
        _points_data=(points, [target.pointcolor or target.color] * len(points), range(len(points))),
        _measurement_points=True,
        transformation=target.worldtransformation,
    )


def _graph_drawing(scene: Scene, target: CoreGraphObject) -> Drawing:
    source = GraphObject(sceneobject=target, runtime=scene)
    return Drawing(
        _lines_data=source._read_lines_data() if source.show_lines else None,
        _points_data=source._read_points_data() if source.show_points else None,
        transformation=target.worldtransformation,
    )


def _sphere_drawing(target: ShapeObject, sphere: Sphere) -> Drawing:
    surface = sphere.to_polygonal_surface(nu=target.u, nv=target.v)
    drawing = _polygonal_surface_drawing(target, surface, prepare_faces=True)
    assert drawing._frontfaces_data is not None
    positions, _, _ = drawing._frontfaces_data
    radial = np.asarray(positions, dtype=np.float64) - np.asarray(list(sphere.base), dtype=np.float64)
    drawing._frontfaces_normals = (radial / sphere.radius).astype(np.float32)
    drawing._backfaces_normals = -drawing._frontfaces_normals
    return drawing


def _box_drawing(target: ShapeObject, box: Box) -> Drawing:
    surface = box.to_polygonal_surface()
    # Boxes have known quad topology, including when a dimension collapses.
    triangles = [triangle for a, b, c, d in surface.faces for triangle in ((a, b, c), (a, c, d))]
    return _polygonal_surface_drawing(target, surface, triangles=triangles)


def _cone_drawing(target: ShapeObject, cone: Cone) -> Drawing:
    surface = cone.to_polygonal_surface(nu=target.u)
    vertices = np.asarray(surface.vertices, dtype=np.float64)
    faces = np.asarray(surface.faces, dtype=np.intp)
    # Core's triangles end at the base center or the apex. Split the rim
    # between the flat base and smooth side.
    apex_index = len(vertices) - 1
    side_faces = faces[faces[:, 2] == apex_index]
    base_faces = faces[faces[:, 2] == 0]
    rim = vertices[1:apex_index]
    base = vertices[:apex_index]
    axis = np.asarray(list(cone.frame.zaxis), dtype=np.float64)
    radial = (rim - vertices[0]) / cone.radius
    side_normals = (cone.height * radial + cone.radius * axis) / np.hypot(cone.height, cone.radius)
    base_normals = np.broadcast_to(-axis, base.shape)
    # The apex has no single normal. A zero there lets fragment normalization
    # preserve the side normal along each generator all the way to the tip.
    normals = np.concatenate((side_normals, np.zeros((1, 3)), base_normals)).astype(np.float32)
    side = vertices[1:]
    positions = np.concatenate((side, base))
    triangles = np.concatenate((side_faces - 1, base_faces + len(side)))
    colors = [target.surfacecolor or target.color] * len(positions)
    drawing = _point_drawing(target, (cone.frame.point, cone.axis.end))
    drawing._frontfaces_data = (positions, colors, triangles)
    drawing._backfaces_data = (positions, colors, triangles[:, ::-1])
    drawing._frontfaces_normals = normals
    drawing._backfaces_normals = -normals
    return drawing


def _cylinder_drawing(target: ShapeObject, cylinder: Cylinder) -> Drawing:
    surface = cylinder.to_polygonal_surface(nu=target.u)
    vertices = np.asarray(surface.vertices, dtype=np.float64)
    vertex_count = len(vertices)
    # The cylinder's side quads and cap triangles share rim positions. Keep
    # the cap copies separate so smooth side normals stop at the rims.
    triangles = []
    for face in surface.faces:
        if len(face) == 4:
            a, b, c, d = face
            triangles.extend(((a, b, c), (a, c, d)))
        else:
            a, b, c = face
            triangles.append((a + vertex_count, b + vertex_count, c + vertex_count))

    axis = np.asarray(list(cylinder.frame.zaxis), dtype=np.float64)
    offsets = vertices - np.asarray(list(cylinder.frame.point), dtype=np.float64)
    radial = (offsets - (offsets @ axis)[:, None] * axis) / cylinder.radius
    # Core interleaves the upper and lower ring vertices and cap centers.
    cap_normals = np.empty_like(vertices)
    cap_normals[::2] = axis
    cap_normals[1::2] = -axis
    normals = np.concatenate((radial, cap_normals)).astype(np.float32)
    positions = np.concatenate((vertices, vertices))
    colors = [target.surfacecolor or target.color] * len(positions)
    drawing = _point_drawing(target, (cylinder.start, cylinder.end))
    drawing._frontfaces_data = (positions, colors, triangles)
    drawing._backfaces_data = (positions, colors, [(c, b, a) for a, b, c in triangles])
    drawing._frontfaces_normals = normals
    drawing._backfaces_normals = -normals
    return drawing


def _capsule_drawing(target: ShapeObject, capsule: Capsule) -> Drawing:
    boundary = capsule.to_polygonal_surface(nu=target.u, nv=target.v)
    positions = np.asarray(boundary.vertices, dtype=np.float64)
    axis = np.asarray(list(capsule.frame.zaxis), dtype=np.float64)
    offsets = positions - np.asarray(list(capsule.frame.point), dtype=np.float64)
    half_height = 0.5 * capsule.height
    closest = np.clip(offsets @ axis, -half_height, half_height)[:, None] * axis
    normals = (offsets - closest) / capsule.radius if capsule.radius else np.zeros_like(positions)
    start, end = capsule.start, capsule.end
    drawing = _point_drawing(target, (start,) if tuple(start) == tuple(end) else (start, end))
    _set_smooth_faces(target, drawing, positions, _structured_triangles(boundary, positions), normals)
    return drawing


def _torus_drawing(target: ShapeObject, torus: Torus) -> Drawing:
    boundary = torus.to_polygonal_surface(nu=target.u, nv=target.v)
    positions = np.asarray(boundary.vertices, dtype=np.float64)
    xaxis, yaxis, zaxis = (np.asarray(list(axis), dtype=np.float64) for axis in (torus.frame.xaxis, torus.frame.yaxis, torus.frame.zaxis))
    u = np.arange(target.u) * (2 * np.pi / target.u)
    v = np.arange(target.v) * (2 * np.pi / target.v)
    # Core lists each U ring in V order. Parameter normals remain defined
    # even if an inner ring rounds onto the axis in world coordinates.
    radial = np.cos(u)[:, None] * xaxis + np.sin(u)[:, None] * yaxis
    normals = np.cos(v)[None, :, None] * radial[:, None, :] + np.sin(v)[None, :, None] * zaxis
    drawing = _point_drawing(target, (torus.center,))
    _set_smooth_faces(target, drawing, positions, _structured_triangles(boundary, positions), normals.reshape(-1, 3))
    return drawing


def _parametric_surface_drawing(target: SurfaceObject, surface: Surface) -> Drawing:
    periodic_u, periodic_v = surface.is_periodic_u, surface.is_periodic_v
    # A full ring needs three cells, and a pole-to-pole grid needs an interior ring.
    nu = max(target.u, 3) if periodic_u else target.u
    nv = max(target.v, 3) if periodic_v else target.v
    if isinstance(surface, SphericalSurface):
        nv = max(nv, 2)
    boundary = surface.to_polygonal_surface(nu=nu, nv=nv)
    grid = np.asarray(boundary.vertices, dtype=np.float64).reshape(nu + 1, nv + 1, 3)
    u = list(linspace(*surface.domain_u, nu + 1))
    v = list(linspace(*surface.domain_v, nv + 1))
    normals = _surface_normals(surface, u, v).reshape(grid.shape)

    # Keep opposite copies of a periodic boundary identical for rendering and picking.
    if periodic_u:
        grid[-1], normals[-1] = grid[0], normals[0]
    if periodic_v:
        grid[:, -1], normals[:, -1] = grid[:, 0], normals[:, 0]
    if isinstance(surface, ConicalSurface):
        grid[:, -1], normals[:, -1] = grid[0, -1], 0
    elif isinstance(surface, SphericalSurface):
        grid[:, 0], normals[:, 0] = grid[0, 0], normals[0, 0]
        grid[:, -1], normals[:, -1] = grid[0, -1], normals[0, -1]

    positions = grid.reshape(-1, 3)
    triangles = _structured_triangles(boundary, positions)
    if isinstance(surface, SphericalSurface):
        # Increasing polar angle winds Core's grid inward.
        triangles = triangles[:, ::-1]
    drawing = Drawing(transformation=target.worldtransformation)
    _set_smooth_faces(target, drawing, positions, triangles, normals.reshape(-1, 3))
    return drawing


def _surface_normals(surface: Surface, u: Sequence[float], v: Sequence[float]) -> NDArray[np.float64]:
    normals = np.zeros((len(u) * len(v), 3), dtype=np.float64)
    for index, (a, b) in enumerate(product(u, v)):
        try:
            normals[index] = list(surface.normal_at(a, b))
        except RuntimeError as error:
            if not isinstance(surface, NurbsSurface) or "[LProp_NotDefined]" not in str(error):
                raise
            # OCC has no normal at a singular sample. The surrounding normals
            # still interpolate, with the shader's face normal as a fallback.
    return normals


def _structured_triangles(boundary: PolygonalSurface, positions: NDArray[np.float64]) -> NDArray[np.intp]:
    triangles = []
    for face in boundary.faces:
        if len(face) == 4:
            a, b, c, d = face
            triangles.extend(((a, b, c), (a, c, d)))
        else:
            a, b, c = face
            triangles.append((a, b, c))
    indices = np.asarray(triangles, dtype=np.intp)
    # At collapsed rows only one half of the quad has area.
    corners = positions[indices]
    cross = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    return indices[np.any(cross != 0, axis=1)]


def _set_smooth_faces(target: GeometryObject, drawing: Drawing, positions: NDArray[np.float64], triangles: NDArray[np.intp], normals: NDArray[np.float64]) -> None:
    colors = [target.surfacecolor or target.color] * len(positions)
    drawing._frontfaces_data = (positions, colors, triangles)
    drawing._backfaces_data = (positions, colors, triangles[:, ::-1])
    drawing._frontfaces_normals = normals.astype(np.float32)
    drawing._backfaces_normals = -drawing._frontfaces_normals


def _brep_drawing(target: GeometryObject, brep: Brep) -> Drawing:
    tessellation = brep.to_tessellation()
    positions = np.asarray(tessellation.vertices, dtype=np.float64).reshape(-1, 3)
    triangles = np.asarray(tessellation.triangles, dtype=np.intp).reshape(-1, 3)
    if tessellation.vertex_normals is not None:
        normals = np.asarray(tessellation.vertex_normals, dtype=np.float64).reshape(-1, 3)
    else:
        # OCC shares indices within each native face and keeps adjacent faces
        # separate. Average by index so shading preserves sharp joins.
        normals = _indexed_vertex_normals(positions, triangles)
    drawing = _point_drawing(target, brep.points)
    edge_points: list[list[RealInput]] = []
    segments: list[tuple[int, int]] = []
    for polyline in tessellation.polylines:
        points = [list(point) for point in polyline]
        offset = len(edge_points)
        segments.extend((offset + i - 1, offset + i) for i in range(1, len(points)) if points[i - 1] != points[i])
        edge_points.extend(points)
    drawing._lines_data = (edge_points, [target.linecolor or target.color] * len(edge_points), segments)
    _set_smooth_faces(target, drawing, positions, triangles, normals)
    return drawing


def _indexed_vertex_normals(positions: NDArray[np.float64], triangles: NDArray[np.intp]) -> NDArray[np.float64]:
    corners = positions[triangles]
    edges = np.roll(corners, -1, axis=1) - corners
    face_normals = np.cross(edges[:, 0], -edges[:, 2])
    areas = np.linalg.norm(face_normals, axis=1)
    normals = np.zeros_like(positions)
    # Corner angles keep a large triangle from dominating a shared normal.
    valid = areas > 0
    edges, areas = edges[valid], areas[valid]
    corner_dots = -np.einsum("ijk,ijk->ij", edges, np.roll(edges, 1, axis=1))
    angles = np.arctan2(areas[:, None], corner_dots)
    unit_faces = face_normals[valid] / areas[:, None]
    contributions = angles[:, :, None] * unit_faces[:, None, :]
    np.add.at(normals, triangles[valid].ravel(), contributions.reshape(-1, 3))
    lengths = np.linalg.norm(normals, axis=1, keepdims=True)
    np.divide(normals, lengths, out=normals, where=lengths > 0)
    return normals


def _polygonal_surface_drawing(
    target: GeometryObject,
    surface: PolygonalSurface,
    *,
    prepare_faces: bool = False,
    triangles: Sequence[Sequence[int]] | None = None,
) -> Drawing:
    vertices = surface.vertices
    positions = vertices
    if triangles is None and (prepare_faces or target.show_surfaces):
        try:
            tessellation = surface.triangulated()
        except ValueError:
            reduced = _collapse_polygonal_quad_edges(surface)
            if reduced is None:
                raise
            tessellation = reduced.triangulated()
        positions, triangles = tessellation.vertices, tessellation.triangles
    return _polygonal_channels(target, vertices, surface.edges, positions, triangles)


def _polygon_drawing(target: GeometryObject, polygon: Polygon | PlanarRegion) -> Drawing:
    boundaries = polygon.boundaries if isinstance(polygon, PlanarRegion) else [polygon]
    vertices: list[list[RealInput]] = []
    edges: list[tuple[int, int]] = []
    for boundary in boundaries:
        offset = len(vertices)
        count = len(boundary.points)
        vertices.extend(list(point) for point in boundary.points)
        edges.extend((offset + i, offset + (i + 1) % count) for i in range(count))
    if target.show_surfaces:
        tessellation = polygon.triangulated()
        return _polygonal_channels(target, vertices, edges, tessellation.vertices, tessellation.triangles)
    return _polygonal_channels(target, vertices, edges, vertices, None)


def _polygonal_channels(
    target: GeometryObject,
    vertices: Sequence[Sequence[RealInput]],
    edges: Sequence[tuple[int, int]],
    positions: Sequence[Sequence[RealInput]],
    triangles: Sequence[Sequence[int]] | None,
) -> Drawing:
    frontfaces = backfaces = None
    if triangles is not None:
        colors = [target.surfacecolor or target.color] * len(positions)
        frontfaces = (positions, colors, triangles)
        backfaces = (positions, colors, [(c, b, a) for a, b, c in triangles])

    return Drawing(
        _frontfaces_data=frontfaces,
        _backfaces_data=backfaces,
        _lines_data=(vertices, [target.linecolor or target.color] * len(vertices), edges),
        _points_data=(vertices, [target.pointcolor or target.color] * len(vertices), range(len(vertices))),
        transformation=target.worldtransformation,
    )


def _collapse_polygonal_quad_edges(surface: PolygonalSurface) -> PolygonalSurface | None:
    """Remove collapsed quad edges from explicit structured conversions for drawing."""
    positions = np.asarray(surface.vertices, dtype=np.float64)
    tolerance = 8 * np.finfo(np.float64).eps * float(np.ptp(positions, axis=0).max())
    faces = []
    changed = False
    for face in surface.faces:
        if len(face) == 4:
            corners = positions[face]
            edge_lengths = np.linalg.norm(corners - np.roll(corners, 1, axis=0), axis=1)
            reduced = [index for index, length in zip(face, edge_lengths, strict=True) if length > tolerance]
            changed |= len(reduced) != len(face)
            face = reduced
        if len(face) >= 3:
            faces.append(face)
    return PolygonalSurface(surface.vertices, faces) if changed else None


def _mesh_drawing(scene: Scene, target: CoreMeshObject) -> Drawing:
    # Reuse the mesh's CPU channel extraction, including per-face vertex splits.
    source = MeshObject(sceneobject=target, runtime=scene)
    track_vertices = not (source.show_lines and target.hide_coplanaredges) and (not source.show_faces or all(len(vertices) in (3, 4) for vertices in target.mesh.face.values()))
    vertices = {} if track_vertices else None

    def channel_data(channel: str, data: ShaderDataType, keys: list[int] | None) -> ShaderDataType:
        if vertices is None or keys is None:
            return data
        positions = np.asarray(data[0], dtype=np.float64).reshape(-1, 3)
        vertices[channel] = positions, np.asarray(keys, dtype=object)
        return positions, data[1], data[2]

    front_keys = [] if track_vertices else None
    back_keys = [] if track_vertices else None
    line_keys = [] if track_vertices else None
    drawing = Drawing(
        _frontfaces_data=channel_data("_frontfaces_data", source._read_frontfaces_data(front_keys), front_keys) if source.show_faces else None,
        _backfaces_data=channel_data("_backfaces_data", source._read_backfaces_data(back_keys), back_keys) if source.show_faces else None,
        _lines_data=channel_data("_lines_data", source._read_lines_data(line_keys), line_keys) if source.show_lines else None,
        _measurement_points=True,
        transformation=target.worldtransformation,
        _mesh_vertices=vertices,
    )
    if source.show_points or source.show_lines or source.show_faces:
        point_keys = list(target.mesh.vertices()) if track_vertices else None
        drawing._points_data = channel_data("_points_data", source._read_points_data(), point_keys)
    return drawing
