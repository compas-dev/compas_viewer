from math import isfinite
from typing import cast

from compas.geometry import Curve
from compas.geometry import Line
from compas.geometry import Point
from compas.geometry import Polyline

from .geometryobject import GeometryObject


class CurveObject(GeometryObject):
    """Viewer scene object for displaying parametric COMPAS curves.

    The curve is sampled over its domain. Unbounded curves, such as parabolas and
    hyperbolas, are sampled over `(-1.0, 1.0)`.

    """

    @property
    def polyline(self) -> Polyline:
        """The polyline sampling the displayed interval of the curve."""
        curve = cast(Curve, self.geometry)
        domain = curve.domain if all(isfinite(t) for t in curve.domain) else (-1.0, 1.0)
        return curve.to_polyline(domain=domain)

    @property
    def points(self) -> list[Point] | None:
        return self.polyline.points

    @property
    def lines(self) -> list[Line] | None:
        return self.polyline.lines
