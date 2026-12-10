# Camera Controls

Set the initial camera and side-dock visibility through `Config`, then use
the **Camera** section of the modeless **Viewer Settings** window to change the
live camera vectors. **View → Viewer Settings…** opens the window, and the
Camera Settings command focuses the Camera section. The example opens the
Camera section when it starts. Its side-dock sliders bind to the same vectors
through `viewer.camera` and redraw the active viewport when edited.

```python
--8<-- "docs/examples/ui/camera.py"
```
