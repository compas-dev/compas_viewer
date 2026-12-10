import numpy as np
import pytest
from unittest.mock import call
from unittest.mock import Mock

from compas.colors import Color
from compas.datastructures import Graph
from compas.datastructures import Mesh
from compas_viewer import gl
from compas_viewer.scene import ViewerScene
from compas_viewer.scene import buffermanager
from compas_viewer.scene.buffermanager import BufferManager


class BufferedObject:
    def __init__(self, positions, elements, buffer_type="_points_data", object_opacity=1.0, colors=None):
        if colors is None:
            colors = np.ones((np.asarray(positions).size // 3, 4), dtype=np.float32)
        self._points_data = None
        self._lines_data = None
        self._frontfaces_data = None
        self._backfaces_data = None
        setattr(self, buffer_type, (positions, colors, elements))
        self.transformation = None
        self.show = True
        self.show_points = True
        self.show_lines = False
        self.show_faces = False
        self.is_selected = False
        self.opacity = object_opacity
        self.pointsize = 1.0
        self.linewidth = 1.0


def test_texture_buffer_updates_and_deletes_its_owned_storage(monkeypatch):
    opengl = Mock()
    opengl.glGenTextures.return_value = 11
    opengl.glGenBuffers.return_value = 21
    opengl.glGetTexLevelParameteriv.return_value = 22
    monkeypatch.setattr(gl, "GL", opengl)
    data = np.zeros(8, dtype=np.float32)
    updated = np.ones(4, dtype=np.float32)

    texture, buffer = gl.make_texture_buffer(data)
    gl.update_texture_buffer(updated, buffer, offset=16)
    gl.delete_texture_buffer(texture, buffer)

    assert opengl.glBindTexture.call_args_list == [call(opengl.GL_TEXTURE_BUFFER, 11)]
    assert opengl.glBindBuffer.call_args_list == [call(opengl.GL_TEXTURE_BUFFER, 21), call(opengl.GL_TEXTURE_BUFFER, 21), call(opengl.GL_TEXTURE_BUFFER, 0)]
    assert opengl.glBufferSubData.call_args.args[:3] == (opengl.GL_TEXTURE_BUFFER, 16, 16)
    assert opengl.glBufferSubData.call_args.args[3] is updated
    opengl.glGetTexLevelParameteriv.assert_not_called()
    opengl.glDeleteTextures.assert_called_once_with(1, [11])
    opengl.glDeleteBuffers.assert_called_once_with(1, [21])


def test_texture_buffer_failure_releases_texture_and_storage(monkeypatch):
    opengl = Mock()
    opengl.glGenTextures.return_value = 11
    opengl.glGenBuffers.return_value = 21
    opengl.glTexBuffer.side_effect = RuntimeError("attach failed")
    monkeypatch.setattr(gl, "GL", opengl)

    with pytest.raises(RuntimeError, match="attach failed"):
        gl.make_texture_buffer(np.zeros(4, dtype=np.float32))

    opengl.glDeleteTextures.assert_called_once_with(1, [11])
    opengl.glDeleteBuffers.assert_called_once_with(1, [21])


def test_buffer_replacement_releases_partial_allocations_and_keeps_cpu_data(monkeypatch):
    manager = BufferManager()
    drawing = BufferedObject([[0, 0, 0]], [0])
    manager.add_object(drawing)
    make_texture = Mock(side_effect=[(11, 31), (12, 32), (13, 33), RuntimeError("allocation failed")])
    delete_texture = Mock()
    delete_buffer = Mock()
    monkeypatch.setattr(buffermanager, "make_texture_buffer", make_texture)
    monkeypatch.setattr(buffermanager, "delete_texture_buffer", delete_texture)
    monkeypatch.setattr(buffermanager, "make_vertex_buffer", Mock(side_effect=[21, 22, 23]))
    monkeypatch.setattr(buffermanager, "make_index_buffer", Mock(return_value=24))
    monkeypatch.setattr(buffermanager.GL, "glDeleteBuffers", delete_buffer)
    manager.create_buffers()

    with pytest.raises(RuntimeError, match="allocation failed"):
        manager.create_buffers()

    assert delete_texture.call_args_list == [call(11, 31), call(12, 32), call(13, 33)]
    delete_buffer.assert_called_once_with(4, [21, 22, 23, 24])
    assert drawing in manager.objects
    np.testing.assert_array_equal(manager.elements["_points_data"], [0])
    manager.clear()
    manager.clear()
    assert delete_texture.call_count == 3
    assert delete_buffer.call_count == 1


def test_buffer_manager_counts_vertices_in_flat_position_arrays():
    manager = BufferManager()
    first = BufferedObject([0, 0, 0, 1, 0, 0], [0, 1])
    second = BufferedObject([[0, 1, 0], [1, 1, 0], [2, 1, 0]], [0, 2])

    manager.add_object(first)
    manager.add_object(second)

    np.testing.assert_array_equal(manager.object_indices["_points_data"], [0, 0, 1, 1, 1])
    np.testing.assert_array_equal(manager.elements["_points_data"], [0, 1, 2, 4])
    assert manager.positions["_points_data"].size == 15


def test_buffer_manager_offsets_indexed_triangles_without_expanding_vertices():
    manager = BufferManager()
    first = BufferedObject([[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 1, 2]], "_frontfaces_data")
    second = BufferedObject([[0, 0, 1], [1, 0, 1], [0, 1, 1]], [[0, 2, 1]], "_frontfaces_data")

    manager.add_object(first)
    manager.add_object(second)

    np.testing.assert_array_equal(manager.elements["_frontfaces_data"], [0, 1, 2, 3, 5, 4])
    np.testing.assert_array_equal(manager.object_indices["_frontfaces_data"], [0, 0, 0, 1, 1, 1])
    assert manager.positions["_frontfaces_data"].size == 18


@pytest.mark.parametrize("face_type", ["_frontfaces_data", "_backfaces_data"])
def test_smooth_face_normals_align_with_flat_geometry_and_are_released(monkeypatch, face_type):
    manager = BufferManager()
    positions = [[0, 0, 0], [1, 0, 0], [0, 1, 0]]
    flat_before = BufferedObject(positions, [[0, 1, 2]], face_type)
    smooth = BufferedObject(positions, [[0, 1, 2]], face_type)
    flat_after = BufferedObject(positions, [[0, 1, 2]], face_type)
    normals = [[0, 0, 1], [1, 0, 1], [0, 1, 1]]
    setattr(smooth, face_type.removesuffix("_data") + "_normals", normals)
    make_vertex = Mock(side_effect=[21, 22, 23, 24])
    delete_buffers = Mock()
    monkeypatch.setattr(buffermanager, "make_texture_buffer", Mock(side_effect=[(11, 31), (12, 32)]))
    monkeypatch.setattr(buffermanager, "make_vertex_buffer", make_vertex)
    monkeypatch.setattr(buffermanager, "make_index_buffer", Mock(side_effect=[25, 26]))
    monkeypatch.setattr(buffermanager, "delete_texture_buffer", Mock())
    monkeypatch.setattr(buffermanager.GL, "glDeleteBuffers", delete_buffers)

    manager.add_object(flat_before)
    assert manager.face_normals == {}
    manager.add_object(smooth)
    manager.add_object(flat_after)
    manager.create_buffers()

    uploaded = make_vertex.call_args.args[0]
    np.testing.assert_array_equal(uploaded.reshape(-1, 3), [[0, 0, 0]] * 3 + normals + [[0, 0, 0]] * 3)
    assert manager.buffer_ids[face_type]["normals"] == 24
    manager.clear()
    delete_buffers.assert_called_once_with(6, [21, 22, 23, 24, 25, 26])
    assert manager.face_normals == {}


def test_buffer_manager_partitions_complete_triangles_and_preserves_offsets():
    manager = BufferManager()
    colors = np.ones((4, 4), dtype=np.float32)
    colors[0, 3] = 0.5
    first = BufferedObject(
        [[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0]],
        [[0, 1, 2], [1, 3, 2]],
        "_frontfaces_data",
        colors=colors,
    )
    second = BufferedObject([[0, 0, 1], [1, 0, 1], [0, 1, 1]], [[0, 2, 1]], "_frontfaces_data")

    manager.add_object(first)
    manager.add_object(second)

    np.testing.assert_array_equal(manager.elements["_frontfaces_data"], [1, 3, 2, 4, 6, 5])
    np.testing.assert_array_equal(manager.elements["_frontfaces_data_transparent"], [0, 1, 2])


def test_buffer_manager_makes_complete_triangles_transparent_with_object_opacity():
    manager = BufferManager()
    obj = BufferedObject(
        [[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0]],
        [[0, 1, 2], [1, 3, 2]],
        "_frontfaces_data",
        object_opacity=0.5,
    )

    manager.add_object(obj)

    assert manager.elements["_frontfaces_data"].size == 0
    np.testing.assert_array_equal(manager.elements["_frontfaces_data_transparent"], [0, 1, 2, 1, 3, 2])


def test_mesh_and_graph_helpers_satisfy_generic_buffer_contract():
    scene = ViewerScene()
    mesh = Mesh.from_vertices_and_faces([[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 1, 2]])
    graph = Graph()
    graph.add_node(0, x=0, y=0, z=1)
    graph.add_node(1, x=1, y=0, z=1)
    graph.add_edge(0, 1)
    mesh_object = scene.add(
        mesh,
        show_points=True,
        show_lines=False,
        show_faces=True,
        pointcolor=Color.red(),
        linecolor=Color.green(),
        facecolor=Color.blue(),
        pointsize=7,
        linewidth=3,
    )
    graph_object = scene.add(
        graph,
        show_points=False,
        show_lines=True,
        pointcolor=Color.yellow(),
        linecolor=Color.cyan(),
        pointsize=9,
        linewidth=5,
    )
    mesh_render = scene.render_object(mesh_object)
    graph_render = scene.render_object(graph_object)
    mesh_render.refresh_data()
    graph_render.refresh_data()
    manager = BufferManager()

    manager.add_object(mesh_render)
    manager.add_object(graph_render)

    assert manager.settings[0][0] == [True, True, False, True]
    assert manager.settings[0][2][2:] == [7, 3]
    assert manager.settings[1][0] == [True, False, True, False]
    assert manager.settings[1][2][2:] == [9, 5]
    np.testing.assert_array_equal(manager.elements["_points_data"], [0, 1, 2, 3, 4])
    np.testing.assert_array_equal(manager.elements["_lines_data"], [0, 1, 2, 3, 4, 5, 6, 7])
    np.testing.assert_allclose(manager.colors["_points_data"][:4], Color.red().rgba)
    np.testing.assert_allclose(manager.colors["_points_data"][-4:], Color.yellow().rgba)
    np.testing.assert_allclose(manager.colors["_lines_data"][:4], Color.green().rgba)
    np.testing.assert_allclose(manager.colors["_lines_data"][-4:], Color.cyan().rgba)


def test_measurement_footprints_include_all_mesh_vertices_and_no_graph_nodes():
    scene = ViewerScene()
    mesh = Mesh.from_vertices_and_faces(
        [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]],
        [[0, 1, 2, 3]],
    )
    graph = Graph()
    graph.add_node(0, x=0, y=0, z=1)
    graph.add_node(1, x=1, y=0, z=1)
    graph.add_edge(0, 1)
    mesh_object = scene.add(mesh, show_points=False, show_lines=True, show_faces=False)
    mesh_object.show_vertices = [0]
    graph_object = scene.add(graph, show_points=True, show_lines=True)
    mesh_render = scene.render_object(mesh_object)
    graph_render = scene.render_object(graph_object)
    mesh_render.refresh_data()
    graph_render.refresh_data()
    manager = BufferManager()

    manager.add_object(mesh_render)
    manager.add_object(graph_render)

    np.testing.assert_array_equal(manager.measurement_point_elements, [0, 1, 2, 3])
    assert manager.settings[0][0] == [True, True, True, False]
    assert manager.settings[1][0] == [True, True, True, False]


def test_measurement_footprints_do_not_make_a_mesh_without_visible_primitives_discoverable():
    scene = ViewerScene()
    mesh = Mesh.from_vertices_and_faces([[0, 0, 0]], [])
    mesh_object = scene.add(mesh, show_points=False, show_lines=False, show_faces=True)
    mesh_render = scene.render_object(mesh_object)
    mesh_render.refresh_data()
    manager = BufferManager()

    manager.add_object(mesh_render)

    np.testing.assert_array_equal(manager.measurement_point_elements, [0])
    assert manager.settings[0][0] == [True, False, False, False]


def test_measurement_footprints_use_the_mesh_only_index_buffer():
    manager = BufferManager()
    manager.measurement_point_elements = np.array([1, 3], dtype=np.int32)
    manager.buffer_ids["_points_data"] = {
        "positions": 10,
        "colors": 11,
        "object_indices": 12,
        "elements": 13,
        "measurement_elements": 14,
    }
    shader = Mock()

    manager._draw_measurement_points(shader, faces_visible=False)

    shader.uniform1i.assert_any_call("element_type", 3)
    shader.uniform1i.assert_any_call("measurement_faces_visible", False)
    shader.draw_points.assert_called_once_with(elements=14, n=2)
