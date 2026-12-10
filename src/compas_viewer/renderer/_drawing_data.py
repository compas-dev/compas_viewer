"""CPU geometry channels shared by opt-in viewport renderers."""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field
from itertools import product
from math import hypot
from typing import TYPE_CHECKING

import numpy as np

from compas.colors import Color
from compas.geometry import transform_points_numpy

if TYPE_CHECKING:
    from collections.abc import Iterator
    from collections.abc import Sequence

    from numpy.typing import NDArray

    from compas.geometry import Point
    from compas.geometry import Transformation
    from compas.scene import GeometryObject
    from compas_viewer.scene.sceneobject import ShaderDataType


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


def _point_drawing(target: GeometryObject, points: Sequence[Point]) -> Drawing:
    return Drawing(
        _points_data=([list(point) for point in points], [target.pointcolor or target.color] * len(points), range(len(points))),
        transformation=target.worldtransformation,
    )


def _set_smooth_faces(target: GeometryObject, drawing: Drawing, positions: NDArray[np.float64], triangles: NDArray[np.intp], normals: NDArray[np.float64]) -> None:
    colors = [target.surfacecolor or target.color] * len(positions)
    drawing._frontfaces_data = (positions, colors, triangles)
    drawing._backfaces_data = (positions, colors, triangles[:, ::-1])
    drawing._frontfaces_normals = normals.astype(np.float32)
    drawing._backfaces_normals = -drawing._frontfaces_normals
