"""Validate scene buffers without creating a Qt window or an OpenGL context."""

import pytest
from compas import geometry as g
from compas.plugins import PluginNotInstalledError
from compas.scene import Scene

from compas_viewer.scene.runtime import create_render_object


def render_object(item):
    return create_render_object(Scene(context="Viewer").add(item), None)


@pytest.mark.parametrize(
    "item",
    [
        g.Box(1),
        g.Sphere(1),
        g.Cone(1, 2),
        g.Cylinder(1, 2),
        g.Capsule(1, 2),
        g.Torus(2, 1),
        g.PlanarSurface(),
        g.SphericalSurface(1),
        g.CylindricalSurface(1),
        g.ConicalSurface(1, 2),
        g.ToroidalSurface(2, 1),
        g.PlanarRegion([[0, 0, 0], [1, 0, 0], [0, 1, 0]]),
        g.PolygonalSurface([[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 1, 2]]),
        g.LineCurve([0, 0, 0], [1, 0, 0]),
        g.Bezier([[0, 0, 0], [1, 1, 0], [2, 0, 0]]),
        g.Hyperbola(2, 1),
        g.Parabola(1),
    ],
)
def test_geometry_buffer_generation(item):
    before = item.__data__
    obj = render_object(item)
    positions, colors, lines = obj._read_lines_data()
    assert positions and colors and lines
    if hasattr(item, "to_tessellation"):
        positions, colors, faces = obj._read_frontfaces_data()
        assert len(positions) and len(colors) and len(faces)
        before_front = [list(face) for face in faces]
        obj._read_backfaces_data()
        assert [list(face) for face in obj._read_frontfaces_data()[2]] == before_front
    assert item.__data__ == before


def test_core_brep_buffers():
    try:
        item = g.Brep.from_box(g.Box(1))
    except PluginNotInstalledError:
        pytest.skip("No Brep backend is installed.")
    obj = render_object(item)
    assert len(obj._read_frontfaces_data()[2]) > 0
    assert len(obj._read_lines_data()[2]) > 0
