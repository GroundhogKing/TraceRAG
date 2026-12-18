"""Shared controls for hybrid search and retrieval tests."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from .retrieval import Options
from .widgets import Stepper, WeightStepper, button, help_icon, label


class FusionControls(QWidget):
    changed = Signal()

    def __init__(self, options, *, explain=False):
        super().__init__()
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(6)
        title = QHBoxLayout()
        title.addWidget(label("加权 RRF", "subhead"))
        title.addWidget(help_icon("加权 RRF",
            "两路权重只看比例，无需相加等于 1。设为 0 可停用该路。\n"
            "C 越小，靠前的排名越有优势；C 越大，两路共同召回越重要。\n"
            "多查询时，每条查询分别计分后累加。仅影响混合检索。"))
        title.addStretch()
        reset = button("恢复默认", role="quiet")
        reset.setAutoDefault(False)
        reset.clicked.connect(self.reset)
        title.addWidget(reset)
        box.addLayout(title)
        self.bm25 = WeightStepper("BM25 权重", options.bm25_weight)
        self.dense = WeightStepper("向量权重", options.dense_weight)
        self.constant = Stepper(0, 999, options.rrf_c, "RRF 常数 C")
        fields = QHBoxLayout()
        fields.setSpacing(8)
        for widget in (self.bm25, self.dense, self.constant):
            col = QVBoxLayout()
            col.setSpacing(4)
            col.addWidget(label(widget.accessibleName(), "section"), alignment=Qt.AlignmentFlag.AlignCenter)
            col.addWidget(widget, alignment=Qt.AlignmentFlag.AlignCenter)
            fields.addLayout(col)
            widget.valueChanged.connect(self.refresh)
        box.addLayout(fields)
        self.formula = label("", "notice", True)
        box.addWidget(self.formula)
        if explain:
            box.addWidget(label("排名从 1 开始，未召回的项计 0，多查询逐次累加。\n"
                                "C 越小，前几名的优势越大。仅影响本次混合检索。", "fine", True))
        self.explain = explain
        self.refresh()

    def reset(self):
        defaults = Options()
        self.bm25.setValue(defaults.bm25_weight)
        self.dense.setValue(defaults.dense_weight)
        self.constant.setValue(defaults.rrf_c)

    def values(self):
        return dict(bm25_weight=self.bm25.value(), dense_weight=self.dense.value(),
                    rrf_c=self.constant.value())

    def refresh(self):
        b, d, c = self.bm25.value(), self.dense.value(), self.constant.value()
        self.valid = bool(b or d)
        if not self.valid:
            text = "请至少为一路检索设置大于 0 的权重。"
        elif self.explain:
            text = f"得分 = {b:g} / ({c} + BM25 排名) + {d:g} / ({c} + 向量排名)"
        else:
            text = ""
        self.formula.setText(text)
        self.formula.setVisible(bool(text))
        self.changed.emit()
