"""Read and save Scene state for the opt-in Viewer."""

import json
from copy import deepcopy
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from shutil import rmtree
from stat import S_IMODE
from tempfile import NamedTemporaryFile
from tempfile import TemporaryDirectory
from threading import Lock
from typing import TYPE_CHECKING
from typing import Self
from uuid import UUID
from uuid import uuid4

from compas.data import Data
from compas.data import json_dump
from compas.data import json_dumps
from compas.data import json_load
from compas.data import json_loads
from compas.datastructures import Graph
from compas.geometry import Brep
from compas.scene import ComponentAnchor
from compas.scene import DistanceDimension
from compas.scene import Scene

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Collection
    from collections.abc import Iterator
    from collections.abc import Mapping

    from compas.data import DataDecoder
    from compas.scene import SceneObject


_SAVE_LOCK = Lock()
_HISTORY_FILE = "history.json"

type _ItemReader = Callable[[UUID, UUID], Data]
type _History = dict[str, dict[str, str] | None]
type _DocumentChanges = dict[Path, Data | _History]


@dataclass(frozen=True, slots=True)
class _CapturedRevision:
    description: str
    items: dict[UUID, Data]
    item_reader: _ItemReader | None

    def read_item(self, guid: UUID, entry_guid: UUID) -> Data:
        if guid in self.items:
            return _copy_item(self.items[guid])
        if self.item_reader is None:
            raise ValueError(f"Item {guid} for Scene entry {entry_guid} has no bound data in this revision.")
        return self.item_reader(guid, entry_guid)

    def open(self) -> tuple[Scene, _ItemReader]:
        scene = json_loads(self.description)
        assert isinstance(scene, Scene)
        scene.bind_many(_read_scene_items(scene, self.read_item).values())
        return scene, self.read_item

    def files(self, path: Path, draft_items: "Mapping[UUID, Data]") -> _DocumentChanges:
        scene = json_loads(self.description)
        assert isinstance(scene, Scene)
        changes: _DocumentChanges = {path: scene}
        for guid, entry_guid in _item_entries(scene).items():
            item = self.items.get(guid)
            if isinstance(item, Brep) and item.units is None:
                draft_item = draft_items.get(guid)
                if isinstance(draft_item, Brep) and draft_item.units is not None:
                    # A late model-unit declaration supplies metadata for the same native coordinates.
                    item = item.copy(copy_guid=True)
                    item.units = draft_item.units
            changes[path.parent / "data" / f"{guid}.json"] = item if item is not None else self.read_item(guid, entry_guid)
        return changes


class SceneDocument:
    """Own the working Scene and its explicit revisions independently of a save destination."""

    def __init__(self, draft: Scene) -> None:
        self.draft = draft
        self.path: Path | None = None
        self.item_reader: _ItemReader | None = None
        self._index: dict[str, str] = {}
        self._history: dict[str, _CapturedRevision | dict[str, str] | None] = {}

    @classmethod
    def open(cls, path: Path, *, decoder: "type[DataDecoder] | None" = None) -> Self:
        """Open a saved working Scene with its history and pinned data reader."""
        index = _read_revisions(path.parent)
        scene, reader = _open_saved_revision(path.parent, path, index, decoder=decoder)
        document = cls(scene)
        document.path = path
        document.item_reader = reader
        document._index = index
        document._history.update(_read_history(path.parent, index))
        return document

    @property
    def revisions(self) -> tuple[str, ...]:
        """Return the visible revision IDs, newest first."""
        self.ensure_baseline()
        return tuple(reversed(self._history))

    def ensure_baseline(self) -> None:
        """Capture the starting state once the Scene is ready to display."""
        if not self._history:
            self._history["base"] = self._capture_draft()

    def add_revision(self) -> str:
        """Capture a new immutable revision of the working Scene."""
        self.ensure_baseline()
        revision = uuid4().hex
        self._history[revision] = self._capture_draft()
        return revision

    def open_revision(self, revision: str) -> tuple[Scene, _ItemReader]:
        """Read an independent copy of a recorded revision and its data reader."""
        self.ensure_baseline()
        if revision not in self._history:
            raise ValueError(f"Scene revision {revision!r} is unavailable.")
        saved = self._history[revision]
        if isinstance(saved, _CapturedRevision):
            return saved.open()
        assert self.path is not None
        if saved is None:
            return _open_saved_revision(self.path.parent, _history_scene(self.path.parent, revision), self._index)
        return _open_saved_revision(self.path.parent, self.path, saved)

    def save(self, destination: Path | None = None) -> None:
        """Save the draft and recorded history without adding a history entry."""
        self.ensure_baseline()
        with _SAVE_LOCK:
            if self.path is None:
                if destination is None:
                    raise ValueError("Choose a destination for the Scene document.")
                self.path = _create_scene_document(destination, self.draft, self._history_changes(destination))
                return

            if destination is not None:
                raise ValueError("The Scene document already has a save destination.")
            directory = self.path.parent
            if _read_revisions(directory) != self._index:
                raise ValueError("The Scene document changed on disk. Reopen it before saving.")
            changes: _DocumentChanges = _document_changes(self.path, self.draft, self._index, allow_new_items=True)
            changes.update(self._history_changes(directory))
            if changes:
                self._index = _publish_revision(directory, self._index, changes)
                self.item_reader = partial(_read_scene_item, directory, self._index)

    def _capture_draft(self) -> _CapturedRevision:
        bindings = self.draft.item_store
        items = {guid: _copy_item(item) for guid in _item_entries(self.draft) if (item := bindings.get(guid)) is not None}
        return _CapturedRevision(json_dumps(self.draft), items, self.item_reader)

    def _history_changes(self, directory: Path) -> _DocumentChanges:
        path = directory / _HISTORY_FILE
        manifest: _History = {}
        changes: _DocumentChanges = {}
        for revision, saved in self._history.items():
            manifest[revision] = saved if isinstance(saved, dict) else None
            if isinstance(saved, _CapturedRevision):
                descriptor = _history_scene(directory, revision)
                if not _saved_path(directory, descriptor, self._index).is_file():
                    changes.update(saved.files(descriptor, self.draft.item_store))
        stored = _saved_path(directory, path, self._index)
        if not stored.is_file() or _read_history(directory, self._index) != manifest:
            changes[path] = manifest
        return changes


def _copy_item(item: Data) -> Data:
    if isinstance(item, Graph):
        # Graph's JSON round trip requires literal node keys, while live Graphs can use opaque keys.
        return deepcopy(item)
    copied = item.copy(copy_guid=True)
    if isinstance(item, Brep) and isinstance(copied, Brep):
        copied.units = item.units
    return copied


def _history_scene(directory: Path, revision: str) -> Path:
    return directory / ".history" / revision / "scene.json"


def _read_history(directory: Path, index: dict[str, str]) -> _History:
    path = _saved_path(directory, directory / _HISTORY_FILE, index)
    try:
        with path.open(encoding="utf-8") as stream:
            value = json.load(stream)
    except FileNotFoundError:
        if _HISTORY_FILE in index:
            raise
        return dict(reversed(tuple(_iter_saved_revisions(directory, index))))
    if not isinstance(value, dict) or not value:
        raise ValueError("Expected a non-empty Scene revision history.")
    history: _History = {}
    for revision, legacy in value.items():
        if revision not in {"base", "legacy"} and UUID(revision).hex != revision:
            raise ValueError(f"Invalid Scene revision ID: {revision!r}.")
        history[revision] = None if legacy is None else _validate_revision_index(legacy)
    return history


def visible_scene_objects(scene: Scene) -> "Iterator[SceneObject]":
    """Iterate over objects shown by the opt-in viewport."""
    return (obj for obj in scene.objects if obj.show and all(ancestor.show for ancestor in obj.ancestors))


def read_scene_document(path: Path, *, previous: bool = False) -> Scene:
    """Bind the GUID payloads for the latest or previous saved Scene."""
    revisions = _read_revisions(path.parent)
    if previous:
        revisions = _read_previous_revisions(path.parent, revisions)
    return _read_document_scene(path, revisions)


def open_scene_document(path: Path) -> tuple[Scene, _ItemReader]:
    """Open the current Scene and supply a reader pinned to that saved revision."""
    document = path.parent
    revisions = _read_revisions(document)
    return _open_saved_revision(document, path, revisions)


def list_scene_revisions(path: Path) -> tuple[str, ...]:
    """List file generations from newest to oldest without loading Scene data."""
    document = path.parent
    return tuple(revision for revision, _ in _iter_saved_revisions(document, _read_revisions(document)))


def read_scene_revision(path: Path, revision: str) -> tuple[Scene, bool]:
    """Read a saved Scene and report whether it is the latest revision."""
    document = path.parent
    latest = _read_revisions(document)
    index = _get_revision_index(document, latest, revision)
    return _read_document_scene(path, index), revision == _saved_revision_id(latest)


def _read_document_scene(path: Path, revisions: dict[str, str]) -> Scene:
    return _open_saved_revision(path.parent, path, revisions)[0]


def _open_saved_revision(document: Path, path: Path, revisions: dict[str, str], *, decoder: "type[DataDecoder] | None" = None) -> tuple[Scene, _ItemReader]:
    source = _saved_path(document, path, revisions)
    if decoder is None:
        scene = json_load(source)
    else:
        with source.open(encoding="utf-8") as stream:
            scene = json.load(stream, cls=decoder)
    if not isinstance(scene, Scene):
        raise TypeError(f"Expected a Core Scene in {path}.")
    reader = partial(_read_scene_item, document, revisions, data_directory=path.parent / "data")
    scene.bind_many(_read_scene_items(scene, reader).values())
    return scene, reader


def _read_revisions(document: Path) -> dict[str, str]:
    try:
        return _read_revision_index(document / "current.json")
    except FileNotFoundError:
        return {}


def _read_revision_index(path: Path) -> dict[str, str]:
    with path.open(encoding="utf-8") as stream:
        return _validate_revision_index(json.load(stream))


def _validate_revision_index(revisions: object) -> dict[str, str]:
    if not isinstance(revisions, dict) or any(not isinstance(key, str) or not isinstance(value, str) for key, value in revisions.items()):
        raise ValueError("Expected a mapping of Scene files to generation IDs.")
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


def _read_scene_items(scene: Scene, reader: _ItemReader) -> dict[UUID, Data]:
    items: dict[UUID, Data] = {}

    def read_item(guid: "UUID", entry_guid: "UUID") -> Data:
        if guid not in items:
            items[guid] = reader(guid, entry_guid)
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


def _read_scene_item(document: Path, revisions: dict[str, str], guid: UUID, entry_guid: UUID, *, data_directory: Path | None = None) -> Data:
    item_path = _saved_path(document, (data_directory if data_directory is not None else document / "data") / f"{guid}.json", revisions)
    try:
        item = json_load(item_path)
    except Exception as error:
        raise ValueError(f"Cannot load item {guid} for Scene entry {entry_guid} from {item_path}: {error}") from error
    if not isinstance(item, Data) or item.guid != guid:
        raise ValueError(f"Expected Data with GUID {guid} for Scene entry {entry_guid} in {item_path}.")
    return item


def create_scene_document(document: Path, scene: Scene) -> Path:
    """Write the base revision of a new Scene document and return its entry file."""
    return _create_scene_document(document, scene, {})


def _create_scene_document(document: Path, scene: Scene, history: _DocumentChanges) -> Path:
    if document.suffix != ".scene":
        raise ValueError("Choose a destination ending in .scene.")

    # Stage all serialization beside the destination. Reserve the directory
    # exclusively and publish scene.json last, after its payloads are ready.
    with TemporaryDirectory(dir=document.parent, prefix=".scene-") as temporary:
        staging = Path(temporary)
        data = staging / "data"
        data.mkdir()
        for guid in sorted(_referenced_item_guids(scene)):
            json_dump(scene.item(guid), data / f"{guid}.json")
        json_dump(scene, staging / "scene.json")
        _write_document_changes(document, history, staging)
        document.mkdir()
        path = document / "scene.json"
        try:
            for child in staging.iterdir():
                if child.name != path.name:
                    child.rename(document / child.name)
            (staging / "scene.json").rename(path)
        except Exception:
            rmtree(document)
            raise
    return path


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


def _document_changes(path: Path, scene: Scene, revisions: dict[str, str], *, allow_new_items: bool = False) -> _DocumentChanges:
    document = path.parent
    previous = json_load(_saved_path(document, path, revisions))
    if not isinstance(previous, Scene) or previous.guid != scene.guid:
        raise ValueError(f"The Scene at {path} differs from the open document.")

    entries = _item_entries(scene)
    new_items = entries.keys() - _referenced_item_guids(previous)
    if new_items and not allow_new_items:
        raise ValueError("Save Scene requires the document's existing item GUIDs.")

    changes: _DocumentChanges = {}

    def read_item(guid: UUID, entry_guid: UUID) -> Data:
        if guid in new_items:
            return scene.item(guid, object_guid=entry_guid)
        return _read_scene_item(document, revisions, guid, entry_guid)

    saved_items = _read_scene_items(scene, read_item)
    for guid in new_items:
        changes[document / "data" / f"{guid}.json"] = scene.item(guid, object_guid=entries[guid])
        saved_items.pop(guid, None)
    for guid, item in scene.item_store.items():
        if guid in new_items or (allow_new_items and guid not in entries):
            continue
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


def _write_document_changes(document: Path, changes: _DocumentChanges, staging: Path) -> None:
    for path, data in changes.items():
        target = staging / path.relative_to(document)
        target.parent.mkdir(parents=True, exist_ok=True)
        json_dump(data, target)


def _publish_revision(document: Path, revisions: dict[str, str], changes: _DocumentChanges, *, previous: dict[str, str] | None = None) -> dict[str, str]:
    revision = uuid4().hex
    directory = document / ".revisions" / revision
    directory.mkdir(parents=True)
    updated = revisions.copy()
    try:
        _write_document_changes(document, changes, directory)
        updated.update((path.relative_to(document).as_posix(), revision) for path in changes)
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
    return updated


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
    return set(_item_entries(scene))


def _item_entries(scene: Scene) -> dict[UUID, UUID]:
    entries = {obj.item_guid: obj.guid for obj in scene.objects if obj.item_guid is not None}
    entries.update((entry.item_guid, entry.guid) for entry in scene.annotations)
    return entries
