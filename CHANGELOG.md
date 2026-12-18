# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## Unreleased

### Added

* Added `compas_viewer.scene.Instances`: many copies of one shape drawn in one instanced call by the wgpu viewport, from arrays the user owns (no copy), with `update(rows)` uploading only changed rows and `SceneDisplay.pick_instance` returning the object and instance index; instances cast shadows in the realistic mode, and translucent instances blend.

* Added an experimental wgpu backend for the opt-in viewport, built on pygfx,
  which is installed separately. It draws faces, edges, points and the grid,
  and supports selection, picking and snapping. World annotations are not drawn
  yet, and overlapping translucent objects are blended approximately.
  On macOS and Windows it presents frames straight to the widget's window
  through rendercanvas; on Linux it copies them, as rendercanvas does by default.
* Added the `pygfx` and `realistic` render modes to the wgpu viewport. `pygfx` lights
  faces with pygfx's own Blinn-Phong shading in linear light, as pygfx draws out of the
  box. `realistic` uses pygfx's physically based shading with a studio environment, a
  key light with shadows on the ground, and tone mapping. The OpenGL viewports do not
  list these modes, and draw them as `lighted` if they are set.

### Changed

* Separated the opt-in viewport's camera, interaction and drawing updates from
  its OpenGL backend.

### Removed


## [3.0.0] 2026-12-10

### Added

* The opt-in viewport starts each Scene with a working document and revision
  history. Add Revision captures a snapshot before or after the first save.
  Switching revisions preserves the working draft, and Save Scene writes the
  draft and recorded history without creating a visible revision.
* The opt-in viewport refreshes drawings and the Scene tree after live
  additions or removals in working scenes. Working scenes accept existing
  Viewer presentation options, and `viewer.renderer` exposes the active
  widget for camera, display modes, and repainting.

* Added a read-only **Data** sidebar domain for the active scene's referenced
  items. It deduplicates shared GUIDs, retains unresolved references, reports
  referrers and binding status, and provides modal public-parameter or lazy
  Mesh/Graph attribute details without taking ownership of data.
* Added shared-vertex indexed `BufferGeometry` with convenience constructors
  for point, edge, and triangle buffers and independent JSON serialization.
* Added declarative persistent-state fields for viewer scene objects and
  explicit rebinding of separately serialized COMPAS data.
* Added rendering of any parametric `Curve`, such as `LineCurve`, `Bezier`,
  `Hyperbola` and `Parabola`; unbounded curves are sampled over `(-1.0, 1.0)`.
* Added rendering of `PlanarRegion` geometry with holes.
* Added multi-object selection, directional window selection, selection
  inversion, and selection by type, color, or name. Left-to-right windows
  require full containment, while right-to-left windows select intersections.
* Added Zoom Extents, Zoom Selected, Isolate Selected, Show All, grid
  visibility, and Escape-to-deselect commands together with corresponding menu
  entries and shortcuts.
* Added UI commands for creating common primitives, curves, surfaces, and
  shapes directly in the viewer.
* Added a visible-by-default scene sidebar with a hierarchical object tree,
  synchronized selection, compact display controls, and a modal Details
  snapshot for one or multiple selected objects.
* Added producer-specific **U Resolution** and **V Resolution** controls for
  parametric shape and surface representations. Valid edits rebuild the
  affected representation while preserving analytic geometry and durable scene
  values; invalid minima, non-integers, and odd capsule V counts roll back.
* Exposed the underlying data or geometry and inspected constructor parameters
  on every viewer scene object.
* Added **Edit → Modify Parameters…** with a dedicated form for writable scalar
  parameters of the selected object's underlying data. Parameter application is
  transactional and refreshes render data and bounds.
* Added **Edit → Delete Selected** as the discoverable menu path for the
  existing deletion command and `Delete` shortcut.
* Added an ordered scene annotation collection outside the spatial hierarchy,
  a flat Annotations panel with separate selection and removal, and durable
  distance-dimension color, line width, text size, arrow size, and label offset.
* Added selected-distance **Measurement Format** controls for validated durable
  coordinate-unit and display-precision editing. Unit text is trimmed and blank
  input stores `None`; precision is limited to 0–15 inclusive and is never
  clamped or truncated. No conversion occurs, explicit labels remain verbatim
  without relaxing validation, and Grid and Units continues to affect only
  transient and newly created measurements. Unsupported selection or
  unresolved-data states hide the controls. Existing configuration above 15 is
  rejected without migration or a schema change.
* Added selected-distance **Spatial Layout** controls for deterministic signed
  world-space offsets and optional plane normals. Displaced dimensions draw
  extension lines without changing their measured anchors or values, expose
  explicit resolved or unresolved status, and refresh only the annotation
  layer.
* Added System, Light, and Dark application appearances. System mode follows
  operating-system color-scheme changes while the viewer is running.
* Added configurable grid extents and divisions, grid styling, selection
  color, and viewport background controls.
* Added ordered rendering for backend-neutral COMPAS text annotations, arrow
  annotations, and fixed or associative distance dimensions.
* Added one-shot distance inspection and fixed or associative dimension tools
  with semantic snapping, live previews, and a dedicated Measure menu.
* Added ordered transient scale-bar and categorical-legend overlays that stay
  outside scene serialization and picking.
* Added programmatic screen-text overlays at normalized viewport positions,
  with explicit alignment and add/remove operations outside Scene persistence
  and picking.
* Added optional durable label background colors and nonnegative logical-pixel
  padding for text and distance annotations, with equivalent transient fields
  for screen-text overlays. The Annotations details panel exposes enable,
  alpha-aware color, and nonnegative padding controls for these durable fields.
  Newly acquired persistent distance dimensions enable a scheme-colored
  background by default without changing Core or programmatic annotation
  defaults.
* Added visible-by-default Zoom Selected, Zoom Extents, and Capture View
  toolbar buttons plus one Measurement menu for distance inspection, fixed or
  associative dimensions, and cancellation. Added one private grouped View
  menu over the viewport for standard views and render modes. The groups
  synchronize with the View menu, System form, and public Viewer state.
  Existing custom text-only and text-plus-icon buttons remain supported.
* Added independent noncollapsible splitters for the Scene hierarchy/details
  and Annotations list/dimension-details boundaries. Annotation details scroll
  vertically instead of compressing controls when their pane is reduced.
* Added transient selected-object area and volume inspection with exact
  supported world-transformation scaling, declared squared or cubed unit
  labels, and explicit unsupported-case reporting without tessellation
  fallback.
* Added `Viewer.save_image` for rendering still images without launching the
  visible viewer or entering its event loop.
* Added deterministic GIF and WebP animation recording with `preview`,
  `documentation`, and `presentation` presets.
* Added a stable runtime command registry, namespaced command identifiers, live
  input-binding registration, and menu contributions for applications and
  plugins.
* Added contextual editable-attribute contributions for filtering or adapting
  the stable scene-object attributes shown by Viewer's object inspector.
* Added lazy tabbed element-attribute tables for selected meshes and graphs,
  including scalar cell editing and reset-to-default operations.
* Added startup Viewer identity configuration for the application and window
  title, packaged or absolute custom icons, and fullscreen display.
* Added versioned configuration serialization and migration of supported legacy
  configuration layouts.
* Added MkDocs user and developer guides, Hello World and end-to-end Viewer
  tutorials, documentation build instructions, verified settings and content
  composition examples, modernized examples, and a generated API reference.

### Changed

* Moved Camera, Display, and Grid and Units from the former System sidebar tab
  into one reusable modeless **Viewer Settings** window opened from the View
  menu. The built-in sidebar now contains only Scene, Data, and Annotations;
  settings composition uses `viewer.settings_items` and
  `default_settings_items()`, and navigation uses
  `viewer.ui.settings.show(section)` without compatibility aliases for the old
  System path. Typed `sidebar_items` and `settings_items` constructor inputs
  provide setup-time composition on the first Viewer construction in a process;
  Viewer shallow-copies and consumes them once without live recomposition.
  Subsequent singleton calls ignore new composition inputs. Closing hides the
  transient settings window, while window-level Escape hides only Viewer
  Settings and preserves active measurements and content selection. Repeated
  settings types are rejected before Qt setup, and Delete in the settings
  window preserves Scene and annotation selections.
* Expanded read-only **Data Details** with ordered constructor parameters,
  general attributes for every Core datastructure, and the existing lazy
  Mesh/Graph component tables. The dialog keeps shared-item inspection
  non-owning and contains individual read or formatting failures without
  enabling edits or renderer refreshes.
* Expanded read-only **Object Details** with stable scene-object identity,
  general scene state, declared type-specific state, and represented-item
  parameters. **Object Settings** remains the sole scene-object editing
  surface; unresolved items retain their scene state without synthesizing or
  resolving represented data.
* Renamed shape and surface line controls to **Show wireframe**, **Wireframe
  color**, and **Wireframe width**, while mesh and graph controls retain edge
  terminology. Display toggles, opacity, point or vertex size, and line or edge
  width now update only the affected GPU settings record instead of rebuilding
  tessellated geometry and all combined buffers.
* Changed Viewer configuration to schema 4. A `None` renderer background now
  selects an automatic `#FAFAFA` light or `#10161B` dark viewport. Schema-3
  concrete backgrounds remain explicit during migration, including the former
  `#D8DDE2` default.
* Added creation-time Viewer content defaults for omitted colors: light/dark
  surface and face `#D8DEE4`/`#3A4650`, line and edge
  `#4B5563`/`#B8C2CC`, and point and vertex `#111827`/`#F2F6F8`. Explicit,
  deserialized, and existing colors remain unchanged, and live scheme changes
  do not recolor existing geometry.
* Changed the color of newly constructed default distance-dimension styles from
  white to magenta. Explicit and serialized colors remain unchanged.
* Split distance-dimension styling into independent dimension-line and
  extension-line widths, exposed both controls in the Annotations panel, and
  defaulted the extension lines to a thinner stroke.
* Replaced the generic light and dark application palettes with accessible
  COMPAS Viewer styling while retaining System, Light, and Dark appearance
  choices. Appearance changes update Qt application chrome and the automatic
  viewport without overwriting explicit or existing content colors.
* Replaced the System sidebar's Units and Measurement section with Grid and
  Units, moved grid controls out of Display, removed tolerance information from
  Viewer UI without changing global COMPAS tolerance, and aligned System
  editors on one consistent two-column layout.
* Made **Edit → Delete Selected** dispatch only to the active Scene or
  Annotations interaction domain, preserving editor-local Delete behavior and
  disabling the action in System.
* Moved the existing geometry hierarchy from the top-level Add menu to
  **Scene → Add** without changing commands or Scene insertion behavior.

* Made active measurement targets explicit by showing all projected Point,
  Mesh-vertex, or Graph-node snaps on the hovered object while keeping only the
  depth-qualified winner click-eligible. The first accepted anchor remains
  visible while the palette follows the next object. Point guidance now uses
  larger bright hollow squares with a distinct filled winner. Visible receding
  vertices use their same-object rendered point footprint for reliable depth
  qualification. Interactive measurement acquisition is limited to displayed
  Point, Mesh-vertex, and Graph-node guides; invisible line, edge, face, and
  surface fallbacks are removed. During active measurement, otherwise visible
  Meshes contribute a measurement-only vertex footprint even when ordinary
  vertex glyphs are hidden; it does not appear in normal rendering. The snap
  radius is increased for a stronger, still deterministic point lock.
* Moved transient overlays and measurement feedback to one transparent,
  input-transparent widget canvas above the OpenGL renderer. Persistent
  distance dimensions now render in a separate final pass without depth
  testing or depth writes, so scene geometry cannot hide them.
* Removed the datastructure Attributes component from the default sidebar. It
  remains available to explicitly configured custom sidebars.
* Replaced the Viewer-owned `Tag` and `ArrowOverlay` data types with the
  canonical annotation types from `compas.scene`. Distance labels display the
  configured precision and informational unit, and unresolved associative
  dimensions remain visibly marked.

* Audited Viewer configuration as a closed, validated schema-version-2 setup
  contract. Removed retired unit, display-default, sidebar, window-about, and
  renderer-opacity fields; added orthographic view serialization; and retained
  supported values when migrating schema-version-1 data.
* Replaced Viewer-specific scene-object substitution with stable COMPAS scene
  objects and context-keyed Viewer draw and clear operations. Render buffers,
  picking maps, selection, bounds, and renderer handles now live in transient
  Viewer state keyed by the stable scene-object GUID and are never serialized.
* Renamed the plane display-size argument from `planesize` to the framework-wide
  `size`, and changed `Collection` insertion to create a stable group containing
  ordinary scene entries for its items.
* Changed Viewer buffer assembly to preserve supplied primitive indices instead
  of expanding vertices, including per-triangle back-face winding.
* Changed scene persistence to store durable node state and data references
  without embedding represented geometry or transient renderer state.
* Standardized development on a committed uv lock, direct non-mutating Ruff,
  Pyright, Pytest, and strict MkDocs commands, with thin Invoke aliases.
* Made Qt's headless mode and Linux EGL/OpenGL provisioning explicit in local
  documentation and continuous integration.
* Reworked package and release verification to build once, inspect the exact
  wheel and source distribution, and reuse those artifacts for publication.
* Resolved COMPAS 3 from PyPI in the development lockfile and used the same
  released dependency for CI, documentation, and distribution checks.
* Migrated plugin discovery from `__all_plugins__` package scanning to a
  lightweight `compas_viewer.plugins` module in the `compas.plugins` entry-point
  group, with scene imports deferred until registration.
* Kept installed plugin discovery independent of Qt and OpenGL by loading the
  viewer's public graphics objects lazily from the package initializer.
* Updated scene hooks to the current `clear`, `before_draw`, and `after_draw`
  extension points and registered the stable core `Brep`, `NurbsCurve`, and
  `NurbsSurface` wrappers instead of backend-specific OCC classes.
* Raised the minimum Python version to 3.12 to match COMPAS core.
* Consolidated runtime, development, and documentation dependencies in
  `pyproject.toml` and removed the legacy requirements files.
* Updated package metadata, static asset inclusion, Pyright configuration, and
  CI version matrices for Python 3.12 through 3.14, and marked the installed
  distribution as typed with `py.typed`.
* Migrated CI, pull-request checks, coverage, and releases to the published
  `compas-actions@v2` actions. Pull requests and releases target `main`, and
  releases use trusted PyPI publishing.
* Kept a thin `uv run invoke check` convenience task for Ruff and Pyright and
  removed obsolete release and Grasshopper component tasks from the viewer
  task collection.
* Modernized type annotations across the top-level `compas_viewer` modules,
  including commands, configuration, events, OpenGL helpers, Qt mappings,
  singleton state, timers, UI access, and the viewer lifecycle.
* Avoided instance-level `QEvent.type()` lookup in the renderer event override,
  which fails for nested paint events with PySide6 6.11.
* Updated shape and surface rendering to keep resolution on scene objects and
  request fresh polygonal or tessellated representations without mutating or
  caching discretization data on analytic geometry.
* Included all executable documentation examples in Ruff and Pyright checks,
  updated them to current geometry and component APIs, and removed the obsolete
  optional robot example that depended on the retired layout API.
* Updated the scene-tree UI for the composition-based `Scene.tree` API.
* Modernized the scene package and geometry adapters with Python 3.12 type
  annotations, explicit geometry properties, consistent public exports, and
  safer buffer-data contracts.
* Modernized docstrings throughout the package to MkDocs-compatible NumPy style
  and documented missing parameters and return values.
* Switched filesystem APIs to `pathlib.Path` and removed argument unpacking from
  point and vector constructor calls.
* Separated persistent configuration from runtime commands and UI composition.
  Configuration now contains serializable values only; menus and sidebar
  definitions resolve commands through stable runtime IDs.
* Moved default presentation settings out of Viewer configuration so stable
  scene objects own their own colors, sizes, and opacity.
* Made callback serialization an explicit error instead of silently omitting
  runtime data from configuration files.
* Reworked scene hierarchy display so parenting, groups, visibility, and
  selection are represented consistently in the object tree.
* Centralized compact form margins, spacing, and row heights for the Object,
  Camera, and Display sidebar controls.
* Added an observable `ViewerState` as the single source of truth for
  viewer-wide UI state. Menus, forms, component visibility, the viewport, and
  renderer settings now synchronize through named state paths.
* Improved point and line picking by sampling their visible instance-rendering
  footprints.
* Updated scene-object parameter changes to regenerate render data and rebuild
  combined buffers when topology may have changed.
* Moved documentation images and logos into structured `assets/images` and
  `assets/logos` directories and converted the documentation site to MkDocs
  Material.
* Integrated useful scripts into the maintained example collection.

### Fixed

* Preserved sibling insertion order when attaching existing objects through
  either Viewer scene implementation using COMPAS 3's `Scene.add_object`.
* Kept point and point-cloud color editing on the dedicated Point color
  control after COMPAS 3 added a generic color field to scene objects.
* Fixed macOS composition for the opt-in viewport in an existing Qt
  application. Viewer reuses an active host event loop and releases its
  OpenGL resources and settings dialog when closed.
* Kept the backing buffer ID for OpenGL texture updates and cleanup. The
  opt-in viewport compiles separate face and point programs so triangle
  draws and captures work on the Parallels Windows OpenGL driver.
* Prevented native crashes when typing a new shape or surface resolution by
  retaining the emitting Object Settings control through its Qt callback and
  committing U/V text edits once before rebuilding OpenGL topology buffers.
* Replaced the standard-view combo popup with one-click state-bound buttons
  after native combo-popup teardown continued to disrupt viewport focus. Focus
  restoration now remains pending until `focusWindowChanged` or a queued
  readiness check observes the main window focused and active with the popup
  cycle complete; no arbitrary delay or retry loop is used. The stale
  active-window gate is also removed from pointer event dispatch.
* Injected the viewport into `CameraSetting` synchronously so all camera fields
  exist before System-panel sizing and the Camera section no longer starts
  collapsed.
* Prevented the right sidebar from collapsing below its configured minimum
  width.

* Fixed scene-object registration not being triggered when another package had
  already populated the global COMPAS scene registry or when running from a
  source checkout without installed entry-point metadata.
* Fixed camera projection failures caused by degenerate near and far clipping
  distances after adding or framing very small scenes.
* Fixed type and runtime inconsistencies in `BufferManager`, `CircleObject`, and
  the other geometry scene-object adapters instead of masking incompatible
  property overrides.
* Fixed the selected-object information panel overflowing its sidebar frame and
  reduced excessive vertical whitespace in inspector controls.
* Fixed visibility commands so toolbar, sidebar, status-bar, and side-dock state
  remains synchronized with persistent configuration.
* Fixed buffer refresh behavior after editing underlying geometry parameters,
  including changes that affect vertex or element counts.
* Fixed mutable Brep scene objects to regenerate one coherent tessellation on
  every data refresh instead of retaining stale boundary and face buffers.
* Fixed small pointer jitter during a click being interpreted as a camera pan
  or rotation by adding a shared drag threshold to navigation gestures.

### Removed

* Removed legacy Sphinx documentation sources, obsolete requirements files,
  stale scripts superseded by maintained examples, and unused configuration
  structures that mixed callbacks with persistent settings.

## [2.0.2] 2026-02-26

### Added

### Changed

* Fixed `invalid enumerant` error (1280) on call to `Viewer.show()` which occurs due to lingering OpenGL errors.

### Removed


## [2.0.1] 2025-12-06

### Added

### Changed

* Fixed a bug with `BufferGeometry` Indexing.

### Removed


## [2.0.0] 2025-09-11

### Added

* Added `Component` base class with standardized `widget` attribute and `update()` method.
* Added `BoundComponent` class for components bound to object attributes with automatic value synchronization.
* Added new components: `BooleanToggle`, `ColorPicker`, `NumberEdit`, `Container`, `Tabform`.

### Changed

* Complete restructuring of compas_viewer UI architecture to implement component-based system.
* Replaced dialogs with integrated components: `CameraSettingsDialog` → `CameraSetting`, `ObjectSettingDialog` → `ObjectSetting`.
* Enhanced existing components: Updated `Slider`, `TextEdit`, `Button` to use new component-based system.
* Moved UI elements to dedicated `components/` folder.
* Refactored `MenuBar`, `ToolBar`, `SideDock`, `MainWindow`, `StatusBar`, `ViewPort` to use new component system.
* Updated `UI` class to use new component architecture.
* All UI components now inherit from `Base` class for consistent structure.
* Improved data binding with automatic attribute synchronization.

### Removed

* Removed deprecated components: `ColorComboBox`, `ComboBox`, `DoubleEdit`, `LineEdit`, `LabelWidget`.
* Removed `CameraSettingsDialog` and `ObjectSettingDialog` (replaced with integrated components).


## [1.6.1] 2025-06-30

### Added

### Changed

* Fixed the bug of missing geometry shader in released package.

### Removed


## [1.6.0] 2025-06-29

### Added

* Added ability to add and remove objects in real-time after viewer starts running.
* Added option to drag and drop serialized JSON files of scene and geometries.
* Added shortcut `Del` to remove selected objects in scene.
* Added `OffscreenBufferContext` for better maintainability on instance rendering pipeline.

### Changed

* Made `linewidth` working again through `GeometryShader`.
* Fixed a bug of viewer crashing with empty scene.

### Removed


## [1.5.1] 2025-06-05

### Added

### Changed

* Fixed a bug with updating color in object setting form.

### Removed


## [1.5.0] 2025-06-04

### Added

* Added back `BufferObject` and `BufferGeometry` to create geometry from low-level buffer data.

### Changed

* Fixed kwargs error when assigning `vertexcolor`.
* Fixed a bug of mis-matching colors and positions length for `GeometryObject` buffer data.

### Removed


## [1.4.0] 2025-03-28

### Added

* Added `BufferManager` to handle buffer data for all the scene objects.
* Added `make_texture_buffer` in `gl.py` for matrix and settings array.

### Changed

* Greatly improved performance for scenes with large number of objects.
* All scene objects are rendered once in a combined buffer through single draw call.
* Updated shaders to version OpenGL 330 Core Profile.
* Implemented matrix and settings array as texture buffer instead of uniforms to improve performance.
* Blending of transparent objects is handled in a second draw on top of the opaque objects.

### Removed

* Removed all low-level buffer related functions from `SceneObject`s, which is now handled together by `BufferManager`.
* Removed redundant Shaders: `grid_shader`, `instance_shader`, `surface_shader` and `arrow_shader`.
* Removed `paint_instance` from `Renderer` as it handled by a shader flag.


## [1.3.2] 2025-03-12

### Added

### Changed

### Removed


## [1.3.1] 2025-01-22

### Added

### Changed

### Removed


## [1.3.0] 2024-08-16

### Added

* Added `TextEdit` to handle `name` change.
* Added `DefaultLayout` to handle gerneral `layout` setting to minimal.
* Added `ColorDialog` to manage color dialog.
* Added `SettingLayout` to manage complex layout with config input.
* Added `robot.py` example.
* Added `ortho` option to view.
* Added `vertical_align` and `horizontal_align` options to `Tag`.
* Added example files in the documentation.

### Changed

* Fixed `GroupObject` `pointcolor` not found error with impliment `exclude_type_list`.
* Fixed `Tag` inconsistent height issue.
* Dynamically adjust camera pan delta based on distacne.

### Removed


## [1.2.4] 2024-07-12

### Added

* Added `list` to accepted types for `Scene.add`.
* Added `list[float]` to accepted types for `Camera.position` and `Camera.target`.
* Added `unit` to `Viewer` and `Config`.
* Added `bounding_box` and `_update_bounding_box` to `BufferObject`.

### Changed

* Fixed `opacity` bug with `BufferObject`.
* Updated `SceneForm` to avoid completely reload when scene objects not changed.
* Updated callback to `SceneTree`.
* Updated `ObjectSetting` and `CameraSetting` to support setting from config.
* Updated `Slider` to be able change value with `TextEdit`

### Removed

## [1.2.3] 2024-07-03

### Added

* Added `scripts/treeform.py` example.

### Changed

### Removed


## [1.2.2] 2024-07-02

### Added

### Changed

* Fixed issue of `SceneForm` collapsing when new object is selected.
* Toggling `show` of Group or objects will hide/show all its descendents.
* Moved assets related files to `assets` folder.
* Fixed a bug to allow changing `Viewer.renderer.view` before `Viewer.show()`.
* Fixed a bug of grid not showing while the scene is empty.

### Removed

* Removed `is_locked` from `compas_viewer.scene.ViewerSceneObject`.


## [1.2.1] 2024-06-26

### Added

### Changed

* Fixed missing shader files.

### Removed


## [1.2.0] 2024-06-26

### Added

* Added `compas_viewer.components.dialog` component which handle camera setting popup window.
* Added `compas_viewer.components.combo_box` component.
* Added `ViewComboBox` component handle viewmode change.
* Added `compas_viewer.objects.BufferGeometry` and `compas_viewer.objects.BufferObject`.
* Added `clear_scene` action.
* Added `compas_viewer.components.SceneForm`.
* Added `callback` for `compas_viewer.components.TreeForm`.
* Added `compas_viewer.scene.ShapeObject`.
* Added `compas_viewer.commands.capture_view` and corresponding command.
* Added default colors to `MeshObject`.
* Added default colors to `GeometryObject`.
* Added `object_info_cmd` for `compas_viewer.commends`.
* Added `gridmode` to `GridObject`.
* Added `checkbox` to `compas_viewer.components.SceneForm`.

### Changed

* Fixed `action` bug.
* Updated `compas_viewer.scene.ViewerScene` to support save/load and switching.
* Changed `is_visible` parameters to `show` in `compas_viewer.scene.ViewerSceneObject` classes.
* Changed `GridObject` to draw direcly in `Render`.
* Fixed `CameraSettingsDialog` update current position bug.
* update `slider` component.
* Implemented downsampling for window selection to improve performance.
* Made `TreeForm` interactive.
* Fixed `load_scene` action bug.
* Changed base of shapes to `compas_viewer.scene.ShapeObject`.
* Changed `FrameObject` to something with just 3 axes.
* Restructured `SceneObjects` to accepct `item` as kwargs.
* Fixed `compas_viewer.components.slider` step attribute.
* Fixed `renderer.view` distorted init.
* Fixed `tagobject` by adding back FreeSans.ttf.

### Removed

## [1.1.5] 2024-05-15

### Added

* Added `@viewer.on`.
* Added `SideDock`.

### Changed

### Removed


## [1.1.4] 2024-05-14

### Added

* Added `button`, `double_edit` and `treeform` components.

### Changed

### Removed


## [1.1.3] 2024-05-14

### Added

* Added `PointcloudObject`.
* Added `compas_viewer.base.Base` to access viewer singleton.
* Added `compas_viewer.singleton.SingletonMeta` and `compas_viewer.singleton.Singleton`.
* Added `compas_viewer.scene.Group` and `compas_viewer.scene.GroupObject`.
* Added `PolyhedronObject`.
* Added `compas_viewer.scene.NurbsCurveObject`.

### Changed

* Changed `NurbsSurfaceObject` to use tessellation function of `OCCBrep`, show boundary curves instead of control curves.
* Renamed all lazy setup functions to `lazy_init`.
* Fixed camera initialization issue.
* Fixed and brought back `CollectionObject`.
* Updated objects color settings to align to `pointcolor`, `linecolor`, `facecolor`.
* Updated objects visibility settings to align to `show_points`, `show_lines`, `show_faces`.
* Updated objects drawing settings to align to `linewidth`, `pointsize`.
* Updated `PolygonObject` show faces.

### Removed

* removed `PyOpenGL-accelerate` from requirements.txt

## [1.1.2] 2024-04-22

### Added
* Added singletone `compas_viewer.viewer`
* Added singletone `compas_viewer.config`
* Added `compas_viewer.ui.ui` and `compas_viewer.components`.
### Changed
* Changed `compas_viewer.layout` to `compas_viewer.ui.ui`.
### Removed
* Removed old version of `compas_viewer.viewer`.

## [1.1.1] 2024-04-22

### Added

* Added non-python files to the release.

### Changed

### Removed


## [1.1.0] 2024-04-22

### Added

* Added `*args` in the `Viewer.add` method, resolve [#85](https://github.com/compas-dev/compas_viewer/issues/85).
* Added `Transformation` and `Visualization` sections for the `Propertyform`.
* Added `Propertyform` and its example in the documentation.
* Added example `layout/tree_view`.
* Added functionality of multiple widgets in main viewport.
* Added example `object/scale.py`.
* Added `RobotModelObject` and its example in the documentation.
* Added support to pinch gesture for zooming on touch pads.

### Changed
* Pin the `PySide6` version to `6.6.1`.
* Auto set the camera scale when `zoom_extend` is called.
* Updated the `Tag` example.
* Updated the `RobotModelObject` example.
* Update examples in the documentation.
* Renamed `surfaces` into `viewmesh` in every `ViewerGeometryObject`.
* Renamed `scene.json` to `viewer.json` and `scene_config` to `viewer_config`.
* Unify color naming. variables that control the colors of geometries are `surfacecolor`, `linecolor`,`pointcolor`, yet variables that control the colors of meshes are `facecolor`, `edgecolor`, `vertexcolor`.
* Added `ViewerGeometryObject` as the abstract class for all the geometry objects. Other specific geometry objects are inherited from this class.
* Changed `DataType` into `ShaderDataType`. Resolve to [#46](https://github.com/compas-dev/compas_viewer/issues/46).
* Added `ViewerScene` as an attribute of the `Viewer` class. resolve [#28](https://github.com/compas-dev/compas_viewer/issues/28).
* Bug fix of [#73](https://github.com/compas-dev/compas_viewer/issues/73).
* Improved argument passing mechanism in the `Slider` class. Close [#76](https://github.com/compas-dev/compas_viewer/issues/76).
* Documentation images and code correction.
* Improved typing hints of `CollectionObject`.
* Changed to the point object is `show_points = True` by default. Refer to [#73](https://github.com/compas-dev/compas_viewer/issues/73).
* Changed from `super(__t, __obj)` to `super()` as the new version.
* Temporarily removed `rgba` which is causing blank screen for macos.
* Re-enabled `rgba` support by switching to `vec4` for color attributes in shader.
* Fixed the bug of missing `item` parameter in the `Viewer.add` method.
* Fixed tag text spacing and alignment issue.
* Fixed mouse selection flickering issue.
* Fixed the issue of zoom on mac.

### Removed
* Removed `utilities` folder.

## [1.0.1] 2024-02-01

### Added

### Changed

* Fixed the bug to include `data` folder in the package.

### Removed


## [1.0.0] 2024-02-01

### Added
* Added examples in the doc.
* Added `Treeform`.
* Added basic layout elements: `MenubarLayout`, `ToolbarLayout`, `StatusbarLayout`,`SidedockLayout`.
* Added Actions: delete_selected, camera_info, selection_info.
* Added basic buildup of `Layout`'s configurations. The .json template and the configuration classes.
* `Layout` class basic buildup: `Layout`, `ViewportLayout`, `WindowLayout`.
* Added terminal activation of the viewer.
* Added `PyOpenGL_accelerate` dependency.
* Added repo images. 
* Added `installation` documentation.
* Added documentations: index, api, etc. Mockups style is improved.
* Added `DeleteSelected` action class.
* Added `ShaderDataType` as the data type template for generating the buffer.
* Added `NetworkObject` for the scene objects.
* Added `compas_viewer.scene.ViewerSceneObject.LINEWIDTH_SELECTION_INCREMENTAL` to enhance line width for selection only.
* Added `BRepObject`, `CapsuleObject`, `ConeObject`, `CylinderObject`, `PlaneObject`, `SphereObject`, `EllipseObject`, `TorusObject`, `PolygonObject`, `PolylineObject`, `BoxObject`. The geometric resolution is handled by the `compas_viewer.scene.ViewerSceneObject.LINEARDEFLECTION`.
* Added `VectorObject` for the scene objects with mesh-based display for better visual effect.
* Added "instance" render mode for debugging and geometric analysis.
* Added contents in the `README.md`.
* Added full support for selection: drag_selection, drag_deselection, multiselect, deselect, select.
* Added `SelectAll` action class.
* Added `LookAt` action class.
* Added `compas_viewer.Viewer.add_action` for adding actions to the viewer.
* Added `Signal` structure for the `Action` class.
* Added complete key, mouse and modifier support from `PySide6`.
* Added `ZoomSelected` and `GLInfo` classes as template action classes.
* Added `Action` class.
* Added `Controller` class for the controller.
* Added `Grid` and `GridObject` for the scene objects.
* Added `TagObject`, `LineObject` and `PointObject` for the scene objects.
* Added test files for configurations.
* Added doc build, and many doc-building syntax fixes.
* Added `scene.json` for storing the scene configurations. Mostly store the default appearance features of the objects.
* `compas` recognizes `compas_viewer` context, and map the according `compas_viewer` objects to the `compas` objects.
* Added two main scene objects: `ViewerSceneObject` and `MeshObject`. `BufferObject` no longer exists but replaced by `ViewerSceneObject`.
* Added `add` function in the `Viewer` class for adding objects to the scene, which is also the entry for imputing user-defined attributes.
* Added and formatted `Shader` and `Camera`.
* Added a `RenderConfig` for configuring the Render object.
* Added the `shaders` and the `Shader` class in the shader folder.
* Created the `Camera`, `metrics` and `gl` functions and classes (most copied from the view2).
* Adjustment of the `ControllerConfig` and `ViewerConfig``.
* Adjustment of the `Viewer`.
* Basic `Viewer` buildup with the widgets.
* Configurations: `controller_config` and `viewer_config`
* Code and File structure diagrams.
* Added `NetworkObject`.

### Changed

* Fixed [#64](https://github.com/compas-dev/compas_viewer/issues/64).
* Patch github actions.
* Fix [#63](https://github.com/compas-dev/compas_viewer/issues/63). 
* Updated the configuration architecture.
* Updated the `delete_selected` action.
* Renamed `NetworkObject` to `GraphObject`. See commit: https://github.com/compas-dev/compas/commit/7f7098c11a1a4c3c8c0b527c8f610d10adbba1a6#diff-4e906e478c68aaee46648b7323ed68106084e647748b4e0bcb5fd440c3e162fb.
* Updated the `Slider`.
* Documentation improved.
* `Timer` is moved to utilities.
* Updated `BRepObject` to connect the latest OCC package, close [#48](https://github.com/compas-dev/compas_viewer/issues/48).
* Fixed opacity bug in shaded mode.
* Fixed main page link.
* Fixed issue [#17](https://github.com/compas-dev/compas_viewer/issues/17) and avoid using `vertex_xyz`.
* Update the dependency of `compas`.
* The `Index` page.
* Typing hints improved, now `compas_viewer` only support Python 3.9+.
* Introduce decorator @lru_cache() to reduce duplicate calculations. 
* Refactored the `Selector` and the instance_map structure, the main frame rate is higher and selection action is faster.
* Fixed the bug of the `Selector`, drag selection is now more accurate.
* More performative instance map and QObject-based selection architecture.
* Naming of the keys, mouses, and modifiers are changed. The key string which is the same as what it was called in the PySide6.QtCore.Qt, with lowercases and with prefix&underscores removed.
* `Grid` object inherits from `compas.data.Data`.
* Update the compatibility of the `ViewerSceneObject` to the core `SceneObject`.
* Refactored the `ControllerConfig`.
* Fix Qt package of `PySide6`.
* Moved `gl` from `render` folder to the `utilities` folder.
* All color representations are now in `compas.colors.Color`.
* Reduce the `numpy.array` representation. Mostly use `list` instead for clarity.
* Comments improved and better type hints.
* Fixed issue [#200](https://github.com/compas-dev/compas_viewer/issues/200) by adding installation package path.

### Removed
* Removed `self.objects` from the `Render` class.`
* Replace the `Grid` and `GridObject` but by `FrameObject`, which also hooks the `Frame` in compas.
