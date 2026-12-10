from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from compas.colors import Color
from compas.data import json_dumps
from compas.data import json_loads
from compas.datastructures import Graph
from compas.datastructures import Mesh
from compas.datastructures import VolMesh
from compas.geometry import Box
from compas.geometry import Capsule
from compas.geometry import Circle
from compas.geometry import Cone
from compas.geometry import Cylinder
from compas.geometry import Ellipse
from compas.geometry import Frame
from compas.geometry import Line
from compas.geometry import Plane
from compas.geometry import Point
from compas.geometry import Polygon
from compas.geometry import PolygonalSurface
from compas.geometry import Polyline
from compas.geometry import Sphere
from compas.geometry import Torus
from compas.geometry import Vector
from compas.scene import Scene
from compas_viewer._scene_document import SceneDocument
from compas_viewer.commands import add_geometry
from compas_viewer.commands import create_geometry
from compas_viewer.scene._viewport_scene import _ViewportScene
from compas_viewer.uidefinitions import default_menu_items


@pytest.mark.parametrize(
    ("kind", "geometry_type"),
    [
        ("point", Point),
        ("line", Line),
        ("frame", Frame),
        ("plane", Plane),
        ("polyline", Polyline),
        ("polygon", Polygon),
        ("circle", Circle),
        ("ellipse", Ellipse),
        ("quad_surface", PolygonalSurface),
        ("saddle_surface", PolygonalSurface),
        ("box", Box),
        ("sphere", Sphere),
        ("cylinder", Cylinder),
        ("cone", Cone),
        ("capsule", Capsule),
        ("torus", Torus),
    ],
)
def test_create_geometry_presets(kind, geometry_type):
    assert isinstance(create_geometry(kind), geometry_type)


def test_create_geometry_rejects_unknown_preset():
    with pytest.raises(ValueError, match="Unknown geometry preset"):
        create_geometry("teapot")


def test_add_geometry_selects_only_the_new_object():
    existing = object()
    created = object()

    class Scene:
        objects = [existing]

        def add(self, geometry, **kwargs):
            self.geometry = geometry
            self.kwargs = kwargs
            return created

    scene = Scene()
    selection = Mock()
    viewer = SimpleNamespace(scene=scene, state=SimpleNamespace(selection=selection), running=False)

    result = add_geometry(viewer, "sphere")

    assert result is created
    selection.replace.assert_called_once_with((created,))
    assert scene.kwargs == {"name": "Sphere"}


@pytest.mark.parametrize("kind", ["point", "line", "polyline", "circle", "frame", "plane", "box"])
def test_opt_in_add_geometry_authors_appearance_on_the_core_scene(kind):
    scene = Scene()
    point_color = Color.from_hex("#111827")
    stroke_color = Color.from_hex("#4B5563")
    surface_color = Color.from_hex("#D8DEE4")
    viewer = SimpleNamespace(
        scene=scene,
        _scene_display=object(),
        _content_color={"point": point_color, "line": stroke_color, "surface": surface_color}.__getitem__,
        refresh_hierarchy=Mock(),
        state=SimpleNamespace(selection=Mock()),
        running=False,
    )

    obj = add_geometry(viewer, kind)

    assert scene.object(obj.guid) is obj
    assert obj.show and obj.show_points is (kind == "point")
    assert obj.pointsize == obj.linewidth == 1.0
    assert obj.pointcolor == point_color
    if kind in {"line", "polyline", "circle", "plane", "box"}:
        assert obj.show_lines and obj.linecolor == stroke_color
    if kind in {"plane", "box"}:
        assert obj.show_surfaces and obj.surfacecolor == surface_color
    if kind == "frame":
        assert obj.show_lines and obj.size == 1.0
    viewer.refresh_hierarchy.assert_called_once_with()


def test_opt_in_working_scene_uses_current_palette_and_serializes_as_core():
    colors = {"point": Color.from_hex("#111827"), "line": Color.from_hex("#4B5563"), "surface": Color.from_hex("#D8DEE4")}
    scene = _ViewportScene(content_color=colors.__getitem__)
    light = scene.add(Box(1.0))
    explicit = scene.add(Box(1.0), surfacecolor=Color.white())
    base = scene.add(Box(1.0), color=Color.blue(), linecolor=Color.red())

    colors.update(point=Color.from_hex("#F2F6F8"), line=Color.from_hex("#B8C2CC"), surface=Color.from_hex("#3A4650"))
    dark = scene.add(Box(1.0))
    assert (dark.pointcolor, dark.linecolor, dark.surfacecolor) == (colors["point"], colors["line"], colors["surface"])
    assert (light.pointcolor, light.linecolor, light.surfacecolor) == tuple(map(Color.from_hex, ("#111827", "#4B5563", "#D8DEE4")))
    assert explicit.surfacecolor == Color.white()
    assert (base.pointcolor, base.linecolor, base.surfacecolor) == (Color.blue(), Color.red(), Color.blue())

    reopened = json_loads(json_dumps(scene))
    assert type(reopened) is Scene and reopened.guid == scene.guid
    assert reopened.object(light.guid).surfacecolor == light.surfacecolor
    assert reopened.object(explicit.guid).surfacecolor == Color.white()
    assert reopened.add(Box(1.0)).surfacecolor == Scene().add(Box(1.0)).surfacecolor


def test_opt_in_vector_anchor_can_be_captured_in_a_scene_revision():
    scene = _ViewportScene()
    anchor = Vector(1, 2, 3)
    entry = scene.add(Vector(0, 0, 1), anchor=anchor)

    document = SceneDocument(scene)
    baseline, _ = document.open_revision(document.revisions[0])

    assert isinstance(entry.anchor, Point)
    assert baseline.object(entry.guid).anchor == entry.anchor == Point(1, 2, 3)
    assert isinstance(anchor, Vector)


def test_opt_in_sphere_keeps_analytic_data_and_defaults_to_faces_only():
    scene = _ViewportScene()
    sphere = Sphere(1.5)
    smooth = scene.add(sphere)
    wireframe = scene.add(sphere, show_lines=True)

    assert smooth.item is wireframe.item is sphere
    assert smooth.show_surfaces and not smooth.show_lines
    assert wireframe.show_lines
    assert (smooth.u, smooth.v) == (wireframe.u, wireframe.v)


def test_opt_in_datastructure_colors_use_uniform_roles_and_keep_explicit_mappings():
    colors = {"point": Color.from_hex("#111827"), "line": Color.from_hex("#4B5563"), "surface": Color.from_hex("#D8DEE4")}
    scene = _ViewportScene(content_color=colors.__getitem__)
    mesh = scene.add(Mesh.from_vertices_and_faces([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)]), vertexcolor={0: Color.red()})
    graph = scene.add(Graph())
    volmesh = scene.add(VolMesh())

    assert mesh.vertexcolor[0] == Color.red()
    assert mesh.edgecolor.default == colors["line"]
    assert mesh.facecolor.default == colors["surface"]
    assert graph.nodecolor.default == colors["point"]
    assert graph.edgecolor.default == colors["line"]
    assert volmesh.vertexcolor.default == colors["point"]
    assert volmesh.edgecolor.default == colors["line"]
    assert volmesh.facecolor.default == volmesh.cellcolor.default == colors["surface"]


@pytest.mark.parametrize(
    ("item", "point_channel", "line_channel"),
    [
        (Mesh(), ("show_vertices", "vertexsize", "vertexcolor"), ("show_edges", "edgewidth", "edgecolor")),
        (Graph(), ("show_nodes", "nodesize", "nodecolor"), ("show_edges", "edgewidth", "edgecolor")),
        (VolMesh(), ("show_vertices", "vertexsize", "vertexcolor"), ("show_edges", "edgewidth", "edgecolor")),
    ],
)
def test_opt_in_scene_accepts_legacy_datastructure_options(item, point_channel, line_channel):
    scene = _ViewportScene(content_color={"point": Color.grey(), "line": Color.grey(), "surface": Color.white()}.__getitem__)
    entry = scene.add(item, show_points=True, show_lines=False, pointsize=7, linewidth=4, pointcolor=Color.red(), linecolor=Color.green())

    show_points, point_size, point_color = point_channel
    show_lines, line_width, line_color = line_channel
    assert getattr(entry, show_points) is True and getattr(entry, point_size) == 7
    assert getattr(entry, point_color).default == Color.red()
    assert getattr(entry, show_lines) is False and getattr(entry, line_width) == 4
    assert getattr(entry, line_color).default == Color.green()


def test_opt_in_core_options_take_precedence_over_legacy_aliases():
    scene = _ViewportScene(content_color={"point": Color.grey(), "line": Color.grey(), "surface": Color.white()}.__getitem__)
    box = scene.add(Box(1), show_faces=False, facecolor=Color.red())
    sphere = scene.add(Sphere(1), show_surfaces=False, show_faces=True, surfacecolor=Color.green(), facecolor=Color.red())
    mesh = scene.add(
        Mesh(),
        show_vertices=[0],
        show_points=False,
        show_edges=False,
        show_lines=True,
        edgewidth=2,
        linewidth=4,
        edgecolor=Color.green(),
        linecolor=Color.red(),
    )
    graph = scene.add(Graph(), show_nodes=False, show_points=True, edgecolor={(0, 1): Color.blue()}, linecolor=Color.green())

    assert not box.show_surfaces and box.surfacecolor == Color.red()
    assert not sphere.show_surfaces and sphere.surfacecolor == Color.green()
    assert mesh.show_vertices == [0] and not mesh.show_edges
    assert mesh.edgewidth == 2 and mesh.edgecolor.default == Color.green()
    assert not graph.show_nodes and graph.edgecolor[(0, 1)] == Color.blue()


def test_opt_in_scene_accepts_none_for_optional_legacy_options():
    scene = _ViewportScene()
    mesh = scene.add(Mesh(), show_faces=None, use_vertexcolors=None)
    sphere = scene.add(Sphere(1), show_lines=None, u=None)

    assert mesh.show_faces and not mesh.use_vertexcolors
    assert not sphere.show_lines and sphere.u == scene.add(Sphere(1)).u
    json_dumps(scene)


def test_scene_menu_owns_the_existing_geometry_categories():
    menus = default_menu_items()
    scene_menu = next(item for item in menus if item["title"] == "Scene")
    add_menu = next(item for item in scene_menu["items"] if item.get("title") == "Add")

    assert all(item["title"] != "Add" for item in menus)
    assert [item["title"] for item in add_menu["items"]] == ["Primitives", "Curves", "Surfaces", "Shapes"]
    commands = [entry for category in add_menu["items"] for entry in category["items"]]
    assert all(entry["command"] == "viewer.add_geometry" for entry in commands)
    assert [entry["kwargs"]["kind"] for entry in commands] == [
        "point",
        "line",
        "frame",
        "plane",
        "polyline",
        "polygon",
        "circle",
        "ellipse",
        "quad_surface",
        "saddle_surface",
        "box",
        "sphere",
        "cylinder",
        "cone",
        "capsule",
        "torus",
    ]
