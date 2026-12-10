"""Batched screen-space mesh projections for the replacement viewport."""

from __future__ import annotations

from functools import cached_property
from math import floor
from typing import TYPE_CHECKING

import numpy as np
from PySide6.QtCore import QPointF

from compas.geometry import Point
from compas.geometry import transform_points_numpy
from compas_viewer.snapping import _SNAP_DEPTH_EPSILON
from compas_viewer.snapping import _SNAP_POINT_FOOTPRINT_RADIUS
from compas_viewer.snapping import SnapKind
from compas_viewer.snapping import SnapResult

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from compas.geometry import Transformation
    from compas.scene import MeshObject


class MeshSnapProjection:
    """Project world-space mesh vertices once for a view and mesh snapshot."""

    _CELL_SIZE = 32  # Logical viewport pixels.

    def __init__(self, target: MeshObject, matrix: NDArray[np.float64], size: tuple[int, int]) -> None:
        self.guid = target.guid
        self.matrix = matrix
        self.size = size
        mesh = target.mesh
        self.keys = tuple(mesh.vertices())
        self._rows = {key: index for index, key in enumerate(self.keys)}
        local = np.asarray([mesh.vertex_coordinates(key) for key in self.keys], dtype=np.float64).reshape(-1, 3)
        world = transform_points_numpy(local, target.worldtransformation.matrix)
        self._world = np.column_stack((world, np.ones(len(world))))
        self.points = [Point(*coords) for coords in world]
        self.screen = self._project(self._world)
        self._cells: dict[tuple[int, int], set[int]] = {}
        self._index_screen()

    def _cell_at(self, x: float, y: float) -> tuple[int, int]:
        return floor(x / self._CELL_SIZE), floor(y / self._CELL_SIZE)

    def _index_screen(self) -> None:
        self._visible = np.flatnonzero(np.isfinite(self.screen).all(axis=1))
        self._cells.clear()
        for row, (x, y, _) in zip(self._visible.tolist(), self.screen[self._visible].tolist(), strict=True):
            self._cells.setdefault(self._cell_at(x, y), set()).add(row)

    def _project(self, world: NDArray[np.float64]) -> NDArray[np.float64]:
        clip = world @ self.matrix.T
        w = clip[:, 3]
        indices = np.flatnonzero((w > 0.0) & (np.abs(clip[:, 2]) <= w))
        projected = clip[indices, :3] / w[indices, None]
        width, height = self.size
        projected[:, 0] = (projected[:, 0] + 1.0) * (0.5 * width)
        projected[:, 1] = (1.0 - projected[:, 1]) * (0.5 * height)
        projected[:, 2] = (projected[:, 2] + 1.0) * 0.5
        screen = np.full((len(world), 3), np.nan, dtype=np.float64)
        screen[indices] = projected
        return screen

    def set_view(self, matrix: NDArray[np.float64], size: tuple[int, int]) -> None:
        if self.size == size and np.array_equal(self.matrix, matrix):
            return
        self.matrix, self.size = matrix, size
        self.screen = self._project(self._world)
        self._index_screen()
        self.__dict__.pop("guides", None)

    def move_vertex(self, vertex: int, position: tuple[float, float, float], transform: Transformation) -> None:
        row = self._rows[vertex]
        (world,) = transform_points_numpy([position], transform.matrix)
        self._world[row, :3] = world
        self.points[row] = Point(*world)
        (screen,) = self._project(self._world[row : row + 1])
        previous = self.screen[row].copy()
        self.screen[row] = screen
        old_cell = self._cell_at(previous[0], previous[1]) if np.isfinite(previous).all() else None
        new_cell = self._cell_at(screen[0], screen[1]) if np.isfinite(screen).all() else None
        if old_cell != new_cell:
            if old_cell is not None:
                bucket = self._cells[old_cell]
                bucket.remove(row)
                if not bucket:
                    del self._cells[old_cell]
            if new_cell is not None:
                self._cells.setdefault(new_cell, set()).add(row)
            if old_cell is None or new_cell is None:
                self._visible = np.flatnonzero(np.isfinite(self.screen).all(axis=1))
        if not np.array_equal(previous[:2], screen[:2], equal_nan=True):
            self.__dict__.pop("guides", None)

    @cached_property
    def guides(self) -> tuple[QPointF, ...]:
        return tuple(QPointF(x - 6, y - 6) for x, y, _ in self.screen[self._visible].tolist())

    def nearest(
        self,
        cursor: tuple[float, float],
        radius: float,
        origin: tuple[int, int],
        depths: NDArray[np.float32],
        object_pixels: NDArray[np.bool_],
    ) -> SnapResult | None:
        x, y = cursor
        left, top = self._cell_at(x - radius, y - radius)
        right, bottom = self._cell_at(x + radius, y + radius)
        candidates = np.fromiter(
            (row for i in range(left, right + 1) for j in range(top, bottom + 1) for row in self._cells.get((i, j), ())),
            dtype=np.intp,
        )
        distances = np.hypot(self.screen[candidates, 0] - x, self.screen[candidates, 1] - y)
        inside = distances <= radius
        rows = candidates[inside]
        distances = distances[inside]
        # Break equal-distance ties in mesh order, independently of the cell.
        for index in np.lexsort((rows, distances)):
            row = int(rows[index])
            if self._is_visible(row, origin, depths, object_pixels):
                return SnapResult(self.points[row], self.guid, SnapKind.VERTEX, float(distances[index]), component=self.keys[row])
        return None

    def _is_visible(self, index: int, origin: tuple[int, int], depths: NDArray[np.float32], object_pixels: NDArray[np.bool_]) -> bool:
        x, y, depth = self.screen[index]
        return _is_point_visible(x, y, depth, origin, depths, object_pixels)


def _is_point_visible(
    x: float,
    y: float,
    depth: float,
    origin: tuple[int, int],
    depths: NDArray[np.float32],
    object_pixels: NDArray[np.bool_],
) -> bool:
    """Check the same-object depth footprint in logical viewport pixels."""
    column, row = floor(x) - origin[0], floor(y) - origin[1]
    height, width = depths.shape
    if not (0 <= column < width and 0 <= row < height):
        return False
    footprint = _SNAP_POINT_FOOTPRINT_RADIUS
    rows = slice(max(0, row - footprint), row + footprint + 1)
    columns = slice(max(0, column - footprint), column + footprint + 1)
    samples = depths[rows, columns][object_pixels[rows, columns]]
    return bool(np.any(np.abs(samples - depth) <= _SNAP_DEPTH_EPSILON))
