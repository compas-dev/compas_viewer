from typing import TYPE_CHECKING
from typing import Any
from typing import cast

from compas.colors import Color
from compas.colors import ColorDict
from compas.geometry import centroid_points
from compas.geometry import is_coplanar
from compas.itertools import pairwise

from .sceneobject import ShaderDataType
from .sceneobject import ViewerSceneObject

if TYPE_CHECKING:
    from compas.scene import MeshObject as CoreMeshObject


ColorDictValueType = dict[Any, Color] | Color | None


class MeshObject(ViewerSceneObject):
    """Viewer scene object for displaying COMPAS Mesh geometry.

    Parameters
    ----------
    mesh
        A COMPAS mesh.
    vertexcolor
        The vertex color. Defaults to the value of `pointcolor` in `viewer.config`.
    edgecolor
        The edge color. Defaults to the value of `linecolor` in `viewer.config`.
    facecolor
        The face color. Defaults to the value of `surfacecolor` in `viewer.config`.
    hide_coplanaredges
        True to hide the coplanar edges. Defaults to the value of `hide_coplanaredges` in `viewer.config`.
    use_vertexcolors
        True to use vertex color. Defaults to the value of `use_vertexcolors` in `viewer.config`.
    **kwargs
        Additional options for [ViewerSceneObject][compas_viewer.scene.ViewerSceneObject]
        and `compas.scene.MeshObject`.

    See Also
    --------
    `compas.datastructures.Mesh`

    """

    sceneobject: "CoreMeshObject"

    @property
    def pointcolor(self) -> ColorDict:
        """Colors defined on the stable scene object for mesh vertices."""
        return cast(ColorDict, self.sceneobject.vertexcolor)

    @pointcolor.setter
    def pointcolor(self, color: Color) -> None:
        self.sceneobject.vertexcolor = color

    @property
    def linecolor(self) -> ColorDict:
        """Colors defined on the stable scene object for mesh edges."""
        return cast(ColorDict, self.sceneobject.edgecolor)

    @linecolor.setter
    def linecolor(self, color: Color) -> None:
        self.sceneobject.edgecolor = color

    @property
    def show_points(self) -> bool:
        """Whether the mesh vertex channel is visible."""
        return bool(self.sceneobject.show_vertices)

    @show_points.setter
    def show_points(self, show: bool) -> None:
        self.sceneobject.show_vertices = show

    @property
    def show_lines(self) -> bool:
        """Whether the mesh edge channel is visible."""
        return bool(self.sceneobject.show_edges)

    @show_lines.setter
    def show_lines(self, show: bool) -> None:
        self.sceneobject.show_edges = show

    @property
    def show_faces(self) -> bool:
        """Whether the mesh face channel is visible."""
        return bool(self.sceneobject.show_faces)

    @show_faces.setter
    def show_faces(self, show: bool) -> None:
        self.sceneobject.show_faces = show

    @property
    def pointsize(self) -> float:
        """Size configured on the stable scene object for mesh vertices."""
        return self.sceneobject.vertexsize

    @pointsize.setter
    def pointsize(self, size: float) -> None:
        self.sceneobject.vertexsize = size

    @property
    def linewidth(self) -> float:
        """Width configured on the stable scene object for mesh edges."""
        return self.sceneobject.edgewidth

    @linewidth.setter
    def linewidth(self, size: float) -> None:
        self.sceneobject.edgewidth = size

    def _read_points_data(self) -> ShaderDataType:
        sceneobject = self.sceneobject
        mesh = sceneobject.mesh
        positions = []
        colors = []
        elements = []
        i = 0

        vertexcolors = self.pointcolor
        for vertex in mesh.vertices():
            positions.append(mesh.vertex_coordinates(vertex))
            colors.append(vertexcolors[vertex])
            elements.append([i])
            i += 1
        return positions, colors, elements

    def _read_lines_data(self, vertex_keys: list[int] | None = None) -> ShaderDataType:
        sceneobject = self.sceneobject
        mesh = sceneobject.mesh
        positions = []
        colors = []
        elements = []
        i = 0

        edgecolors = self.linecolor
        for u, v in mesh.edges():
            color = edgecolors[(u, v)]
            if sceneobject.hide_coplanaredges:
                # hide the edge if neighbor faces are coplanar
                fkeys = mesh.edge_faces((u, v))
                if not mesh.is_edge_on_boundary((u, v)):
                    fkey1, fkey2 = fkeys
                    if fkey1 is None or fkey2 is None:
                        continue
                    ps = [
                        mesh.face_center(fkey1),
                        mesh.face_center(fkey2),
                        *mesh.edge_coordinates((u, v)),
                    ]
                    if is_coplanar(ps, tol=1e-5):
                        continue
            positions.append(mesh.vertex_coordinates(u))
            positions.append(mesh.vertex_coordinates(v))
            if vertex_keys is not None:
                vertex_keys.extend((u, v))
            colors.append(color)
            colors.append(color)
            elements.append([i + 0, i + 1])
            i += 2
        return positions, colors, elements

    def _read_frontfaces_data(self, vertex_keys: list[int] | None = None) -> ShaderDataType:
        return self._read_faces_data(reverse=False, vertex_keys=vertex_keys)

    def _read_backfaces_data(self, vertex_keys: list[int] | None = None) -> ShaderDataType:
        return self._read_faces_data(reverse=True, vertex_keys=vertex_keys)

    def _read_faces_data(self, *, reverse: bool, vertex_keys: list[int] | None) -> ShaderDataType:
        sceneobject = self.sceneobject
        mesh = sceneobject.mesh
        positions = []
        colors = []
        elements = []

        vertexcolors = self.pointcolor
        facecolors = cast(ColorDict, sceneobject.facecolor)
        for face in mesh.faces():
            vertices = mesh.face_vertices(face)
            if reverse:
                vertices = vertices[::-1]
            points = [mesh.vertex_coordinates(vertex) for vertex in vertices]
            if len(vertices) == 3:
                triangles = [tuple(points)]
                rows = vertices
            elif len(vertices) == 4:
                a, b, c, d = points
                triangles = [(a, b, c), (a, c, d)]
                u, v, w, x = vertices
                rows = [u, v, w, u, w, x]
            else:
                center = centroid_points(points)
                triangles = [(a, b, center) for a, b in pairwise(points + points[:1])]
                rows = vertices[:3] * len(triangles)

            if vertex_keys is not None:
                vertex_keys.extend(rows)
            colors.extend([vertexcolors[key] for key in rows] if sceneobject.use_vertexcolors else [facecolors[face]] * len(rows))
            for triangle in triangles:
                i = len(positions)
                positions.extend(triangle)
                elements.append([i, i + 1, i + 2])

        return positions, colors, elements

    def draw_vertices(self) -> list[object]:
        return []

    def draw_edges(self) -> list[object]:
        return []

    def draw_faces(self) -> list[object]:
        return []
