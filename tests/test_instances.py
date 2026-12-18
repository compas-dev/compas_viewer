import numpy as np

from compas.geometry import Box
from compas_viewer.scene import Instances


def _instances(count: int = 4) -> Instances:
    matrices = np.tile(np.eye(4, dtype=np.float32), (count, 1, 1))
    matrices[:, 0, 3] = np.arange(count)
    return Instances(Box(1), matrices, colors=[(0.5, 0.25, 0.0)] * count, name="bricks")


def test_copy_keeps_arrays_and_identity():
    instances = _instances()
    copied = instances.copy(copy_guid=True)
    assert copied.guid == instances.guid and copied.name == "bricks"
    for name in ("transformations", "colors", "visible"):
        original, duplicate = getattr(instances, name), getattr(copied, name)
        assert duplicate.dtype == np.float32 and np.array_equal(original, duplicate)
        assert not np.shares_memory(original, duplicate)
    assert instances.copy().guid != instances.guid


def test_data_round_trip():
    instances = _instances()
    restored = Instances.__from_data__(instances.__data__)
    assert np.array_equal(restored.transformations, instances.transformations)
    assert np.array_equal(restored.colors, instances.colors)
    assert len(restored.triangles) == 36


def test_update_reports_rows_to_listeners():
    instances = _instances()
    calls = []

    class Listener:
        def _instances_changed(self, item, rows):
            calls.append((item, rows))

    listener = Listener()
    instances._listen(listener)
    instances.update(slice(1, 3))
    assert calls == [(instances, slice(1, 3))]
