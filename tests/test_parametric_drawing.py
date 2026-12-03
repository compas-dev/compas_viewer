from math import nextafter

import numpy as np
import pytest

from compas.geometry import ConicalSurface
from compas.geometry import CylindricalSurface
from compas.geometry import Frame
from compas.geometry import Hyperbola
from compas.geometry import NurbsSurface
from compas.geometry import Parabola
from compas.geometry import PlanarSurface
from compas.geometry import SphericalSurface
from compas.geometry import ToroidalSurface
from compas.geometry import Torus
from compas.scene import Scene
from compas_viewer.renderer._drawing import scene_drawings


@pytest.mark.parametrize("curve", [Parabola(1), Hyperbola(2, 1)])
def test_unbounded_conics_draw_a_finite_native_span(curve):
    scene = Scene()
    entry = scene.add(curve, show_points=True)
    drawing = scene_drawings(scene)[entry.guid]
    positions, _, segments = drawing._lines_data

    assert entry.item is curve
    assert len(segments) == 128
    expected = [list(curve.point_at(parameter)) for parameter in (-1, 1)]
    assert [positions[0], positions[-1]] == expected
    assert drawing._points_data[0] == expected
    assert drawing.show_points and drawing.show_lines and not drawing.show_faces


@pytest.mark.parametrize(
    ("factory", "dimensions", "triangle_count"),
    [
        (PlanarSurface, (2, 2), 2),
        (ConicalSurface, (1, 2), 3),
        (CylindricalSurface, (1,), 6),
        (SphericalSurface, (1,), 6),
        (ToroidalSurface, (2, 0.5), 18),
    ],
)
def test_minimum_surface_resolution_still_draws(factory, dimensions, triangle_count):
    scene = Scene()
    entry = scene.add(factory(*dimensions), u=1, v=1, show_lines=True, show_points=True)
    drawing = scene_drawings(scene)[entry.guid]
    assert len(drawing._frontfaces_data[2]) == triangle_count
    assert not drawing.show_lines and drawing._lines_data is None
    assert not drawing.show_points and drawing._points_data is None
    assert (entry.u, entry.v) == (1, 1)


@pytest.mark.parametrize(("factory", "dimensions", "triangle_count"), [(ConicalSurface, (1, 2), 496), (SphericalSurface, (1,), 480)])
def test_explicit_polygonal_surface_with_a_collapsed_row_keeps_its_wireframe(factory, dimensions, triangle_count):
    surface = factory(*dimensions).to_polygonal_surface(nu=16, nv=16)
    original = surface.__data__
    scene = Scene()
    entry = scene.add(surface, show_lines=True, show_points=True)
    drawing = scene_drawings(scene)[entry.guid]
    assert len(drawing._frontfaces_data[2]) == triangle_count
    assert drawing._frontfaces_normals is None
    assert drawing.show_lines and drawing._lines_data is not None
    assert drawing.show_points and drawing._points_data is not None
    assert surface.__data__ == original


def test_occ_nurbs_surface_draws_when_the_kernel_has_no_normal_at_a_pole():
    pytest.importorskip("compas_occ")
    pytest.importorskip("OCC.Core.Geom")
    surface = NurbsSurface.from_points([[(u, u * v, u * v / 8) for v in range(3)] for u in range(3)], degree_u=2, degree_v=2)
    scene = Scene()
    entry = scene.add(surface)
    drawing = scene_drawings(scene)[entry.guid]
    assert len(drawing._frontfaces_data[2]) == 496
    normals = drawing._frontfaces_normals.reshape(17, 17, 3)
    assert np.isfinite(normals).all()
    assert np.any(np.linalg.norm(normals[0], axis=1) == 0)
    np.testing.assert_allclose(np.linalg.norm(normals[1:-1, 1:-1], axis=2), 1, atol=1e-6)


def test_translated_torus_shades_at_an_inner_ring_that_rounds_onto_its_axis():
    frame = Frame((10, 10, 10), (1, 0, 0), (0, 1, 0))
    scene = Scene()
    entry = scene.add(Torus(2, nextafter(2, 0), frame=frame))
    drawing = scene_drawings(scene)[entry.guid]
    np.testing.assert_allclose(np.linalg.norm(drawing._frontfaces_normals, axis=1), 1, atol=1e-6)
