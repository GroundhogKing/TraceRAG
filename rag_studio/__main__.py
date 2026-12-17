import sys

from PySide6.QtWidgets import QApplication

from .engine import AppConfig, Workspace
from .style import STYLESHEET
from .window import StudioWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("TraceRAG")
    app.setStyle("Fusion")
    app.setStyleSheet(STYLESHEET)
    window = StudioWindow(Workspace(AppConfig.load()))
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
