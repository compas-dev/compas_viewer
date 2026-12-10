"""Author Viewer palette defaults on Core Scene objects."""

from typing import TYPE_CHECKING
from typing import Any
from typing import Literal
from uuid import UUID

from compas.data import DataDecoder
from compas.datastructures import Graph
from compas.datastructures import Mesh
from compas.datastructures import VolMesh
from compas.geometry import Curve
from compas.geometry import Frame
from compas.geometry import Geometry
from compas.geometry import Line
from compas.geometry import Point
from compas.geometry import Pointcloud
from compas.geometry import Polyline
from compas.geometry import Sphere
from compas.geometry import Surface
from compas.geometry import Vector
from compas.scene import GeometryObject
from compas.scene import GraphObject
from compas.scene import MeshObject
from compas.scene import Scene
from compas.scene import VolMeshObject
from compas.scene import get_sceneobject_cls

from .bufferobject import BufferGeometry
from .collectionobject import Collection
from .collectionobject import _add_collection
from .scene import _legacy_add_options

if TYPE_CHECKING:
    from collections.abc import Callable

    from compas.colors import Color
    from compas.data import Data
    from compas.scene import SceneAnnotation
    from compas.scene import SceneNode
    from compas.scene import SceneObject

type _ContentRole = Literal["point", "line", "surface"]
type _ContentColor = Callable[[_ContentRole], Color]


def _apply_viewport_defaults(item: "Data", content_color: "_ContentColor | None", options: dict[str, object]) -> None:
    """Fill omitted presentation options for Viewer-authored items."""
    if isinstance(item, BufferGeometry):
        options.setdefault("show_points", item.points is not None)
        options.setdefault("show_lines", item.edges is not None)
        options.setdefault("show_surfaces", item.triangles is not None)
        return
    if isinstance(item, (Point, Pointcloud)):
        options.setdefault("show_points", True)
    if isinstance(item, Sphere):
        options.setdefault("show_lines", False)
    if isinstance(item, Vector) and isinstance(anchor := options.get("anchor"), Vector):
        options["anchor"] = Point(anchor.x, anchor.y, anchor.z)
    if content_color is None or not isinstance(item, (Geometry, Graph, Mesh, VolMesh)) or options.get("color") is not None:
        return

    sceneobject_type = get_sceneobject_cls(item)
    channels: tuple[tuple[str, _ContentRole], ...]
    if issubclass(sceneobject_type, MeshObject):
        channels = (("vertexcolor", "point"), ("edgecolor", "line"), ("facecolor", "surface"))
    elif issubclass(sceneobject_type, GraphObject):
        channels = (("nodecolor", "point"), ("edgecolor", "line"))
    elif issubclass(sceneobject_type, VolMeshObject):
        channels = (("vertexcolor", "point"), ("edgecolor", "line"), ("facecolor", "surface"), ("cellcolor", "surface"))
    elif issubclass(sceneobject_type, GeometryObject):
        if isinstance(item, (Point, Pointcloud, Frame)):
            channels = (("pointcolor", "point"),)
        elif isinstance(item, (Curve, Line, Polyline)):
            channels = (("pointcolor", "point"), ("linecolor", "line"))
        elif isinstance(item, Vector):
            channels = (("linecolor", "line"),)
        elif isinstance(item, Surface):
            channels = (("surfacecolor", "surface"),)
        else:
            channels = (("pointcolor", "point"), ("linecolor", "line"), ("surfacecolor", "surface"))
    else:
        return

    for field, role in channels:
        if options.get(field) is None:
            options[field] = content_color(role)


class _ViewportScene(Scene):
    """The app's working Core Scene with Viewer-specific authoring defaults."""

    @property
    def __dtype__(self) -> str:
        """Write the normal Core Scene type so the document opens independently."""
        return "compas.scene/Scene"

    def __init__(self, name: str = "Scene", context: str | None = None, *, content_color: "_ContentColor | None" = None, **kwargs: Any) -> None:
        super().__init__(name, context, **kwargs)
        self._content_color = content_color
        self._on_hierarchy_changed: "Callable[[bool], None] | None" = None
        self._on_annotation_changed: "Callable[[SceneAnnotation, bool], None] | None" = None

    def add(self, item: "Data", parent: "SceneObject | SceneNode | None" = None, **kwargs: Any) -> "SceneObject":
        """Add a scene object with Core options, Viewer aliases, and presentation defaults."""
        if isinstance(item, Collection):
            return _add_collection(self, item, parent, kwargs)
        if isinstance(item, (Geometry, Graph, Mesh, VolMesh)):
            # Keep explicitly authored Core fields ahead of aliases and defaults.
            state_fields = get_sceneobject_cls(item).scene_state_fields()
            core_options = {
                field.attribute: kwargs.pop(field.attribute)
                for fields in state_fields.values()
                for field in fields
                if field.attribute in kwargs and (kwargs[field.attribute] is not None or isinstance(None, field.value_type))
            }
            kwargs = _legacy_add_options(item, None, **kwargs) | core_options
        _apply_viewport_defaults(item, self._content_color, kwargs)
        return super().add(item, parent=parent, **kwargs)

    def add_object(self, sceneobject: "SceneObject", parent: "SceneObject | SceneNode | None" = None, *, index: int | None = None) -> "SceneObject":
        """Attach an occurrence and schedule a refresh in its Viewer."""
        added = super().add_object(sceneobject, parent=parent, index=index)
        if self._on_hierarchy_changed is not None:
            self._on_hierarchy_changed(True)
        return added

    def remove(self, sceneobject: "SceneObject | SceneNode", rebuild_buffers: bool = True) -> None:
        """Remove an occurrence and schedule a refresh unless explicitly deferred."""
        super().remove(sceneobject)
        if self._on_hierarchy_changed is not None:
            self._on_hierarchy_changed(rebuild_buffers)

    def add_annotation_entry(self, entry: "SceneAnnotation") -> "SceneAnnotation":
        """Add a world annotation and update its Viewer projection."""
        added = super().add_annotation_entry(entry)
        if self._on_annotation_changed is not None:
            self._on_annotation_changed(added, True)
        return added

    def remove_annotation(self, entry: "SceneAnnotation | UUID") -> None:
        """Remove a world annotation and update its Viewer projection."""
        annotation = self.annotation(entry) if isinstance(entry, UUID) else entry
        super().remove_annotation(annotation)
        if self._on_annotation_changed is not None:
            self._on_annotation_changed(annotation, False)


class _ViewportSceneDecoder(DataDecoder):
    """Decode a saved Scene as an editable Viewer working scene."""

    def object_hook(self, o: dict[Any, Any]) -> Any:
        if o.get("dtype") in {"compas.scene/Scene", "compas_viewer.scene/ViewerScene"}:
            return _ViewportScene.__jsonload__(o["data"], guid=o.get("guid"), name=o.get("name"))
        return super().object_hook(o)
