from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QVBoxLayout, QProgressBar
from .widgets import Stepper, label, panel, button, scroll_column
from .retrieval import Options, PRESETS, display_steps

FEATURES = (
    ("查询改写", "结合上文补全追问，适合「那它呢？」这类省略主语的问题。"),
    ("多查询检索", "最多检索四种表述，扩大覆盖范围，可能增加耗时和无关结果。"),
    ("重排序", "由本地 BGE 模型复核候选片段的相关性，会增加 CPU 开销。"),
)


PRESET_HINTS = {
    "快速": "仅使用混合检索，关闭查询改写、多查询检索和重排序。",
    "均衡": "开启查询改写和重排序，适合日常问答和连续追问。",
    "深度": "开启全部三项优化，适合需要从多个角度查找资料的问题。",
}


class SettingsDialog(QDialog):
    def __init__(self, parent, options):
        super().__init__(parent)
        self.setWindowTitle("检索设置")
        self.setFixedWidth(520)
        box = QVBoxLayout(self)
        box.setContentsMargins(24, 22, 24, 22)
        box.setSpacing(13)
        box.addWidget(label("检索策略", "title"))
        box.addWidget(label("始终启用语义检索与 BM25，通过 RRF 合并两路结果。", "muted"))
        row = QHBoxLayout()
        self.presets = {}
        for name, values in PRESETS.items():
            btn = button(name, role="choice", hint=PRESET_HINTS[name])
            btn.setCheckable(True)
            btn.clicked.connect(lambda _, v=values: self.apply(v))
            row.addWidget(btn)
            self.presets[name] = btn
        self.custom = label("", "notice")
        row.addWidget(self.custom)
        box.addLayout(row)
        self.flags = []
        for name, hint in FEATURES:
            card = panel("card")
            row = QHBoxLayout(card)
            row.setContentsMargins(15, 13, 15, 13)
            title = label(name, "subhead")
            help_icon = label("?", "featureHelp")
            help_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
            help_icon.setFixedSize(18, 18)
            help_icon.setCursor(Qt.CursorShape.WhatsThisCursor)
            help_icon.setAccessibleName(f"{name}说明")
            row.addWidget(title)
            row.addWidget(help_icon)
            row.addStretch(1)
            flag = button("", role="choice")
            for widget in (card, title, help_icon, flag):
                widget.setToolTip(hint)
                widget.setToolTipDuration(10000)
            flag.setAccessibleDescription(hint)
            flag.setCheckable(True)
            flag.setFixedWidth(70)
            flag.setAccessibleName(name)
            flag.clicked.connect(self.sync)
            self.flags.append(flag)
            row.addWidget(flag)
            box.addWidget(card)
        row = QHBoxLayout()
        row.addWidget(label("最多返回片段数"), 1)
        self.count = Stepper(1, 8, options.k)
        row.addWidget(self.count)
        box.addLayout(row)
        box.addWidget(label("开启任一查询优化后，会额外请求一次模型", "fine", True))
        actions = QHBoxLayout()
        actions.addStretch()
        cancel = button("取消")
        cancel.clicked.connect(self.reject)
        save = button("保存设置", "sliders", "primary")
        save.clicked.connect(self.accept)
        actions.addWidget(cancel)
        actions.addWidget(save)
        box.addLayout(actions)
        self.apply((options.rewrite, options.multi, options.rerank))

    def apply(self, values):
        for flag, value in zip(self.flags, values):
            flag.setChecked(value)
        self.sync()

    def options(self):
        return Options(*(f.isChecked() for f in self.flags), self.count.value())

    def sync(self):
        name = self.options().preset
        for flag in self.flags:
            flag.setText("开启" if flag.isChecked() else "关闭")
        for preset, btn in self.presets.items():
            btn.setChecked(name == preset)
        self.custom.setText("自定义" if name == "自定义" else "")


class TraceDialog(QDialog):
    def __init__(self, parent, trace):
        super().__init__(parent)
        self.setWindowTitle("检索过程")
        self.resize(610, 680)
        box = QVBoxLayout(self)
        box.setContentsMargins(23, 20, 23, 18)
        box.setSpacing(10)
        top = QHBoxLayout()
        top.addWidget(label("检索过程", "title"), 1)
        top.addWidget(label(f"总耗时  {trace['ms']:,.1f} ms", "subhead"))
        box.addLayout(top)
        cfg = trace["options"]
        flags = [name for (name, _), key in zip(FEATURES, ("rewrite", "multi", "rerank")) if cfg[key]]
        prompt = trace.get("prompt")
        if prompt and prompt["mode"] == "free":
            box.addWidget(label("自由问答 · 跳过检索", "notice"))
        else:
            box.addWidget(label(f"{trace['preset']}   /   {' · '.join(flags) or '仅混合检索'}   /   Top {cfg['k']}", "notice"))
        area, items = scroll_column()
        items.setContentsMargins(0, 4, 10, 6)
        items.setSpacing(10)
        box.addWidget(area, 1)
        items.addWidget(label("范围  " + trace["scope"], "fine", True))
        for i, stage in enumerate(display_steps(trace), 1):
            card = panel("card")
            col = QVBoxLayout(card)
            col.setContentsMargins(14, 11, 14, 12)
            row = QHBoxLayout()
            row.addWidget(label(f"0{i}    {stage['title']}", "subhead"), 1)
            if stage.get("status"):
                row.addWidget(label(stage["status"], "notice"))
            timing = stage.get("timing", "")
            if stage["ms"] is not None:
                timing = f"{timing}  {stage['ms']:,.2f} ms".strip()
            if timing:
                row.addWidget(label(timing, "fine"))
            col.addLayout(row)
            if stage["ms"] is not None:
                bar = QProgressBar()
                bar.setTextVisible(False)
                bar.setFixedHeight(5)
                bar.setRange(0, 1000)
                bar.setValue(min(1000, round(1000 * stage["ms"] / max(0.01, trace["ms"]))))
                col.addWidget(bar)
            detail = label(stage["detail"], "muted", True)
            detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            col.addWidget(detail)
            items.addWidget(card)
        if prompt:
            toggle = button("查看系统提示词 · " + prompt["name"], "document", "tag")
            toggle.setCheckable(True)
            snapshot = label(prompt["system"], "muted", True)
            snapshot.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            snapshot.hide()
            toggle.toggled.connect(snapshot.setVisible)
            items.addWidget(toggle)
            items.addWidget(snapshot)
        if trace["ranks"]:
            items.addWidget(label("入选片段  ·  融合排名 → 最终排名", "subhead"))
            for i, hit in enumerate(trace["ranks"], 1):
                score = f"    BGE {hit['score']:.2f}" if hit["score"] is not None else ""
                items.addWidget(label(f"#{hit['before']} → #{i}    {hit['name']} · 片段 {hit['chunk']}    RRF {hit['rrf']:.5f}{score}", "fine", True))
        close = button("完成", role="primary")
        close.clicked.connect(self.accept)
        box.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)

