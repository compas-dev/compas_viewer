"""CPU drawing channels for a VolMesh scene object."""

from collections.abc import Callable
from collections.abc import Iterable
from collections.abc import Sequence
from itertools import chain
from typing import TYPE_CHECKING
from typing import cast

from compas.colors import ColorDict
from compas.geometry import triangulate_polygon

if TYPE_CHECKING:
    from compas.scene import VolMeshObject

    from ._drawing import Drawing


def _selected[T](selection: bool | Sequence[T], all_keys: Callable[[], Iterable[T]]) -> Iterable[T]:
    if isinstance(selection, bool):
        return all_keys() if selection else ()
    return selection


def _volmesh_drawing(target: "VolMeshObject") -> "Drawing":
    """Draw selected components and resolve each shared face to one sheet."""
    from ._drawing import Drawing

    volmesh = target.volmesh
    vertexcolor = cast(ColorDict, target.vertexcolor)
    edgecolor = cast(ColorDict, target.edgecolor)
    facecolor = cast(ColorDict, target.facecolor)
    cellcolor = cast(ColorDict, target.cellcolor)
    vertices = list(_selected(target.show_vertices, volmesh.vertices))
    point_positions = [volmesh.vertex_coordinates(vertex) for vertex in vertices]
    point_colors = [vertexcolor[vertex] for vertex in vertices]

    line_positions = []
    line_colors = []
    segments = []
    for u, v in _selected(target.show_edges, volmesh.edges):
        start = len(line_positions)
        line_positions.extend((volmesh.vertex_coordinates(u), volmesh.vertex_coordinates(v)))
        line_colors.extend((edgecolor[u, v],) * 2)
        segments.append((start, start + 1))

    # Authored faces take precedence, then the lowest selected cell key.
    faces = ((face, facecolor[face]) for face in _selected(target.show_faces, volmesh.faces))
    cells = ((face, cellcolor[cell]) for cell in sorted(_selected(target.show_cells, volmesh.cells)) for face in volmesh.cell_faces(cell))
    face_positions = []
    face_colors = []
    triangles = []
    seen = set()
    for face, color in chain(faces, cells):
        if face in seen:
            continue
        seen.add(face)
        opposite = volmesh.halfface_opposite_halfface(face)
        if opposite is not None:
            seen.add(opposite)
        points = [volmesh.vertex_coordinates(vertex) for vertex in volmesh.halfface_vertices(face)]
        start = len(face_positions)
        triangles.extend((start + a, start + b, start + c) for a, b, c in triangulate_polygon(points))
        face_positions.extend(points)
        face_colors.extend([color] * len(points))

    return Drawing(
        _points_data=(point_positions, point_colors, range(len(point_positions))),
        _lines_data=(line_positions, line_colors, segments),
        _frontfaces_data=(face_positions, face_colors, triangles),
        _backfaces_data=(face_positions, face_colors, [(c, b, a) for a, b, c in triangles]),
        show_points=bool(point_positions),
        show_lines=bool(segments),
        show_faces=bool(triangles),
        pointsize=target.vertexsize,
        linewidth=target.edgewidth,
        opacity=target.opacity,
        transformation=target.worldtransformation,
    )
