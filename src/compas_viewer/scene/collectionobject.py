from typing import TYPE_CHECKING
from typing import Any

from compas.data import Data
from compas.datastructures import Mesh
from compas.geometry import Geometry

if TYPE_CHECKING:
    from compas.scene import Group
    from compas.scene import Scene
    from compas.scene import SceneNode
    from compas.scene import SceneObject


class Collection(Data):
    """Compatibility shortcut for adding a group of items to a Viewer-created scene.

    The scene stores a Core group and individual child objects when added. The
    same items may also be added to an explicit Core Scene group.

    """

    def __init__(self, items: list[Geometry | Mesh] | None = None, **kwargs) -> None:
        super().__init__(**kwargs)
        self.items = items or []

    @property
    def __data__(self) -> dict[str, list[Geometry | Mesh]]:
        return {"items": self.items}


def _add_collection(
    scene: "Scene",
    collection: Collection,
    parent: "SceneObject | SceneNode | None",
    options: dict[str, Any],
) -> "Group":
    """Expand the shortcut into a group and its individually bound children."""
    child_options = dict(options)
    name = child_options.pop("name", None) or collection.name or "Collection"
    group_options = {"transformation": child_options.pop("transformation", None)}
    group_options.update({field: child_options[field] for field in ("show", "color", "opacity") if child_options.get(field) is not None})
    group = scene.add_group(name=name, parent=parent, **group_options)
    try:
        for item in collection.items:
            scene.add(item, parent=group, **child_options)
    except Exception:
        scene.remove(group)
        raise
    return group
