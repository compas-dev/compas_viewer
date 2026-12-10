from math import cos
from math import radians
from math import sin
from random import Random

from compas.colors import Color
from compas.geometry import Point
from compas.geometry import Vector
from compas_viewer import Viewer

viewer = Viewer(_standalone_viewport=True)
rng = Random(42)

for i in range(0, 360, 20):
    for j in range(0, 180, 10):
        position = Point(
            sin(radians(i)) * sin(radians(j)),
            cos(radians(i)) * sin(radians(j)),
            cos(radians(j)),
        )
        vector = Vector(sin(radians(i)), cos(radians(i)), cos(radians(j)))
        viewer.scene.add(vector, anchor=position, linecolor=Color(rng.random(), rng.random(), rng.random()))

viewer.show()
