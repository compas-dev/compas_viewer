from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from compas.data import json_dump
from compas.data import json_load
from compas.datastructures import Graph
from compas.datastructures import Mesh
from compas.geometry import Point
from compas.geometry import Translation
from compas.scene import ComponentAnchor
from compas.scene import DistanceDimension
from compas.scene import PointAnchor
from compas.scene import Scene
from compas_viewer import Viewer
from compas_viewer._scene_document import SceneDocument
from compas_viewer._scene_document import create_scene_document
from compas_viewer._scene_document import list_scene_revisions
from compas_viewer._scene_document import open_scene_document
from compas_viewer._scene_document import read_scene_document
from compas_viewer._scene_document import read_scene_revision
from compas_viewer._scene_document import restore_previous_scene_document
from compas_viewer._scene_document import restore_scene_revision
from compas_viewer._scene_document import save_scene_document


def mesh(length: float) -> Mesh:
    return Mesh.from_vertices_and_faces([(0, 0, 0), (length, 0, 0), (0, 1, 0)], [(0, 1, 2)])


def test_scene_document_revisions_are_available_before_save_and_stay_separate_from_saves(tmp_path: Path) -> None:
    draft = Scene()
    document = SceneDocument(draft)
    point = Point(1, 0, 0)
    first = draft.add(point, name="First")
    second = draft.add(point, name="Second")

    assert document.path is None and document.draft is draft
    assert document.revisions == ("base",)
    point.x = 2
    first.transformation = Translation.from_vector([3, 0, 0])
    revision = document.add_revision()
    point.x = 4
    assert not list(tmp_path.iterdir())

    baseline, _ = document.open_revision("base")
    assert baseline.guid == draft.guid
    assert baseline.object(first.guid).item.x == 1
    at_revision, _ = document.open_revision(revision)
    assert at_revision is not draft
    copied_point = at_revision.object(first.guid).item
    assert copied_point is at_revision.object(second.guid).item and copied_point.guid == point.guid
    assert copied_point.x == 2 and at_revision.object(first.guid).worldtransformation.translation_vector.x == 3
    copied_point.x = 99
    assert point.x == 4 and document.open_revision(revision)[0].item(point.guid).x == 2

    document.save(tmp_path / "Scene.scene")
    path = tmp_path / "Scene.scene" / "scene.json"
    assert document.path == path
    assert SceneDocument.open(path).revisions == (revision, "base")
    new_item = Point(8, 0, 0)
    added = draft.add(new_item)
    point.x = 5
    document.save()

    reopened = SceneDocument.open(path)
    assert reopened.revisions == document.revisions == (revision, "base")
    assert reopened.draft.object(added.guid).item.guid == new_item.guid
    assert reopened.draft.object(first.guid).item.x == 5
    assert reopened.open_revision(revision)[0].object(first.guid).item.x == 2
    assert reopened.open_revision("base")[0].object(first.guid).item.x == 1


def test_scene_document_preserves_legacy_history_and_reads_hidden_items_from_the_open_revision(tmp_path: Path) -> None:
    scene = Scene()
    point = Point(1, 0, 0)
    hidden = scene.add(point, show=False)
    visible = scene.add(Point(0, 0, 0))
    path = create_scene_document(tmp_path / "Legacy.scene", scene)
    point.x = 2
    save_scene_document(path, scene)
    previous, base = list_scene_revisions(path)

    with patch("compas_viewer._scene_document.json_load", wraps=json_load) as load:
        document = SceneDocument.open(path)
    assert document.revisions == (previous, base)
    assert [call.args[0].name for call in load.call_args_list] == ["scene.json", f"{visible.item.guid}.json"]
    assert point.guid not in document.draft.item_store
    explicit = document.add_revision()
    (_, previous_reader) = document.open_revision(previous)
    (_, base_reader) = document.open_revision(base)
    assert previous_reader(point.guid, hidden.guid).x == 2
    assert base_reader(point.guid, hidden.guid).x == 1
    assert document.item_reader is not None
    current = document.item_reader(point.guid, hidden.guid)
    document.draft.bind(current)
    current.x = 4
    document.save()

    reopened = SceneDocument.open(path)
    assert reopened.revisions == (explicit, previous, base)
    historical, snapshot_reader = reopened.open_revision(explicit)
    assert point.guid not in historical.item_store
    assert snapshot_reader(point.guid, hidden.guid).x == 2
    assert reopened.item_reader is not None and reopened.item_reader(point.guid, hidden.guid).x == 4
    assert reopened.open_revision(previous)[1](point.guid, hidden.guid).x == 2
    assert reopened.open_revision(base)[1](point.guid, hidden.guid).x == 1


def test_scene_document_failed_save_keeps_saved_draft_and_history_and_can_retry(tmp_path: Path) -> None:
    draft = Scene()
    point = Point(1, 0, 0)
    draft.add(point)
    document = SceneDocument(draft)
    document.save(tmp_path / "Scene.scene")
    assert document.path is not None
    point.x = 2
    revision = document.add_revision()
    point.x = 3

    with patch.object(Path, "replace", side_effect=OSError("could not publish")), pytest.raises(OSError, match="could not publish"):
        document.save()

    reopened = SceneDocument.open(document.path)
    assert reopened.revisions == ("base",)
    assert reopened.draft.item(point.guid).x == 1
    assert document.revisions == (revision, "base") and document.draft.item(point.guid).x == 3
    document.save()
    reopened = SceneDocument.open(document.path)
    assert reopened.revisions == (revision, "base")
    assert reopened.draft.item(point.guid).x == 3
    assert reopened.open_revision(revision)[0].item(point.guid).x == 2


def test_scene_document_save_detects_a_newer_on_disk_draft(tmp_path: Path) -> None:
    scene = Scene()
    point = Point(1, 0, 0)
    scene.add(point)
    document = SceneDocument(scene)
    document.save(tmp_path / "Scene.scene")
    assert document.path is not None
    stale = SceneDocument.open(document.path)
    point.x = 2
    revision = document.add_revision()
    document.save()

    stale.draft.item(point.guid).x = 3
    with pytest.raises(ValueError, match="changed on disk"):
        stale.save()

    assert stale.revisions == ("base",) and stale.draft.item(point.guid).x == 3
    reopened = SceneDocument.open(document.path)
    assert reopened.revisions == (revision, "base") and reopened.draft.item(point.guid).x == 2


def test_scene_document_snapshots_live_graphs_with_opaque_node_keys() -> None:
    graph = Graph()
    opaque = object()
    graph.add_node(opaque, x=1, y=0, z=0)
    graph.add_node("stable", x=2, y=0, z=0)
    graph.add_edge(opaque, "stable")
    scene = Scene()
    first = scene.add(graph)
    second = scene.add(graph)
    document = SceneDocument(scene)
    document.ensure_baseline()
    graph.node_attribute(opaque, "x", 3)

    baseline, _ = document.open_revision("base")
    captured = baseline.object(first.guid).item
    assert isinstance(captured, Graph) and captured.guid == graph.guid
    assert captured is baseline.object(second.guid).item
    ((copied_key, end_key),) = captured.edges()
    assert end_key == "stable" and captured.node_coordinates(copied_key) == [1, 0, 0]
    assert graph.node_coordinates(opaque) == [3, 0, 0]
    captured.node_attribute(copied_key, "x", 9)
    pristine = document.open_revision("base")[0].item(graph.guid)
    ((pristine_key, _),) = pristine.edges()
    assert pristine.node_coordinates(pristine_key) == [1, 0, 0]


def test_scene_document_brep_snapshot_uses_late_unit_declaration_on_save(tmp_path: Path) -> None:
    from compas.geometry import Box
    from compas.geometry import Brep
    from compas.geometry import brep_json_context

    pytest.importorskip("compas_occ")
    pytest.importorskip("OCC")
    scene = Scene()
    solid = Brep.from_box(Box(2))
    scene.add(solid)
    document = SceneDocument(scene)
    document.ensure_baseline()
    solid.transform(Translation.from_vector([2, 0, 0]))
    solid.units = "mm"
    revision = document.add_revision()
    solid.transform(Translation.from_vector([2, 0, 0]))
    document.save(tmp_path / "Brep.scene")

    assert document.open_revision("base")[0].item(solid.guid).units is None
    assert document.path is not None
    with brep_json_context(backend="occ"):
        reopened = SceneDocument.open(document.path)
        base = reopened.open_revision("base")[0].item(solid.guid)
        earlier = reopened.open_revision(revision)[0].item(solid.guid)
    assert base.units == "mm" and base.centroid.x == pytest.approx(0)
    assert earlier.units == "mm" and earlier.centroid.x == pytest.approx(2)
    assert reopened.draft.item(solid.guid).units == "mm" and reopened.draft.item(solid.guid).centroid.x == pytest.approx(4)


def test_scene_document_brep_snapshot_respects_explicit_serialization_context(tmp_path: Path) -> None:
    from compas.geometry import Box
    from compas.geometry import Brep
    from compas.geometry import brep_json_context

    pytest.importorskip("compas_occ")
    pytest.importorskip("OCC")
    scene = Scene()
    solid = Brep.from_box(Box(2))
    scene.add(solid)
    document = SceneDocument(scene)
    with brep_json_context(backend="occ", units="mm"):
        document.save(tmp_path / "Brep.scene")
        assert document.path is not None
        reopened = SceneDocument.open(document.path)
        assert reopened.open_revision("base")[0].item(solid.guid).units == "mm"
    assert solid.units is None
    assert document.open_revision("base")[0].item(solid.guid).units is None


def test_create_scene_document_publishes_a_reopenable_base_revision(tmp_path: Path) -> None:
    scene = Scene()
    data = mesh(1.0)
    first = scene.add(data)
    second = scene.add(data, transformation=Translation.from_vector([2, 0, 0]))
    entry = scene.add_annotation(DistanceDimension(PointAnchor([0, 0, 0]), ComponentAnchor(first.guid, "vertex", 1), unit="m"))
    document = tmp_path / "New.scene"

    path = create_scene_document(document, scene)

    assert path == document / "scene.json"
    assert list_scene_revisions(path) == ("base",)
    assert set(file.name for file in (document / "data").iterdir()) == {f"{data.guid}.json", f"{entry.item_guid}.json"}
    assert not json_load(path).item_store
    restored = read_scene_document(path)
    assert restored.guid == scene.guid
    assert restored.object(first.guid).item is restored.object(second.guid).item
    restored_dimension = restored.annotation(entry.guid).item
    assert isinstance(restored_dimension, DistanceDimension) and restored_dimension.distance(restored) == pytest.approx(1)

    restored.object(second.guid).transformation = Translation.from_vector([4, 0, 0])
    save_scene_document(path, restored)
    assert read_scene_document(path).object(second.guid).worldtransformation.translation_vector.x == pytest.approx(4)
    assert read_scene_document(path, previous=True).object(second.guid).worldtransformation.translation_vector.x == pytest.approx(2)

    with pytest.raises(FileExistsError):
        create_scene_document(document, Scene())

    assert read_scene_document(path).guid == scene.guid


def test_create_scene_document_rolls_back_a_failed_publication(tmp_path: Path, monkeypatch) -> None:
    scene = Scene()
    scene.add(mesh(1.0))
    destination = tmp_path / "New.scene"
    rename = Path.rename

    def fail_descriptor(source: Path, target: Path) -> Path:
        if target == destination / "scene.json":
            assert (destination / "data").is_dir()
            assert not target.exists()
            raise OSError("could not publish")
        return rename(source, target)

    monkeypatch.setattr(Path, "rename", fail_descriptor)
    with pytest.raises(OSError, match="could not publish"):
        create_scene_document(destination, scene)
    assert not list(tmp_path.iterdir())


def test_scene_document_reads_each_needed_item_once(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    scene = Scene()
    visible, measured, unrelated = (mesh(length) for length in (1.0, 2.0, 3.0))
    first = scene.add(visible)
    second = scene.add(visible)
    hidden = scene.add_group("Hidden", show=False)
    measured_obj = scene.add(measured, parent=hidden)
    scene.add(unrelated, parent=hidden)
    dimension = DistanceDimension(PointAnchor([0, 0, 0]), ComponentAnchor(measured_obj.guid, "vertex", 1), unit="m")
    entry = scene.add_annotation(dimension)
    scene_path = tmp_path / "scene.json"
    json_dump(scene, scene_path)
    for item in (visible, measured, dimension):
        json_dump(item, data_dir / f"{item.guid}.json")
    (data_dir / f"{unrelated.guid}.json").write_text("{", encoding="utf-8")

    with patch("compas_viewer._scene_document.json_load", wraps=json_load) as load:
        loaded = read_scene_document(scene_path)

    assert loaded.object(first.guid).item is loaded.object(second.guid).item
    assert set(loaded.item_store) == {visible.guid, measured.guid, dimension.guid}
    restored_dimension = loaded.annotation(entry.guid).item
    assert isinstance(restored_dimension, DistanceDimension)
    assert restored_dimension.distance(loaded) == pytest.approx(2.0)
    assert [call.args[0] for call in load.call_args_list] == [scene_path, *(data_dir / f"{item.guid}.json" for item in (visible, dimension, measured))]


def test_binding_hidden_object_reads_the_open_revision(tmp_path: Path) -> None:
    scene = Scene()
    point = Point(1.0, 2.0, 3.0)
    first = scene.add(point, show=False, show_points=True)
    second = scene.add(point, show=False, show_points=True)
    path = create_scene_document(tmp_path / "Hidden.scene", scene)

    with patch("compas_viewer._scene_document.json_load", wraps=json_load) as load:
        loaded, read_item = open_scene_document(path)
    load.assert_called_once_with(path)
    assert not loaded.item_store

    point.x = 4.0
    save_scene_document(path, scene)

    viewer = object.__new__(Viewer)
    viewer._scene_display = SimpleNamespace(scene=loaded)
    viewer._scene_document = SimpleNamespace(item_reader=read_item)
    first_loaded = loaded.object(first.guid)
    second_loaded = loaded.object(second.guid)
    assert viewer._bind_document_object_item(first_loaded)
    assert not viewer._bind_document_object_item(second_loaded)
    assert first_loaded.item is second_loaded.item
    assert first_loaded.item.guid == point.guid and first_loaded.item.x == 1.0
    assert not first_loaded.show and not second_loaded.show


@pytest.mark.parametrize("damage", ["missing", "malformed", "wrong-guid"])
def test_scene_document_reports_the_required_item_and_entry(tmp_path: Path, damage: str) -> None:
    scene = Scene()
    item = mesh(1.0)
    obj = scene.add(item)
    scene_path = tmp_path / "scene.json"
    json_dump(scene, scene_path)
    item_path = tmp_path / "data" / f"{item.guid}.json"
    item_path.parent.mkdir()
    if damage == "malformed":
        item_path.write_text("{", encoding="utf-8")
    elif damage == "wrong-guid":
        json_dump(mesh(1.0), item_path)

    with pytest.raises(ValueError) as error:
        read_scene_document(scene_path)

    assert all(value in str(error.value) for value in (str(obj.guid), str(item.guid), str(item_path)))
    assert json_load(scene_path).object(obj.guid).item_guid == item.guid


@pytest.fixture
def saved_mesh(tmp_path: Path) -> tuple[Path, Path, Scene]:
    scene = Scene()
    item = mesh(1.0)
    obj = scene.add(item)
    dimension = DistanceDimension(PointAnchor([0, 0, 0]), ComponentAnchor(obj.guid, "vertex", 1), unit="m")
    scene.add_annotation(dimension)
    scene_path = tmp_path / "scene.json"
    item_path = tmp_path / "data" / f"{item.guid}.json"
    item_path.parent.mkdir()
    json_dump(scene, scene_path)
    json_dump(item, item_path)
    json_dump(dimension, item_path.parent / f"{dimension.guid}.json")
    return scene_path, item_path, read_scene_document(scene_path)


def test_save_scene_document_preserves_item_files(saved_mesh: tuple[Path, Path, Scene]) -> None:
    scene_path, item_path, scene = saved_mesh
    item_before = item_path.read_bytes(), item_path.stat().st_mtime_ns
    unrelated = item_path.parent / "unrelated.json"
    unrelated.write_text("{", encoding="utf-8")
    (obj,) = scene.objects
    obj.transformation = Translation.from_vector([2, 0, 0])

    save_scene_document(scene_path, scene)

    reopened = read_scene_document(scene_path)
    assert reopened.guid == scene.guid
    assert reopened.object(obj.guid).worldtransformation.translation_vector.x == pytest.approx(2.0)
    (entry,) = reopened.annotations
    assert isinstance(entry.item, DistanceDimension) and entry.item.distance(reopened) == pytest.approx(3.0)
    latest, base = list_scene_revisions(scene_path)
    assert latest != base and base == "base"
    assert read_scene_document(scene_path, previous=True).object(obj.guid).transformation is None
    assert (item_path.read_bytes(), item_path.stat().st_mtime_ns) == item_before
    assert unrelated.read_text(encoding="utf-8") == "{"


def test_save_edited_mesh_preserves_scene_and_dimension_files(saved_mesh: tuple[Path, Path, Scene]) -> None:
    scene_path, item_path, scene = saved_mesh
    (obj,) = scene.objects
    (entry,) = scene.annotations
    item = obj.item
    assert isinstance(item, Mesh)
    dimension_path = item_path.parent / f"{entry.item_guid}.json"
    before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in (scene_path, dimension_path)}
    item.vertex_attribute(1, "x", 2.5)

    save_scene_document(scene_path, scene)

    reopened = read_scene_document(scene_path)
    restored_mesh = reopened.object(obj.guid).item
    restored_dimension = reopened.annotation(entry.guid).item
    assert reopened.guid == scene.guid
    assert isinstance(restored_mesh, Mesh) and restored_mesh is reopened.item_store[item.guid]
    assert restored_mesh.vertex_coordinates(1) == [2.5, 0.0, 0.0]
    assert isinstance(restored_dimension, DistanceDimension) and restored_dimension is reopened.item_store[entry.item_guid]
    assert restored_dimension.distance(reopened) == pytest.approx(2.5)
    assert {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in before} == before


@pytest.mark.parametrize("change", ["new-item", "scene-write-error", "item-write-error"])
def test_failed_save_keeps_document_intact(saved_mesh: tuple[Path, Path, Scene], change: str) -> None:
    scene_path, _, scene = saved_mesh
    directory = scene_path.parent
    original = {path: path.read_bytes() for path in directory.rglob("*") if path.is_file()}
    (obj,) = scene.objects
    item = obj.item
    assert isinstance(item, Mesh)

    if change == "new-item":
        scene.add(mesh(2.0))
        with pytest.raises(ValueError, match="existing item GUIDs"):
            save_scene_document(scene_path, scene)
    else:
        if change == "scene-write-error":
            obj.transformation = Translation.from_vector([2, 0, 0])
        else:
            item.vertex_attribute(1, "x", 10.0)

        def fail_after_partial_write(data, path):
            path.write_text("{", encoding="utf-8")
            raise OSError("simulated write failure")

        with patch("compas_viewer._scene_document.json_dump", side_effect=fail_after_partial_write), pytest.raises(OSError, match="simulated write failure"):
            save_scene_document(scene_path, scene)

    assert {path: path.read_bytes() for path in directory.rglob("*") if path.is_file()} == original
    assert read_scene_document(scene_path).guid == scene.guid


def test_combined_save_publishes_one_revision_and_can_save_again(saved_mesh: tuple[Path, Path, Scene]) -> None:
    scene_path, _, scene = saved_mesh
    (obj,) = scene.objects
    item = obj.item
    assert isinstance(item, Mesh)
    item.vertex_attribute(1, "x", 2.5)
    obj.transformation = Translation.from_vector([2, 0, 0])
    original = {path: path.read_bytes() for path in scene_path.parent.rglob("*.json")}

    save_scene_document(scene_path, scene)

    reopened = read_scene_document(scene_path)
    reopened_obj = reopened.object(obj.guid)
    reopened_item = reopened_obj.item
    assert reopened.guid == scene.guid
    assert isinstance(reopened_item, Mesh) and reopened_item is reopened.item_store[item.guid]
    assert reopened_item.vertex_coordinates(1) == [2.5, 0.0, 0.0]
    assert reopened_obj.worldtransformation.translation_vector.x == pytest.approx(2.0)
    (entry,) = reopened.annotations
    assert isinstance(entry.item, DistanceDimension) and entry.item.distance(reopened) == pytest.approx(4.5)
    assert {path: path.read_bytes() for path in original} == original
    first_revision = {path: path.read_bytes() for path in (scene_path.parent / ".revisions").rglob("*.json")}
    assert {path.name for path in first_revision} == {scene_path.name, f"{item.guid}.json", "previous.json"}
    base = read_scene_document(scene_path, previous=True)
    base_object = base.object(obj.guid)
    assert base_object.item is base.item_store[item.guid] and isinstance(base_object.item, Mesh)
    assert base_object.item.vertex_coordinates(1) == [1.0, 0.0, 0.0]
    assert base_object.transformation is None

    reopened_item.vertex_attribute(1, "x", 3.5)
    save_scene_document(scene_path, reopened)

    updated = read_scene_document(scene_path)
    assert updated.object(obj.guid).worldtransformation.translation_vector.x == pytest.approx(2.0)
    (updated_entry,) = updated.annotations
    assert isinstance(updated_entry.item, DistanceDimension) and updated_entry.item.distance(updated) == pytest.approx(5.5)
    assert {path: path.read_bytes() for path in first_revision} == first_revision
    before_open = {path: path.read_bytes() for path in scene_path.parent.rglob("*.json")}
    older = read_scene_document(scene_path, previous=True)
    older_object = older.object(obj.guid)
    older_mesh = older_object.item
    older_dimension = older.annotation(entry.guid).item
    assert older.guid == scene.guid
    assert isinstance(older_mesh, Mesh) and older_mesh is older.item_store[item.guid]
    assert older_mesh.vertex_coordinates(1) == [2.5, 0.0, 0.0]
    assert older_object.worldtransformation.translation_vector.x == pytest.approx(2.0)
    assert isinstance(older_dimension, DistanceDimension) and older_dimension is older.item_store[entry.item_guid]
    assert older_dimension.distance(older) == pytest.approx(4.5)
    latest = read_scene_document(scene_path)
    (latest_entry,) = latest.annotations
    assert isinstance(latest_entry.item, DistanceDimension) and latest_entry.item.distance(latest) == pytest.approx(5.5)
    assert {path: path.read_bytes() for path in scene_path.parent.rglob("*.json")} == before_open


def test_flat_document_has_no_previous_revision(saved_mesh: tuple[Path, Path, Scene]) -> None:
    scene_path, _, _ = saved_mesh
    with pytest.raises(ValueError, match="no recorded previous revision"):
        read_scene_document(scene_path, previous=True)


def test_restore_older_revision_keeps_the_full_history(saved_mesh: tuple[Path, Path, Scene]) -> None:
    scene_path, _, scene = saved_mesh
    document = scene_path.parent
    (obj,) = scene.objects
    (annotation,) = scene.annotations
    item = obj.item
    assert isinstance(item, Mesh)
    expected = {"base": (1.0, 0.0)}
    for vertex, translation in [(2.0, 0.5), (3.0, 1.0), (4.0, 1.5)]:
        item.vertex_attribute(1, "x", vertex)
        obj.transformation = Translation.from_vector([translation, 0, 0])
        save_scene_document(scene_path, scene)
        expected[list_scene_revisions(scene_path)[0]] = (vertex, translation)

    with patch("compas_viewer._scene_document.json_load", side_effect=AssertionError("Listing read Scene data")):
        history = list_scene_revisions(scene_path)
    assert history == tuple(reversed(expected))
    selected = history[-2]
    current = document / "current.json"
    original = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in document.rglob("*.json") if path != current}

    restored = restore_scene_revision(scene_path, selected)

    latest, *earlier = list_scene_revisions(scene_path)
    assert tuple(earlier) == history
    expected[latest] = expected[selected]

    def check_history(revisions: tuple[str, ...]) -> None:
        for revision in revisions:
            opened, is_latest = read_scene_revision(scene_path, revision)
            vertex, translation = expected[revision]
            assert is_latest is (revision == revisions[0])
            assert opened.guid == scene.guid
            opened_obj = opened.object(obj.guid)
            opened_mesh = opened_obj.item
            opened_dimension = opened.annotation(annotation.guid).item
            assert isinstance(opened_mesh, Mesh) and opened_mesh is opened.item_store[item.guid]
            assert opened_mesh.vertex_coordinates(1) == [vertex, 0.0, 0.0]
            assert opened_obj.worldtransformation.translation_vector.x == pytest.approx(translation)
            assert isinstance(opened_dimension, DistanceDimension) and opened_dimension is opened.item_store[annotation.item_guid]
            assert opened_dimension.distance(opened) == pytest.approx(vertex + translation)

    restored_history = (latest, *earlier)
    check_history(restored_history)
    assert {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in original} == original
    added = set(document.rglob("*.json")) - original.keys() - {current}
    assert [path.name for path in added] == ["previous.json"]

    all_saved_files = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in document.rglob("*.json") if path != current}
    restored_mesh = restored.object(obj.guid).item
    assert isinstance(restored_mesh, Mesh)
    restored_mesh.vertex_attribute(1, "x", 2.75)
    save_scene_document(scene_path, restored)

    edited_history = list_scene_revisions(scene_path)
    assert edited_history[1:] == restored_history
    expected[edited_history[0]] = (2.75, expected[selected][1])
    check_history(edited_history)
    assert {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in all_saved_files} == all_saved_files
    edited_files = set(document.rglob("*.json")) - all_saved_files.keys() - {current}
    assert {path.name for path in edited_files} == {"previous.json", f"{item.guid}.json"}


@pytest.mark.parametrize("indexed_predecessor", [False, True])
def test_restore_previous_creates_latest_and_retains_the_displaced_revision(saved_mesh: tuple[Path, Path, Scene], indexed_predecessor: bool) -> None:
    scene_path, _, scene = saved_mesh
    document = scene_path.parent
    (obj,) = scene.objects
    (annotation,) = scene.annotations
    item = obj.item
    assert isinstance(item, Mesh)
    item.vertex_attribute(1, "x", 2.5)
    obj.transformation = Translation.from_vector([2.0, 0, 0])
    save_scene_document(scene_path, scene)
    if indexed_predecessor:
        item.vertex_attribute(1, "x", 3.5)
        obj.transformation = Translation.from_vector([3.0, 0, 0])
        save_scene_document(scene_path, scene)

    current_path = document / "current.json"
    current = json_load(current_path)
    before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in document.rglob("*.json") if path != current_path}
    restored = restore_previous_scene_document(scene_path)

    def check(candidate: Scene, vertex_x: float, translation_x: float) -> None:
        assert candidate.guid == scene.guid
        candidate_obj = candidate.object(obj.guid)
        candidate_mesh = candidate_obj.item
        candidate_dimension = candidate.annotation(annotation.guid).item
        assert isinstance(candidate_mesh, Mesh) and candidate_mesh is candidate.item_store[item.guid]
        assert candidate_mesh.vertex_coordinates(1) == [vertex_x, 0.0, 0.0]
        assert candidate_obj.worldtransformation.translation_vector.x == pytest.approx(translation_x)
        assert isinstance(candidate_dimension, DistanceDimension) and candidate_dimension is candidate.item_store[annotation.item_guid]
        assert isinstance(candidate_dimension.end, ComponentAnchor) and candidate_dimension.end.object_guid == obj.guid
        assert candidate_dimension.distance(candidate) == pytest.approx(vertex_x + translation_x)

    expected_old = (2.5, 2.0) if indexed_predecessor else (1.0, 0.0)
    expected_displaced = (3.5, 3.0) if indexed_predecessor else (2.5, 2.0)
    check(restored, *expected_old)
    check(read_scene_document(scene_path), *expected_old)
    check(read_scene_document(scene_path, previous=True), *expected_displaced)
    assert {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in before} == before
    updated = json_load(current_path)
    assert updated["previous.json"] != current["previous.json"]
    saved_predecessor = document / ".revisions" / updated["previous.json"] / "previous.json"
    assert set(document.rglob("*.json")) - before.keys() == {current_path, saved_predecessor}
    assert json_load(saved_predecessor) == current


def test_failed_restore_keeps_both_revisions(saved_mesh: tuple[Path, Path, Scene]) -> None:
    scene_path, _, scene = saved_mesh
    (obj,) = scene.objects
    item = obj.item
    assert isinstance(item, Mesh)
    item.vertex_attribute(1, "x", 2.5)
    obj.transformation = Translation.from_vector([2.0, 0, 0])
    save_scene_document(scene_path, scene)
    before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in scene_path.parent.rglob("*.json")}

    with patch.object(Path, "replace", side_effect=OSError("simulated restore publication failure")), pytest.raises(OSError, match="simulated restore publication failure"):
        restore_previous_scene_document(scene_path)

    assert {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in scene_path.parent.rglob("*.json")} == before
    for previous, expected_distance in [(False, 4.5), (True, 1.0)]:
        reopened = read_scene_document(scene_path, previous=previous)
        (entry,) = reopened.annotations
        assert isinstance(entry.item, DistanceDimension) and entry.item.distance(reopened) == pytest.approx(expected_distance)


@pytest.mark.parametrize("multiple_revisions", [False, True])
def test_open_previous_in_document_with_legacy_revision_index(saved_mesh: tuple[Path, Path, Scene], multiple_revisions: bool) -> None:
    scene_path, _, scene = saved_mesh
    (obj,) = scene.objects
    item = obj.item
    assert isinstance(item, Mesh)
    item.vertex_attribute(1, "x", 2.5)
    obj.transformation = Translation.from_vector([2, 0, 0])
    save_scene_document(scene_path, scene)
    if multiple_revisions:
        item.vertex_attribute(1, "x", 3.5)
        save_scene_document(scene_path, scene)
    current = scene_path.parent / "current.json"
    legacy = json_load(current)
    legacy.pop("previous.json")
    json_dump(legacy, current)
    for previous in (scene_path.parent / ".revisions").rglob("previous.json"):
        previous.unlink()

    if multiple_revisions:
        assert list_scene_revisions(scene_path) == ("legacy",)
        with pytest.raises(ValueError, match="no recorded previous revision"):
            read_scene_document(scene_path, previous=True)
    else:
        assert list_scene_revisions(scene_path) == ("legacy", "base")
        base = read_scene_document(scene_path, previous=True)
        (entry,) = base.annotations
        assert isinstance(entry.item, DistanceDimension) and entry.item.distance(base) == pytest.approx(1.0)

    latest = read_scene_document(scene_path)
    (entry,) = latest.annotations
    assert isinstance(entry.item, DistanceDimension) and entry.item.distance(latest) == pytest.approx(5.5 if multiple_revisions else 4.5)
    restore_scene_revision(scene_path, "legacy")
    assert list_scene_revisions(scene_path)[1:] == (("legacy",) if multiple_revisions else ("legacy", "base"))


@pytest.mark.parametrize("has_revision", [False, True])
@pytest.mark.parametrize("failure", ["staging", "publish"])
def test_failed_combined_save_preserves_previous_revision(saved_mesh: tuple[Path, Path, Scene], has_revision: bool, failure: str) -> None:
    scene_path, _, scene = saved_mesh
    document = scene_path.parent
    (obj,) = scene.objects
    item = obj.item
    assert isinstance(item, Mesh)
    if has_revision:
        item.vertex_attribute(1, "x", 2.0)
        obj.transformation = Translation.from_vector([1, 0, 0])
        save_scene_document(scene_path, scene)

    original = {path: (path.read_bytes(), path.stat().st_mtime_ns) if path.is_file() else None for path in document.rglob("*")}
    item.vertex_attribute(1, "x", 10.0)
    obj.transformation = Translation.from_vector([4, 0, 0])

    def assert_previous_loads() -> None:
        previous = read_scene_document(scene_path)
        previous_obj = previous.object(obj.guid)
        previous_item = previous_obj.item
        assert isinstance(previous_item, Mesh)
        assert previous_item.vertex_coordinates(1)[0] == pytest.approx(2.0 if has_revision else 1.0)
        assert previous_obj.worldtransformation.translation_vector.x == pytest.approx(1.0 if has_revision else 0.0)
        (entry,) = previous.annotations
        assert isinstance(entry.item, DistanceDimension) and entry.item.distance(previous) == pytest.approx(3.0 if has_revision else 1.0)

    replace = Path.replace

    def fail_publish(path: Path, target: Path) -> Path:
        if target == document / "current.json":
            assert_previous_loads()
            raise OSError("simulated publish failure")
        return replace(path, target)

    def fail_staging(data, path: Path) -> None:
        if path.name == scene_path.name:
            assert_previous_loads()
            path.write_text("{", encoding="utf-8")
            raise OSError("simulated staging failure")
        json_dump(data, path)

    with pytest.raises(OSError, match=f"simulated {failure} failure"):
        if failure == "publish":
            with patch.object(Path, "replace", fail_publish):
                save_scene_document(scene_path, scene)
        else:
            with patch("compas_viewer._scene_document.json_dump", side_effect=fail_staging):
                save_scene_document(scene_path, scene)

    assert_previous_loads()
    assert {path: (path.read_bytes(), path.stat().st_mtime_ns) if path.is_file() else None for path in document.rglob("*")} == original


def test_save_rejects_missing_item_needed_by_the_next_open(tmp_path: Path) -> None:
    scene = Scene()
    obj = scene.add(mesh(1.0), show=False)
    scene_path = tmp_path / "scene.json"
    json_dump(scene, scene_path)
    original = scene_path.read_bytes()
    loaded = read_scene_document(scene_path)
    loaded.object(obj.guid).show = True

    with pytest.raises(ValueError, match=str(obj.guid)):
        save_scene_document(scene_path, loaded)

    assert scene_path.read_bytes() == original
