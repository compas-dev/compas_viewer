from collections import Counter
from collections import defaultdict
from copy import deepcopy
from itertools import combinations

import pytest

from compas.colors import Color
from compas.data import json_dumps
from compas.data import json_loads
from compas.datastructures import VolMesh
from compas.geometry import Translation
from compas.scene import Scene
from compas.scene import VolMeshObject
from compas_viewer.renderer._drawing import scene_drawings
from compas_viewer.renderer._volmesh import _volmesh_drawing


@pytest.fixture
def adjoining_cells():
    volmesh = VolMesh.from_meshgrid(2, 1, 1, 2, 1, 1)
    first, second = volmesh.cells()
    shared = next(face for face in volmesh.cell_faces(first) if volmesh.halfface_opposite_halfface(face) is not None)
    opposite = volmesh.halfface_opposite_halfface(shared)
    assert opposite in volmesh.cell_faces(second)
    return volmesh, first, second, shared, opposite


@pytest.mark.parametrize(
    ("cells", "faces", "triangle_count", "shared_color"),
    [
        ("both", False, 22, Color.red()),
        ("second", False, 12, Color.blue()),
        ("both", "opposite", 22, Color.green()),
        (False, True, 22, Color.yellow()),
    ],
)
def test_shared_volmesh_face_is_drawn_once_with_stable_appearance(adjoining_cells, cells, faces, triangle_count, shared_color):
    volmesh, first, second, shared, opposite = adjoining_cells
    original = deepcopy(volmesh.__data__)
    scene = Scene()
    target = scene.add(
        volmesh,
        show_vertices=False,
        show_edges=False,
        show_faces=[opposite] if faces == "opposite" else faces,
        show_cells=[second, first] if cells == "both" else [second] if cells == "second" else cells,
        cellcolor={first: Color.red(), second: Color.blue()},
        facecolor=Color.yellow(),
    )
    assert isinstance(target, VolMeshObject)
    if faces == "opposite":
        target.facecolor[opposite] = Color.green()
    drawing = _volmesh_drawing(target)

    positions, colors, triangles = drawing._frontfaces_data
    assert len(triangles) == triangle_count
    assert drawing._backfaces_data == (positions, colors, [triangle[::-1] for triangle in triangles])
    interface = {tuple(volmesh.vertex_coordinates(vertex)) for vertex in volmesh.halfface_vertices(shared)}
    interface_triangles = [triangle for triangle in triangles if all(tuple(positions[index]) in interface for index in triangle)]
    assert len(interface_triangles) == 2
    assert all(colors[index] == shared_color for triangle in interface_triangles for index in triangle)
    assert volmesh.__data__ == original


@pytest.mark.parametrize(("middle_layer", "cell_count", "exterior_count", "interface_count"), [(False, 12, 32, 20), (True, 4, 8, 12)])
def test_volmesh_grid_draws_each_selected_cell_face_once(middle_layer, cell_count, exterior_count, interface_count):
    volmesh = VolMesh.from_meshgrid(3, 2, 2, 3, 2, 2)
    cells = list(volmesh.cells())
    selected = {cell for cell in cells if not middle_layer or 1 < volmesh.cell_centroid(cell).x < 2}
    assert len(selected) == cell_count

    owners_by_face = defaultdict(list)
    for cell in cells:
        for halfface in volmesh.cell_faces(cell):
            face = frozenset(tuple(volmesh.vertex_coordinates(vertex)) for vertex in volmesh.halfface_vertices(halfface))
            assert len(face) == 4
            owners_by_face[face].append((cell, halfface))

    expected = {face for face, owners in owners_by_face.items() if any(cell in selected for cell, _ in owners)}
    exterior = {face for face in expected if len(owners_by_face[face]) == 1}
    interfaces = expected - exterior
    assert len(exterior) == exterior_count
    assert len(interfaces) == interface_count
    if middle_layer:
        assert sum(sum(cell in selected for cell, _ in owners_by_face[face]) == 1 for face in interfaces) == 8

    # Explicitly style one shared half-face. In the slice case, choose its omitted neighbor.
    styled_face, styled_halfface = next((face, halfface) for face in interfaces for cell, halfface in owners_by_face[face] if not middle_layer or cell not in selected)
    scene = Scene()
    target = scene.add(
        volmesh,
        show_edges=False,
        show_faces=[styled_halfface],
        show_cells=sorted(selected, reverse=True) if middle_layer else True,
        facecolor={styled_halfface: Color.green()},
        cellcolor=Color.red(),
    )
    drawing = scene_drawings(scene)[target.guid]
    positions, colors, triangles = drawing._frontfaces_data
    triangle_faces = {frozenset(triangle): face for face in expected for triangle in combinations(face, 3)}
    actual = Counter()
    seen = set()
    for triangle in triangles:
        corners = frozenset(tuple(positions[index]) for index in triangle)
        assert corners not in seen
        seen.add(corners)
        face = triangle_faces[corners]
        actual[face] += 1
        assert all(colors[index] == (Color.green() if face == styled_face else Color.red()) for index in triangle)
    assert actual == {face: 2 for face in expected}


def test_volmesh_preserves_selected_vertices_edges_and_placement_after_reopening(adjoining_cells):
    volmesh, _, _, _, _ = adjoining_cells
    u, v = next(volmesh.edges())
    scene = Scene()
    parent = scene.add_group("Assembly", transformation=Translation.from_vector((0, 3, 0)))
    target = scene.add(
        volmesh,
        parent=parent,
        transformation=Translation.from_vector((2, 0, 0)),
        show_vertices=[u],
        show_edges=[(v, u)],
        show_cells=False,
        vertexcolor={u: Color.magenta()},
        edgecolor={(v, u): Color.cyan()},
        vertexsize=5,
        edgewidth=2,
        opacity=0.5,
    )
    reopened = json_loads(json_dumps(scene))
    reopened.bind(volmesh)
    restored = reopened.object(target.guid)
    assert isinstance(restored, VolMeshObject)
    drawing = _volmesh_drawing(restored)
    assert drawing.show_points and drawing.show_lines and not drawing.show_faces
    assert drawing._points_data == ([volmesh.vertex_coordinates(u)], [Color.magenta()], range(1))
    assert drawing._lines_data == ([volmesh.vertex_coordinates(v), volmesh.vertex_coordinates(u)], [Color.cyan()] * 2, [(0, 1)])
    assert (drawing.pointsize, drawing.linewidth, drawing.opacity) == (5, 2, 0.5)
    assert drawing.transformation == Translation.from_vector((2, 3, 0))
    assert restored.item is volmesh
