"""CPU geometry for reference glyphs in the opt-in viewport."""

from typing import TYPE_CHECKING
from typing import cast

from compas.geometry import Frame
from compas.scene import FrameObject
from compas.scene import PlaneObject
from compas.scene import VectorObject
from compas_viewer.scene.frameobject import FrameObject as ViewerFrameObject
from compas_viewer.scene.planeobject import PlaneObject as ViewerPlaneObject

if TYPE_CHECKING:
    from ._drawing import Drawing


def _glyph_drawing(target: FrameObject | PlaneObject | VectorObject, *, vectorsize: float) -> "Drawing":
    """Prepare the geometry channels of a Frame, Plane, or Vector."""
    from ._drawing import Drawing
    from ._drawing import _point_drawing

    if isinstance(target, FrameObject):
        source = ViewerFrameObject(sceneobject=target, runtime=target.scene)
        drawing = _point_drawing(target, (cast(Frame, target.item).point,))
        drawing._lines_data = source._read_lines_data()
        return drawing
    if isinstance(target, PlaneObject):
        source = ViewerPlaneObject(sceneobject=target, runtime=target.scene)
        return Drawing(
            _points_data=source._read_points_data(),
            _lines_data=source._read_lines_data(),
            _frontfaces_data=source._read_frontfaces_data(),
            _backfaces_data=source._read_backfaces_data(),
            transformation=target.worldtransformation,
        )

    vector = target.vector
    if vector.length == 0.0:
        empty = ([], [], [])
        return Drawing(_lines_data=empty, _frontfaces_data=empty, transformation=target.worldtransformation)

    anchor = target.anchor
    base = anchor + vector * (1 - vectorsize)
    tip = anchor + vector
    delta = vector * vectorsize
    half_width_ratio = 0.225
    color = target.linecolor or target.color
    # The vertex shader expands the two base vertices in the camera plane.
    return Drawing(
        _lines_data=([anchor, base], [color] * 2, [(0, 1)]),
        _frontfaces_data=([tip, base, base], [color] * 3, [(0, 1, 2)]),
        _arrowhead_data=((0.0, 0.0, 0.0, 1.0), (delta.x, delta.y, delta.z, half_width_ratio), (delta.x, delta.y, delta.z, -half_width_ratio)),
        transformation=target.worldtransformation,
    )
