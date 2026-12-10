"""Prepare BRep geometry for the opt-in Viewer viewport."""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from ._drawing_data import _point_drawing
from ._drawing_data import _set_smooth_faces

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from compas.geometry import Brep
    from compas.scene import GeometryObject
    from compas.typing import RealInput

    from ._drawing_data import Drawing


class BrepRenderer:
    """Convert a BRep occurrence to the viewport's CPU geometry channels."""

    @staticmethod
    def draw(target: GeometryObject, brep: Brep) -> Drawing:
        """Prepare face, edge, and vertex channels using the Scene occurrence.

        Parameters
        ----------
        target
            Owning Scene object supplying colors and the world transformation.
        brep
            The BRep represented by the Scene object.

        Returns
        -------
        Drawing
            Geometry channels for the viewport to draw and pick.

        """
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
