"""Read and save Scene state for the opt-in Viewer."""

import json
from pathlib import Path
from shutil import rmtree
from stat import S_IMODE
from tempfile import NamedTemporaryFile
from threading import Lock
from typing import TYPE_CHECKING
from uuid import UUID
from uuid import uuid4

from compas.data import Data
from compas.data import json_dump
from compas.data import json_dumps
from compas.data import json_load
from compas.scene import ComponentAnchor
from compas.scene import DistanceDimension
from compas.scene import Scene

if TYPE_CHECKING:
    from collections.abc import Collection
    from collections.abc import Iterator

    from compas.scene import SceneObject


_SAVE_LOCK = Lock()


def visible_scene_objects(scene: Scene) -> "Iterator[SceneObject]":
    """Iterate over objects shown by the opt-in viewport."""
    return (obj for obj in scene.objects if obj.show and all(ancestor.show for ancestor in obj.ancestors))


def read_scene_document(path: Path, *, previous: bool = False) -> Scene:
    """Bind the GUID payloads for the latest or previous saved Scene."""
    revisions = _read_revisions(path.parent)
    if previous:
        revisions = _read_previous_revisions(path.parent, revisions)
    return _read_document_scene(path, revisions)


def list_scene_revisions(path: Path) -> tuple[str, ...]:
    """List saved revision IDs from newest to oldest without loading Scene data."""
    document = path.parent
    return tuple(revision for revision, _ in _iter_saved_revisions(document, _read_revisions(document)))


def read_scene_revision(path: Path, revision: str) -> tuple[Scene, bool]:
    """Read a saved Scene and report whether it is the latest revision."""
    document = path.parent
    latest = _read_revisions(document)
    index = _get_revision_index(document, latest, revision)
    return _read_document_scene(path, index), revision == _saved_revision_id(latest)


def _read_document_scene(path: Path, revisions: dict[str, str]) -> Scene:
    document = path.parent
    scene = json_load(_saved_path(document, path, revisions))
    if not isinstance(scene, Scene):
        raise TypeError(f"Expected a Core Scene in {path}.")
    scene.bind_many(_read_scene_items(document, scene, revisions).values())
    return scene


def _read_revisions(document: Path) -> dict[str, str]:
    try:
        return _read_revision_index(document / "current.json")
    except FileNotFoundError:
        return {}


def _read_revision_index(path: Path) -> dict[str, str]:
    with path.open(encoding="utf-8") as stream:
        revisions = json.load(stream)
    return {file: UUID(revision).hex for file, revision in revisions.items()}


def _read_previous_revisions(document: Path, revisions: dict[str, str]) -> dict[str, str]:
    previous = _previous_revision_index(document, revisions)
    if previous is None:
        raise ValueError("This document has no recorded previous revision.")
    return previous


def _previous_revision_index(document: Path, revisions: dict[str, str], newer: "Collection[str]" = ()) -> dict[str, str] | None:
    previous = document / "previous.json"
    if previous.name in revisions:
        return _read_revision_index(_saved_path(document, previous, revisions))
    if revisions:
        # The original prototype retained its flat base and each revision
        # directory. A sole legacy revision has the flat base as its predecessor.
        directories = {path.name for path in (document / ".revisions").iterdir() if path.is_dir()}.difference(newer)
        if len(directories) == 1 and directories == set(revisions.values()):
            return {}
    return None


def _saved_revision_id(index: dict[str, str]) -> str:
    return index.get("previous.json", "legacy" if index else "base")


def _iter_saved_revisions(document: Path, latest: dict[str, str]) -> "Iterator[tuple[str, dict[str, str]]]":
    index: dict[str, str] | None = latest
    visited: set[str] = set()
    while index is not None:
        revision = _saved_revision_id(index)
        if revision in visited:
            raise ValueError("The Scene revision history contains a cycle.")
        yield revision, index
        visited.add(revision)
        index = _previous_revision_index(document, index, visited)


def _get_revision_index(document: Path, latest: dict[str, str], revision: str) -> dict[str, str]:
    for saved_revision, index in _iter_saved_revisions(document, latest):
        if saved_revision == revision:
            return index
    raise ValueError(f"Scene revision {revision!r} is unavailable.")


def _saved_path(document: Path, path: Path, revisions: dict[str, str]) -> Path:
    relative = path.relative_to(document)
    revision = revisions.get(relative.as_posix())
    return document / ".revisions" / revision / relative if revision is not None else path


def _read_scene_items(document: Path, scene: Scene, revisions: dict[str, str]) -> dict[UUID, Data]:
    items: dict[UUID, Data] = {}

    def read_item(guid: "UUID", entry_guid: "UUID") -> Data:
        if guid not in items:
            item_path = _saved_path(document, document / "data" / f"{guid}.json", revisions)
            try:
                item = json_load(item_path)
            except Exception as error:
                raise ValueError(f"Cannot load item {guid} for Scene entry {entry_guid} from {item_path}: {error}") from error
            if not isinstance(item, Data) or item.guid != guid:
                raise ValueError(f"Expected Data with GUID {guid} for Scene entry {entry_guid} in {item_path}.")
            items[guid] = item
        return items[guid]

    for obj in visible_scene_objects(scene):
        if obj.item_guid is not None:
            read_item(obj.item_guid, obj.guid)

    for entry in scene.annotations:
        if not entry.show:
            continue
        item = read_item(entry.item_guid, entry.guid)
        if isinstance(item, DistanceDimension):
            for anchor in (item.start, item.end):
                if isinstance(anchor, ComponentAnchor):
                    target = scene.object_store.get(anchor.object_guid)
                    if target is not None and target.item_guid is not None:
                        read_item(target.item_guid, entry.guid)

    return items


def save_scene_document(path: Path, scene: Scene) -> None:
    """Save the Scene and its edited GUID payloads as one visible state."""
    with _SAVE_LOCK:
        document = path.parent
        revisions = _read_revisions(document)
        changes = _document_changes(path, scene, revisions)
        if changes:
            _publish_revision(document, revisions, changes)


def restore_previous_scene_document(path: Path) -> Scene:
    """Publish the previous Scene as latest and retain the version it replaces."""
    with _SAVE_LOCK:
        document = path.parent
        latest = _read_revisions(document)
        previous = _read_previous_revisions(document, latest)
        return _restore_document_revision(path, latest, previous)


def restore_scene_revision(path: Path, revision: str) -> Scene:
    """Publish a saved Scene as latest while retaining the current history."""
    with _SAVE_LOCK:
        document = path.parent
        latest = _read_revisions(document)
        index = _get_revision_index(document, latest, revision)
        return _restore_document_revision(path, latest, index)


def _restore_document_revision(path: Path, latest: dict[str, str], index: dict[str, str]) -> Scene:
    scene = _read_document_scene(path, index)
    latest_scene = json_load(_saved_path(path.parent, path, latest))
    if not isinstance(latest_scene, Scene) or latest_scene.guid != scene.guid:
        raise ValueError(f"The selected revision differs from the Scene document at {path}.")
    _publish_revision(path.parent, index, {}, previous=latest)
    return scene


def _document_changes(path: Path, scene: Scene, revisions: dict[str, str]) -> dict[Path, Data]:
    document = path.parent
    previous = json_load(_saved_path(document, path, revisions))
    if not isinstance(previous, Scene) or previous.guid != scene.guid:
        raise ValueError(f"The Scene at {path} differs from the open document.")

    if _referenced_item_guids(scene) - _referenced_item_guids(previous):
        raise ValueError("Save Scene requires the document's existing item GUIDs.")

    changes: dict[Path, Data] = {}
    saved_items = _read_scene_items(document, scene, revisions)
    for guid, item in scene.item_store.items():
        item_path = document / "data" / f"{guid}.json"
        saved_item = saved_items.get(guid)
        if saved_item is None:
            saved_item = json_load(_saved_path(document, item_path, revisions))
        if not isinstance(saved_item, Data) or saved_item.guid != guid or item.guid != guid:
            raise ValueError(f"Expected Data with GUID {guid} in {item_path}.")
        saved_items[guid] = saved_item
        # Values returned as defensive copies can carry fresh nested GUIDs.
        if saved_item.name != item.name or json_dumps(saved_item, minimal=True) != json_dumps(item, minimal=True):
            changes[item_path] = item

    previous.bind_many(saved_items.values())
    if _scene_state(previous) != _scene_state(scene):
        changes[path] = scene
    return changes


def _publish_revision(document: Path, revisions: dict[str, str], changes: dict[Path, Data], *, previous: dict[str, str] | None = None) -> None:
    revision = uuid4().hex
    directory = document / ".revisions" / revision
    directory.mkdir(parents=True)
    updated = revisions.copy()
    try:
        for path, data in changes.items():
            relative = path.relative_to(document)
            target = directory / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            json_dump(data, target)
            updated[relative.as_posix()] = revision
        json_dump(revisions if previous is None else previous, directory / "previous.json")
        updated["previous.json"] = revision
        # Readers resolve all payloads from the same index. Publish it last.
        _replace_json(document / "current.json", updated)
    except Exception:
        rmtree(directory)
        try:
            directory.parent.rmdir()
        except OSError:
            pass
        raise


def _scene_state(scene: Scene) -> tuple[str, "tuple[tuple[UUID, str], ...]"]:
    # Minimal JSON captures values without fresh layout vector GUIDs. Keep
    # the authored object and annotation identities and names separately.
    entries = (scene.root, *scene.objects, *scene.annotations)
    return json_dumps(scene, minimal=True), tuple((entry.guid, entry.name) for entry in entries)


def _replace_json(path: Path, data: dict[str, str]) -> None:
    temporary_path = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".scene-", suffix=".tmp", delete=False) as stream:
            temporary_path = Path(stream.name)
        json_dump(data, temporary_path)
        if path.exists():
            temporary_path.chmod(S_IMODE(path.stat().st_mode))
        temporary_path.replace(path)
        temporary_path = None
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _referenced_item_guids(scene: Scene) -> "set[UUID]":
    return {obj.item_guid for obj in scene.objects if obj.item_guid is not None} | {entry.item_guid for entry in scene.annotations}
