"""Private reversible Viewer edit records."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from compas.geometry import Transformation
from compas.scene import SceneObject

if TYPE_CHECKING:
    from compas.datastructures import Mesh

type TransformState = tuple[SceneObject, Transformation | None]
type MeshVertexState = tuple[float | None, float | None, float | None]


def copy_transformation(transformation: Transformation | None) -> Transformation | None:
    """Return an independent transformation while preserving `None`."""
    return transformation.copy() if transformation is not None else None


@dataclass(frozen=True, slots=True)
class TransformTransaction:
    """Before and after local transformations for one Viewer operation."""

    before: tuple[TransformState, ...]
    after: tuple[TransformState, ...]


@dataclass(frozen=True, slots=True)
class MeshVertexTransaction:
    """Before and after coordinate attributes for one bound mesh vertex."""

    sceneobject: SceneObject
    mesh: "Mesh"
    vertex: int
    before: MeshVertexState
    after: MeshVertexState


type EditTransaction = TransformTransaction | MeshVertexTransaction


def mesh_vertex_state(mesh: "Mesh", vertex: int) -> MeshVertexState:
    """Capture authored coordinates, using ``None`` for inherited defaults."""
    attributes = mesh.vertex[vertex]
    return attributes.get("x"), attributes.get("y"), attributes.get("z")


def apply_mesh_vertex_state(mesh: "Mesh", vertex: int, state: MeshVertexState) -> None:
    """Apply a coordinate snapshot without materializing inherited defaults."""
    for axis, value in zip("xyz", state, strict=True):
        if value is None:
            mesh.unset_vertex_attribute(vertex, axis)
        else:
            mesh.vertex_attribute(vertex, axis, value)
