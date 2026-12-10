from typing import cast

from compas.geometry import PlanarRegion
from compas.geometry import Tessellation

from .sceneobject import ShaderDataType
from .tessellationobject import TessellationObject


class PlanarRegionObject(TessellationObject):
    """Viewer scene object for displaying a planar region with holes."""

    @property
    def tessellation(self) -> Tessellation:
        """A fresh non-mutating triangulation of the planar region."""
        return cast(PlanarRegion, self.geometry).triangulated()

    def _read_points_data(self) -> ShaderDataType:
        positions = [point for boundary in cast(PlanarRegion, self.geometry).boundaries for point in boundary.points]
        colors = [self.pointcolor] * len(positions)
        elements = [[index] for index in range(len(positions))]
        return positions, colors, elements

    def _read_lines_data(self) -> ShaderDataType:
        positions = []
        elements = []
        for boundary in cast(PlanarRegion, self.geometry).boundaries:
            start = len(positions)
            count = len(boundary.points)
            positions += boundary.points
            elements += [[start + index, start + (index + 1) % count] for index in range(count)]
        colors = [self.linecolor] * len(positions)
        return positions, colors, elements
