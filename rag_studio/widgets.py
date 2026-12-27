from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap, QTextDocument
from PySide6.QtWidgets import QComboBox, QListView, QSpinBox, QDoubleSpinBox, QFrame, QLabel, QPlainTextEdit, QPushButton, QScrollArea, QTextBrowser, QVBoxLayout, QWidget

ACCENT = "#5b47c4"


def icon(name: str, color: str = ACCENT, size: int = 18) -> QIcon:
    pixmap = QPixmap(48, 48)
    pixmap.setDevicePixelRatio(48 / size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / 24, size / 24)
    painter.setPen(QPen(QColor(color), 1.65, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))

    def line(*points: tuple[float, float]):
        path = QPainterPath(QPointF(*points[0]))
        for point in points[1:]:
            path.lineTo(*point)
        painter.drawPath(path)

    if name == "logo":
        line((4, 8), (12, 4), (20, 8), (12, 12), (4, 8))
        line((4, 12), (12, 16), (20, 12))
        line((4, 16), (12, 20), (20, 16))
    elif name == "minus":
        line((5, 12), (19, 12))
    elif name == "plus":
        line((12, 5), (12, 19))
        line((5, 12), (19, 12))
    elif name == "chat":
        line((4, 5), (20, 5), (20, 16), (10, 16), (5, 20), (5, 16), (4, 16), (4, 5))
        line((8, 9), (16, 9))
        line((8, 12), (13, 12))
    elif name == "evaluation":
        line((4, 4), (4, 20), (21, 20))
        for x, y in ((9, 12), (14, 6), (19, 9)):
            line((x, y), (x, 16))
    elif name == "library":
        painter.drawRoundedRect(QRectF(4, 5, 5, 14), 1, 1)
        painter.drawRoundedRect(QRectF(10, 5, 5, 14), 1, 1)
        line((17, 5), (21, 18))
    elif name == "document":
        line((6, 3), (14, 3), (18, 7), (18, 21), (6, 21), (6, 3))
        line((14, 3), (14, 7), (18, 7))
        line((9, 12), (15, 12))
        line((9, 16), (15, 16))
    elif name == "upload":
        line((12, 15), (12, 4), (8, 8))
        line((12, 4), (16, 8))
        line((5, 14), (5, 19), (19, 19), (19, 14))
    elif name == "send":
        line((12, 19), (12, 5), (6, 11))
        line((12, 5), (18, 11))
    elif name == "search":
        painter.drawEllipse(QRectF(4, 4, 12, 12))
        line((14, 14), (20, 20))
    elif name == "spark":
        line((12, 3), (14.7, 9.3), (21, 12), (14.7, 14.7), (12, 21),
             (9.3, 14.7), (3, 12), (9.3, 9.3), (12, 3))
    elif name == "api":
        line((7, 6), (2, 12), (7, 18))
        line((17, 6), (22, 12), (17, 18))
        line((14, 3), (10, 21))
    elif name == "server":
        for y in (4, 14):
            painter.drawRoundedRect(QRectF(3, y, 18, 6), 1.5, 1.5)
            line((6, y + 3), (8, y + 3))
    elif name == "sliders":
        line((4, 7), (8, 7))
        line((12, 7), (20, 7))
        line((4, 17), (13, 17))
        line((17, 17), (20, 17))
        painter.drawEllipse(QRectF(8, 5, 4, 4))
        painter.drawEllipse(QRectF(13, 15, 4, 4))
    elif name == "arrow":
        line((6, 12), (18, 12), (13, 7))
        line((18, 12), (13, 17))
    painter.end()
    return QIcon(pixmap)


def label(text: str, role: str = "", wrap: bool = False) -> QLabel:
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(wrap)
    widget.setObjectName(role)
    return widget


def help_icon(name: str, hint: str) -> QLabel:
    icon = label("?", "featureHelp")
    icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
    icon.setFixedSize(18, 18)
    icon.setCursor(Qt.CursorShape.WhatsThisCursor)
    icon.setAccessibleName(f"{name}说明")
    icon.setAccessibleDescription(hint)
    icon.setToolTip(hint)
    icon.setToolTipDuration(10000)
    return icon


def button(text: str, name: str = "", role: str = "", hint: str = "") -> QPushButton:
    widget = QPushButton(text)
    widget.setObjectName(role)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    if name:
        color = "#ffffff" if role in {"primary", "send"} else ACCENT
        widget.setIcon(icon(name, color))
        widget.setIconSize(QSize(17, 17))
    if hint:
        widget.setToolTip(hint)
        widget.setAccessibleName(hint)
    return widget


def symbol(name: str, size: int, edge: int, background: str = "#efedff", color: str = ACCENT) -> QLabel:
    widget = QLabel()
    widget.setFixedSize(edge, edge)
    widget.setAlignment(Qt.AlignmentFlag.AlignCenter)
    widget.setStyleSheet(f"background: {background}; border-radius: {edge // 4}px;")
    widget.setPixmap(icon(name, color, size).pixmap(QSize(size, size)))
    return widget


def panel(role: str) -> QFrame:
    frame = QFrame()
    frame.setObjectName(role)
    return frame


def scroll_column() -> tuple[QScrollArea, QVBoxLayout]:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    body = QWidget()
    body.setObjectName("scrollBody")
    layout = QVBoxLayout(body)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setAlignment(Qt.AlignmentFlag.AlignTop)
    area.setWidget(body)
    return area, layout


def clear_widgets(layout: QVBoxLayout):
    while layout.count():
        widget = layout.takeAt(0).widget()
        if widget is not None:
            widget.hide()
            widget.deleteLater()


class QuestionEdit(QPlainTextEdit):
    submit = Signal()
    focus_changed = Signal(bool)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if not event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                event.accept()
                self.submit.emit()
                return
        super().keyPressEvent(event)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.focus_changed.emit(True)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.focus_changed.emit(False)


class AnswerView(QTextBrowser):
    def __init__(self, text: str, markdown: bool):
        super().__init__()
        self.setObjectName("answer")
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(1)
        self.set_content(text, markdown)
        self.document().documentLayout().documentSizeChanged.connect(self.resize_to_text)
        self.resize_to_text()

    def set_content(self, text, markdown=True):
        if markdown:
            flags = QTextDocument.MarkdownFeature
            # Render model text without HTML or embedded image resources.
            safe_text = text.replace("![", "[")
            self.document().setMarkdown(safe_text, flags.MarkdownDialectGitHub | flags.MarkdownNoHTML)
        else:
            self.setPlainText(text)

    def resize_to_text(self, *_args):
        height = int(self.document().size().height()) + 4
        if height != self.height() or self.minimumHeight() != height:
            self.setFixedHeight(height)


class SelectBox(QComboBox):
    def __init__(self, glyph):
        super().__init__()
        self.glyph = icon(glyph, size=17)
        self.setFixedHeight(36)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        view = QListView()
        view.setObjectName("selectMenu")
        view.setCursor(Qt.CursorShape.PointingHandCursor)
        view.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setView(view)

    def showPopup(self):
        self.view().setMinimumWidth(max(self.width(), min(400, self.view().sizeHintForColumn(0) + 40)))
        super().showPopup()
        self.update()

    def hidePopup(self):
        super().hidePopup()
        self.update()

    def paintEvent(self, event):
        active = self.view().isVisible()
        hover = self.underMouse() and self.isEnabled()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.isEnabled():
            painter.setOpacity(0.55)
        border = "#9b89ef" if self.hasFocus() or active else "#cfc6f8" if hover else "#e2def6"
        painter.setPen(QPen(QColor(border), 1))
        painter.setBrush(QColor("#efebff" if active or hover else "#f7f6ff"))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 11, 11)
        mid = self.height() // 2
        self.glyph.paint(painter, 10, mid - 8, 16, 16)
        rect = self.rect().adjusted(33, 0, -31, 0)
        text = self.currentText() or self.placeholderText()
        painter.setPen(QColor("#483b84" if self.currentIndex() >= 0 else "#77728f"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                         painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideMiddle, rect.width()))
        painter.translate(self.width() - 17, mid)
        if active:
            painter.rotate(180)
        painter.setPen(QPen(QColor(ACCENT), 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(-4, -1.5), QPointF(0, 2.5))
        painter.drawLine(QPointF(0, 2.5), QPointF(4, -1.5))
        painter.end()


class _StepControls:
    def configure(self, minimum, maximum, value, name, width):
        self.setObjectName("stepper")
        self.setAccessibleName(name)
        self.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setRange(minimum, maximum)
        self.setValue(value)
        self.setFixedSize(width, 38)
        self.minus = self._control("minus", "减少" + name, self.stepDown, 4)
        self.plus = self._control("plus", "增加" + name, self.stepUp, width - 34)
        self.valueChanged.connect(self.sync)
        self.sync()

    def _control(self, name, hint, callback, x):
        control = button("", name, "step", hint)
        control.setParent(self)
        control.setGeometry(x, 4, 30, 30)
        control.setAutoDefault(False)
        control.setAutoRepeat(True)
        control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        control.clicked.connect(callback)
        return control

    def sync(self):
        self.minus.setEnabled(self.value() > self.minimum())
        self.plus.setEnabled(self.value() < self.maximum())


class Stepper(_StepControls, QSpinBox):
    def __init__(self, minimum, maximum, value, name="最多返回片段数", *, width=116):
        super().__init__()
        self.configure(minimum, maximum, value, name, width)


class WeightStepper(_StepControls, QDoubleSpinBox):
    def __init__(self, name, value):
        super().__init__()
        self.setDecimals(2)
        self.setSingleStep(0.1)
        self.configure(0, 99.99, value, name, 128)
