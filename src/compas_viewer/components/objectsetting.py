from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import cast

from PySide6.QtWidgets import QApplication
from PySide6.QtWidgets import QDialog
from PySide6.QtWidgets import QDialogButtonBox
from PySide6.QtWidgets import QLabel
from PySide6.QtWidgets import QPlainTextEdit
from PySide6.QtWidgets import QPushButton
from PySide6.QtWidgets import QVBoxLayout

from compas.colors import Color
from compas.colors import ColorDict
from compas.geometry import Box
from compas.geometry import Brep
from compas.geometry import Capsule
from compas.geometry import Cone
from compas.geometry import Curve
from compas.geometry import Cylinder
from compas.geometry import Frame
from compas.geometry import Line
from compas.geometry import Point
from compas.geometry import Pointcloud
from compas.geometry import Polyline
from compas.geometry import Sphere
from compas.geometry import Surface
from compas.geometry import Torus
from compas.geometry import Vector
from compas.scene import FrameObject
from compas.scene import GeometryObject
from compas.scene import SceneItemNotBoundError
from compas.scene import SceneObject
from compas.scene import ShapeObject
from compas.scene import SurfaceObject
from compas_viewer.forms import scene_editable_attributes
from compas_viewer.renderer._drawing import _PARAMETRIC_SURFACES
from compas_viewer.renderer._viewport import SceneDisplay
from compas_viewer.scene.parameters import inspect_object_parameters

from .booleantoggle import BooleanToggle
from .colorpicker import ColorPicker
from .component import Component
from .container import Container
from .numberedit import NumberEdit
from .textedit import TextEdit

if TYPE_CHECKING:
    from compas_viewer.renderer import Renderer
    from compas_viewer.scene import ViewerScene

_BUFFER_SETTING_ATTRIBUTES = {
    "show",
    "show_points",
    "show_lines",
    "show_surfaces",
    "show_vertices",
    "show_edges",
    "show_nodes",
    "show_faces",
    "opacity",
    "pointsize",
    "vertexsize",
    "nodesize",
    "linewidth",
    "edgewidth",
}


@dataclass(slots=True)
class _EditableAttributeBinding:
    """Bind a control to one contextual stable scene-object attribute."""

    sceneobject: SceneObject
    name: str
    update: Callable[[SceneObject, object], None] | None
    refresh: Callable[[SceneObject, str], None] | None = None
    viewport_state: object | None = None

    @property
    def owner(self) -> object:
        return self.sceneobject if self.viewport_state is None else self.viewport_state

    @property
    def value(self) -> object:
        """Return the current attribute value."""
        return getattr(self.owner, self.name)

    @value.setter
    def value(self, value: object) -> None:
        """Update the attribute and restore its prior value on failure."""
        previous = _snapshot_value(self.value)
        if self.integer_only and isinstance(value, float):
            if not value.is_integer():
                raise ValueError(f"Editable integer attribute {self.name} requires a whole number.")
            value = int(value)
        try:
            if self.update is None:
                setattr(self.owner, self.name, value)
            else:
                self.update(self.sceneobject, value)
            if self.refresh is not None:
                self.refresh(self.sceneobject, self.name)
        except Exception:
            try:
                setattr(self.owner, self.name, previous)
            except Exception:
                pass
            raise

    @property
    def integer_only(self) -> bool:
        """Whether the attribute's declared numeric contract requires integers."""
        for fields in self.sceneobject.scene_state_fields().values():
            for field in fields:
                if field.attribute != self.name:
                    continue
                accepted = field.value_type if isinstance(field.value_type, tuple) else (field.value_type,)
                if float in accepted:
                    return False
                if int in accepted:
                    return True
                break
        value = self.value
        return isinstance(value, int) and not isinstance(value, bool)


def _snapshot_value(value: object) -> object:
    """Copy mutable color mappings for transactional control rollback."""
    if isinstance(value, ColorDict):
        snapshot = ColorDict(value.default)
        snapshot.update(value)
        return snapshot
    return value


class ObjectSetting(Container):
    """Display editable properties for the current scene selection."""

    def __init__(self) -> None:
        super().__init__(container_type="scrollable", compact=True)
        self._populated_object: SceneObject | None = None

    @property
    def selected(self) -> list[SceneObject]:
        """list[SceneObject]: Currently selected stable scene objects."""
        return list(self.viewer.state.selection.objects)

    def update(self) -> None:
        """Update the layout with the latest object settings."""
        selected = self.selected
        if len(selected) == 1:
            obj = selected[0]
            if obj is self._populated_object:
                focus = QApplication.focusWidget()
                if (focus is not None and self.widget.isAncestorOf(focus)) or QApplication.activeModalWidget() is not None:
                    # Geometry refreshes can arrive on every animation frame.
                    # Keep the controls and their live bindings during an edit.
                    return
            self.populate(obj)
        elif selected:
            self._populated_object = None
            self.display_text(f"{len(selected)} objects selected")
            self._add_details_button(enabled=True)
        else:
            self._populated_object = None
            self.display_text("No object selected")
            self._add_details_button(enabled=False)

    def populate(self, obj: SceneObject) -> None:
        """Populate controls for a selected scene object.

        Parameters
        ----------
        obj
            Scene object whose editable properties should be displayed.

        """
        self.reset()
        sections: dict[str, list[Component]] = {name: [] for name in ("", "Visibility", "Colors", "Sizes", "Resolution", "Other Settings")}
        display = getattr(self.viewer, "_scene_display", None)
        standalone = isinstance(display, SceneDisplay)
        topology = None
        item = None
        titles: dict[str, str] = {}
        if standalone:
            self.viewer._bind_document_object_item(obj)
        if standalone or isinstance(obj, GeometryObject):
            try:
                item = obj.item
            except SceneItemNotBoundError:
                pass
        if isinstance(item, (Point, Pointcloud)):
            titles = {"show": "Visible", "pointcolor": "Point color", "pointsize": "Point size"}
        elif standalone:
            if isinstance(item, Brep):
                topology = display.brep_topology_visibility(obj)
            elif isinstance(item, (Curve, Line, Polyline)):
                titles = {
                    "show": "Visible",
                    "show_lines": "Show stroke",
                    "linecolor": "Stroke color",
                    "linewidth": "Stroke width",
                    "pointcolor": "Point color",
                    "pointsize": "Point size",
                }
            elif isinstance(item, Frame):
                titles = {
                    "show": "Visible",
                    "show_lines": "Show axes",
                    "linewidth": "Axis width",
                    "size": "Axis length",
                    "show_points": "Show origin",
                    "pointcolor": "Origin color",
                    "pointsize": "Origin size",
                }
        attributes = self._editable_attributes(obj, standalone=standalone)
        if standalone or isinstance(item, (Point, Pointcloud)):
            attributes.setdefault("show", None)
        for name in dict.fromkeys(("name", "show", *titles, *attributes)):
            if name not in attributes:
                continue
            viewport_state = topology if name in {"show_edges", "show_vertices"} else None
            binding = _EditableAttributeBinding(obj, name, attributes[name], viewport_state=viewport_state)
            control = self._create_control(binding, brep_topology=topology is not None, title=titles.get(name), limit_opacity=bool(titles))
            if control is not None:
                sections[self._control_section(name, control)].append(control)
        assert self.layout is not None
        for section, controls in sections.items():
            if section and controls:
                heading = QLabel(section)
                heading.setObjectName("objectSettingsSection")
                font = heading.font()
                font.setBold(True)
                heading.setFont(font)
                heading.setContentsMargins(6, 4, 6, 0)
                self.layout.addWidget(heading)
            for control in controls:
                self.add(control)
        self._add_details_button(enabled=True)
        self._populated_object = obj

    @staticmethod
    def _control_section(name: str, control: Component) -> str:
        if name == "name":
            return ""
        if name == "show" or name.startswith(("show_", "hide_")):
            return "Visibility"
        if isinstance(control, ColorPicker) or name in {"opacity", "use_vertexcolors"}:
            return "Colors"
        if name in {"u", "v"}:
            return "Resolution"
        if isinstance(control, NumberEdit) and name.endswith(("size", "width", "length")):
            return "Sizes"
        return "Other Settings"

    def _create_control(self, binding: _EditableAttributeBinding, *, brep_topology: bool = False, title: str | None = None, limit_opacity: bool = False) -> Component | None:
        """Create a control inferred from the current attribute value."""
        value = binding.value
        titles = {"u": "U Resolution", "v": "V Resolution", "use_vertexcolors": "Use vertex colors"}
        if brep_topology:
            titles.update({"linecolor": "Edge color", "linewidth": "Edge width", "pointcolor": "Vertex color", "pointsize": "Vertex size"})
        elif isinstance(binding.sceneobject, (ShapeObject, SurfaceObject)):
            titles.update(
                {
                    "show_lines": "Show wireframe",
                    "linecolor": "Wireframe color",
                    "linewidth": "Wireframe width",
                }
            )
        title = title or titles.get(binding.name, binding.name.replace("_", " ").capitalize())

        binding.refresh = self._refresh_object
        if isinstance(value, bool):
            return BooleanToggle(binding, "value", title=title)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if limit_opacity and binding.name == "opacity":
                return NumberEdit(binding, "value", title=title, min_val=0, max_val=1, decimals=2)
            if binding.integer_only:
                control = NumberEdit(binding, "value", title=title, step=1.0, decimals=0)
                if binding.name in {"u", "v"}:
                    control.spinbox.setKeyboardTracking(False)
                return control
            return NumberEdit(binding, "value", title=title)
        if isinstance(value, str):
            return TextEdit(binding, "value", title=title)
        if isinstance(value, (Color, ColorDict)):
            return ColorPicker(binding, "value", title=title)
        return None

    def _refresh_object(self, sceneobject: SceneObject, attribute: str) -> None:
        """Refresh only the render state affected by one edited attribute."""
        tree = getattr(self.viewer.ui.sidebar, "sceneform", None)
        if attribute == "name":
            if tree is not None:
                tree.update(refresh=True)
            return

        if isinstance(getattr(self.viewer, "_scene_display", None), SceneDisplay):
            self.viewer._refresh_core_object_setting(sceneobject, attribute, settings_only=attribute in _BUFFER_SETTING_ATTRIBUTES)
            if attribute == "show" and tree is not None and tree.checkbox_columns:
                tree.update(refresh=True)
            return

        render_object = cast("ViewerScene", self.scene).render_object(sceneobject)
        renderer = cast("Renderer", self.viewer.renderer)
        if attribute in {"u", "v"} and isinstance(sceneobject, (ShapeObject, SurfaceObject)):
            render_object.refresh_data()
            renderer.rebuild_buffers()
            self.viewer.ui.sidebar.sceneform.update(refresh=True)
        elif attribute == "use_vertexcolors":
            render_object.refresh_data()
            if self.viewer.running:
                renderer.rebuild_buffers()
        elif attribute in _BUFFER_SETTING_ATTRIBUTES:
            if self.viewer.running:
                renderer.makeCurrent()
                try:
                    renderer.buffer_manager.update_object_settings(render_object)
                finally:
                    renderer.doneCurrent()
            if attribute == "show":
                self.viewer.ui.sidebar.sceneform.update(refresh=True)
        else:
            render_object.update(update_data=True)
        renderer.update()

    @staticmethod
    def _editable_attributes(obj: SceneObject, *, standalone: bool = False) -> dict[str, Callable[[SceneObject, object], None] | None]:
        """Return the normalized Viewer attributes for the represented producer."""
        attributes = dict(scene_editable_attributes("Viewer", obj))
        item = None
        if standalone or isinstance(obj, GeometryObject):
            try:
                item = obj.item
            except SceneItemNotBoundError:
                pass
        if isinstance(item, (Point, Pointcloud)):
            for name in ("color", "show_points", "show_surfaces", "surfacecolor", "show_lines", "linecolor", "linewidth"):
                attributes.pop(name, None)
        if standalone and isinstance(item, (Curve, Line, Polyline)):
            for name in ("show_surfaces", "surfacecolor"):
                attributes.pop(name, None)
        if standalone and isinstance(item, Vector):
            for name in ("show_points", "pointcolor", "pointsize", "surfacecolor"):
                attributes.pop(name, None)
        if standalone and isinstance(item, Frame):
            for name in ("show_surfaces", "surfacecolor", "linecolor"):
                attributes.pop(name, None)
            if isinstance(obj, FrameObject):
                attributes.setdefault("size", None)
        if standalone and isinstance(item, Brep):
            topology_names = {"show_points": "show_vertices", "show_lines": "show_edges"}
            attributes = {topology_names.get(name, name): None if name in topology_names else callback for name, callback in attributes.items()}
        if standalone and isinstance(obj, SurfaceObject) and isinstance(item, _PARAMETRIC_SURFACES):
            for name in ("show_lines", "linecolor", "linewidth", "show_points", "pointcolor", "pointsize"):
                attributes.pop(name, None)
        if isinstance(obj, ShapeObject):
            if isinstance(item, Box) or not isinstance(item, (Cone, Cylinder, Capsule, Sphere, Torus)):
                attributes.pop("u", None)
            if not isinstance(item, (Capsule, Sphere, Torus)):
                attributes.pop("v", None)
            if standalone and isinstance(item, (Capsule, Cone, Cylinder, Torus)):
                for name in ("show_lines", "linecolor", "linewidth"):
                    attributes.pop(name, None)
        elif isinstance(obj, SurfaceObject):
            if not isinstance(item, Surface):
                attributes.pop("u", None)
                attributes.pop("v", None)
        return attributes

    def _item_type_name(self, sceneobject: SceneObject) -> str:
        """Return the represented type name without resolving external data."""
        try:
            item = sceneobject.item
        except SceneItemNotBoundError:
            return "Unresolved"
        return type(item).__name__ if item is not None else "Unresolved"

    def _add_details_button(self, *, enabled: bool) -> None:
        """Append the fixed selection-details action."""
        button = QPushButton("Details")
        button.setObjectName("objectDetailsButton")
        button.setEnabled(enabled)
        button.clicked.connect(self._show_details)
        assert self.layout is not None
        self.layout.addWidget(button)
        self.details_button = button

    def _show_details(self) -> None:
        """Show a read-only snapshot of the current scene selection."""
        selected = self.selected
        if not selected:
            return
        dialog = QDialog(self.viewer.ui.window.widget)
        dialog.setObjectName("objectDetailsDialog")
        dialog.setWindowTitle("Object Details")
        dialog.setModal(True)
        dialog.resize(520, 420)
        layout = QVBoxLayout(dialog)
        heading = QLabel("Selection snapshot")
        heading.setProperty("mutedText", True)
        layout.addWidget(heading)
        text = QPlainTextEdit()
        text.setObjectName("objectDetailsText")
        text.setReadOnly(True)
        text.setPlainText(self._details_text(selected))
        layout.addWidget(text)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def _details_text(self, selected: list[SceneObject]) -> str:
        """Return the complete read-only snapshot for a scene selection."""
        if len(selected) > 1:
            names = "\n".join(f"  {obj.name}" for obj in selected)
            types = ", ".join(sorted({self._item_type_name(obj) for obj in selected}))
            return f"{len(selected)} objects selected\nTypes: {types}\nNames:\n{names}"

        obj = selected[0]
        try:
            item = obj.item
        except SceneItemNotBoundError:
            item = None
            item_resolution_error: Exception | None = None
        except Exception as error:
            item = None
            item_resolution_error = error
        else:
            item_resolution_error = None

        if item_resolution_error is not None:
            represented_type = status = _unavailable(item_resolution_error)
        elif item is None:
            represented_type = status = "Unresolved"
        else:
            represented_type = type(item).__name__
            status = "Bound"
        lines = [
            "Identity",
            "--------",
            f"Name: {_safe_attribute_format(obj, 'name', str)}",
            f"Scene Object Type: {type(obj).__name__}",
            f"Scene Object GUID: {_safe_attribute_format(obj, 'guid', str)}",
            f"Represented Type: {represented_type}",
            f"Item GUID: {_safe_attribute_format(obj, 'item_guid', str)}",
            f"Status: {status}",
            "",
            "General Scene State",
            "-------------------",
            f"Visible: {_safe_attribute_format(obj, 'show', repr)}",
            f"Base Color: {_safe_attribute_format(obj, 'color', repr)}",
            f"Opacity: {_safe_attribute_format(obj, 'opacity', repr)}",
            f"Local Transformation: {_safe_attribute_format(obj, 'transformation', repr)}",
            "",
            "Type-Specific Scene State",
            "-------------------------",
        ]
        for namespace, fields in type(obj).scene_state_fields().items():
            for field in fields:
                value = _safe_attribute_format(obj, field.attribute, repr)
                lines.append(f"{namespace}.{field.name}: {value}")

        if item is not None:
            lines.extend(("", "Represented Item Parameters", "---------------------------"))
            for name, parameter in inspect_object_parameters(item).items():
                value = _safe_format(parameter.value, repr) if parameter.available else "<not exposed by object>"
                lines.append(f"{name}: {value}")
        return "\n".join(lines)


def _safe_attribute_format(obj: object, name: str, formatter: Callable[[object], str]) -> str:
    """Format one attribute without allowing its failure to hide other rows."""
    try:
        value = getattr(obj, name)
    except Exception as error:
        return _unavailable(error)
    return _safe_format(value, formatter)


def _safe_format(value: object, formatter: Callable[[object], str]) -> str:
    """Format one value as display text with a stable failure marker."""
    try:
        return formatter(value)
    except Exception as error:
        return _unavailable(error)


def _unavailable(error: Exception) -> str:
    """Return the stable display marker for one unavailable value."""
    return f"<unavailable: {type(error).__name__}>"
