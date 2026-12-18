"""Many copies of one shape, drawn in a single batch."""

import weakref
from typing import Any

import numpy as np
from numpy.typing import ArrayLike
from numpy.typing import NDArray

from compas.colors import Color
from compas.datastructures import Mesh
from compas.geometry import Geometry
from compas.geometry import Shape
from compas.geometry import Transformation

Rows = slice | NDArray[np.intp] | None


class Instances(Geometry):
    """Many copies of one shape, each with its own transformation, color and visibility.

    One scene object stands for all copies, so a scene of a million bricks holds one object,
    not a million. The arrays are what the viewport draws from: it does not copy them. Write
    rows, then call :meth:`update` with the rows that changed, and only those are uploaded.

    Parameters
    ----------
    shape
        The shape every instance repeats: a mesh, or anything with ``to_tessellation`` such as a
        shape or a BRep. It is drawn flat-shaded.
    transformations
        One 4x4 matrix per instance, with shape ``(N, 4, 4)``, mapping the shape into place.
    colors
        One color for all instances, or one RGB or RGBA row per instance, ``(N, 3)`` or ``(N, 4)``.
    visible
        Which instances are shown, ``(N,)``. All of them by default.

    Attributes
    ----------
    transformations
        ``float32`` array ``(N, 4, 4)``, row-major as in :class:`compas.geometry.Transformation`.
    colors
        ``float32`` array ``(N, 4)`` of display RGBA values.
    visible
        ``float32`` array ``(N,)``: 1 shows an instance, 0 hides it.

    """

    def __init__(
        self,
        shape: Shape | Mesh | Any,
        transformations: ArrayLike,
        colors: Color | ArrayLike | None = None,
        visible: ArrayLike | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.shape = shape
        self.vertices, self.normals, self.triangles = _flat_triangles(shape)
        self.transformations: NDArray[np.float32] = np.ascontiguousarray(np.asarray(transformations, dtype=np.float32).reshape(-1, 4, 4))
        count = len(self.transformations)
        self.colors: NDArray[np.float32] = _colors(colors, count)
        self.visible: NDArray[np.float32] = np.ones(count, dtype=np.float32) if visible is None else np.ascontiguousarray(np.asarray(visible, dtype=np.float32).reshape(count))
        self._listeners: weakref.WeakSet[Any] = weakref.WeakSet()

    def __len__(self) -> int:
        return len(self.transformations)

    @property
    def __data__(self) -> dict[str, Any]:
        return {
            "shape": self.shape,
            "transformations": self.transformations.tolist(),
            "colors": self.colors.tolist(),
            "visible": self.visible.tolist(),
        }

    @classmethod
    def __from_data__(cls, data: dict[str, Any]) -> "Instances":
        return cls(data["shape"], data["transformations"], data["colors"], data["visible"])

    def copy(self, cls: type | None = None, copy_guid: bool = False) -> "Instances":
        """Copy the arrays as arrays: going through ``__data__`` would make nested lists of every row."""
        obj = (cls or type(self))(self.shape.copy(), self.transformations.copy(), self.colors.copy(), self.visible.copy())
        if self._name is not None:
            obj._name = self.name
        if copy_guid:
            obj._guid = self.guid
        return obj

    def update(self, rows: Rows = None) -> None:
        """Tell the viewport which instances changed: a slice, an index array, or None for all."""
        for listener in tuple(self._listeners):
            listener._instances_changed(self, rows)

    def transform(self, transformation: Transformation) -> None:
        """Move all instances by one transformation."""
        matrix = np.asarray(transformation.matrix, dtype=np.float32)
        self.transformations[:] = matrix @ self.transformations
        self.update()

    def _listen(self, listener: Any) -> None:
        self._listeners.add(listener)


def _flat_triangles(shape: Any) -> tuple[NDArray[np.float32], NDArray[np.float32], NDArray[np.uint32]]:
    """Triangles with their own corners and face normals, so they shade flat."""
    if isinstance(shape, Mesh):
        vertices, faces = shape.to_vertices_and_faces()
        triangles = np.array([(face[0], face[i], face[i + 1]) for face in faces for i in range(1, len(face) - 1)], dtype=np.intp)
    else:
        # Shapes, BReps and surfaces tessellate themselves.
        vertices, triangles = shape.to_tessellation().to_vertices_and_triangles()
        triangles = np.asarray(triangles, dtype=np.intp).reshape(-1, 3)
    points = np.asarray(vertices, dtype=np.float64)
    corners = points[triangles]
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
    positions = corners.reshape(-1, 3).astype(np.float32)
    return positions, np.repeat(normals, 3, axis=0).astype(np.float32), np.arange(len(positions), dtype=np.uint32)


def _colors(colors: Color | ArrayLike | None, count: int) -> NDArray[np.float32]:
    if colors is None:
        colors = Color.grey()
    if isinstance(colors, Color):
        return np.tile(np.asarray(colors.rgba, dtype=np.float32), (count, 1))
    values = np.asarray(colors, dtype=np.float32).reshape(count, -1)
    if values.shape[1] == 3:
        values = np.column_stack((values, np.ones(count, dtype=np.float32)))
    if values.shape[1] != 4:
        raise ValueError("Instance colors should be RGB or RGBA rows.")
    return np.ascontiguousarray(values)
