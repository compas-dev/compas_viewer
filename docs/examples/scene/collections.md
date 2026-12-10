# Collections

Use `scene.add_group()` to organize objects in a Core Scene. Add each item with
the group as its `parent` to keep its geometry, settings, and individual
selection.

```python
--8<-- "docs/examples/scene/collections.py"
```

`viewer.scene.add(Collection(items), name="Parts")` is a compatibility
shortcut on Viewer-created scenes. It creates the group and adds its children
for you. For indexed points, edges, or triangles displayed as one Scene
entry, create a `BufferGeometry` explicitly.
