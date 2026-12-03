from random import Random

from compas.geometry import Box
from compas.geometry import Frame
from compas.geometry import Line
from compas_viewer import Viewer

rng = Random(42)

viewer = Viewer(_standalone_viewport=True)

box_group = viewer.scene.add_group("Boxes")
for i in range(5):
    for j in range(5):
        box = Box(0.5, 0.5, 0.5, Frame([i, j, 0], [1, 0, 0], [0, 1, 0]))
        viewer.scene.add(box, parent=box_group)

line_group = viewer.scene.add_group("Lines")
for _ in range(50):
    start = [rng.random() * 5 for _ in range(3)]
    end = [rng.random() * 5 for _ in range(3)]
    viewer.scene.add(Line(start, end), parent=line_group)

viewer.show()
