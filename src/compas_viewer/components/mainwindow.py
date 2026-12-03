from typing import TYPE_CHECKING

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QMainWindow

from compas_viewer.components.component import Component

if TYPE_CHECKING:
    from PySide6.QtGui import QCloseEvent


class _MainWindowWidget(QMainWindow):
    closed = Signal()

    def closeEvent(self, event: "QCloseEvent") -> None:  # noqa: N802
        super().closeEvent(event)
        if event.isAccepted():
            self.closed.emit()


class MainWindow(Component):
    """Wrap the viewer's main Qt window."""

    def __init__(self) -> None:
        super().__init__()
        self.widget = _MainWindowWidget()
        self.title = self.viewer.config.window.title

    @property
    def title(self) -> str:
        """str: The base title of the main window."""
        return self._title

    @title.setter
    def title(self, title: str) -> None:
        self._title = title
        self.widget.setWindowTitle(title)

    def resize(self, w: int, h: int) -> None:
        """Resize the main window.

        Parameters
        ----------
        w
            Window width in pixels.
        h
            Window height in pixels.

        """
        self.widget.resize(w, h)
        rect = self.viewer.app.primaryScreen().availableGeometry()
        x = round(0.5 * (rect.width() - w))
        y = round(0.5 * (rect.height() - h))
        self.widget.setGeometry(x, y, w, h)
