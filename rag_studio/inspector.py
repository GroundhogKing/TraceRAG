from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QVBoxLayout, QProgressBar
from .widgets import Stepper, help_icon, label, panel, button, scroll_column
from .fusion_ui import FusionControls
from .rankings import show_candidates
from .retrieval import Options, METHODS, PRESETS, display_steps

FEATURES = (
    ("查询改写", "结合上文补全追问中的指代，让检索时的含义更明确。\n"
                 "例如，刚问过备份策略，再问「它保留多久？」时，\n"
                 "可改写为「备份文件保留多久？」。不改变你发出的原问题。"),
    ("多查询检索", "用不同说法或子问题分别检索，含主查询最多 4 条。\n"
                   "例如「如何提高速度和降低费用」可拆成性能、成本两问。\n"
                   "按各次排名合并去重，能扩大覆盖范围，也可能增加耗时。"),
    ("重排序", "每路召回最多 2 × K 条，融合去重后 BGE 最多重排 2 × K 条。\n"
               "按相关性得分从高到低选取前 K 条，候选不足时全部返回。\n"
               "适合关键词相近但含义不同的资料，会增加 CPU 耗时。"),
)


PRESET_HINTS = {
    "快速": "关闭查询改写、多查询检索和重排序。",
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
        box.setSpacing(9)
        box.addWidget(label("检索策略", "title"))
        self.methods = {}
        methods = QHBoxLayout()
        for key, name in METHODS.items():
            choice = button(name, role="choice")
            choice.setCheckable(True)
            choice.clicked.connect(lambda _, k=key: self.select_method(k))
            self.methods[key] = choice
            methods.addWidget(choice)
        box.addLayout(methods)
        self.method = options.method
        self.methods[self.method].setChecked(True)
        box.addWidget(label("切换到单路检索时关闭全部优化，可按需重新开启。", "muted"))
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
            row.setContentsMargins(15, 8, 15, 8)
            title = label(name, "subhead")
            row.addWidget(title)
            row.addWidget(help_icon(name, hint))
            row.addStretch(1)
            flag = button("", role="choice")
            for widget in (card, title, flag):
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
        self.fusion = FusionControls(options)
        box.addWidget(self.fusion)
        self.fusion.setVisible(self.method == "hybrid")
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
        self.fusion.changed.connect(lambda: save.setEnabled(self.fusion.valid))
        save.clicked.connect(self.accept)
        actions.addWidget(cancel)
        actions.addWidget(save)
        box.addLayout(actions)
        self.apply((options.rewrite, options.multi, options.rerank))

    def select_method(self, key):
        if self.method != key and key != "hybrid":
            self.apply(PRESETS["快速"])
        self.method = key
        if not self.fusion.valid:
            self.fusion.reset()
        self.fusion.setVisible(key == "hybrid")
        self.adjustSize()
        for method, btn in self.methods.items():
            btn.setChecked(method == key)

    def apply(self, values):
        for flag, value in zip(self.flags, values):
            flag.setChecked(value)
        self.sync()

    def options(self):
        return Options(*(f.isChecked() for f in self.flags), self.count.value(), self.method, **self.fusion.values())

    def sync(self):
        name = Options(*(flag.isChecked() for flag in self.flags)).preset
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
        if trace.get("path"):
            candidates = button("候选排名", role="tag")
            candidates.clicked.connect(lambda: show_candidates(self, trace["path"], trace["queries"],
                                                               trace["options"]["k"]))
            top.addWidget(candidates)
        if "ttft_ms" in trace:
            top.addWidget(label(f"首字延迟  {trace['ttft_ms']:,.1f} ms", "subhead"))
        top.addWidget(label(f"总耗时  {trace['ms']:,.1f} ms", "subhead"))
        box.addLayout(top)
        cfg = trace["options"]
        flags = [name for (name, _), key in zip(FEATURES, ("rewrite", "multi", "rerank")) if cfg[key]]
        prompt = trace.get("prompt")
        if prompt and prompt["mode"] == "free":
            box.addWidget(label("自由问答 · 跳过检索", "notice"))
        else:
            method = METHODS[cfg.get("method", "hybrid")]
            box.addWidget(label(f"{method}   /   {' · '.join(flags) or '无优化'}   /   Top {cfg['k']}", "notice"))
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
            initial = "融合排名" if trace["ranks"][0]["rrf"] is not None else "初始排名"
            items.addWidget(label(f"入选片段  ·  {initial} → 最终排名", "subhead"))
            for i, hit in enumerate(trace["ranks"], 1):
                score = f"    BGE {hit['score']:.2f}" if hit["score"] is not None else ""
                rrf = f"    RRF {hit['rrf']:.5f}" if hit["rrf"] is not None else ""
                items.addWidget(label(f"#{hit['before']} → #{i}    {hit['name']} · 片段 {hit['chunk']}{rrf}{score}", "fine", True))
        close = button("完成", role="primary")
        close.clicked.connect(self.accept)
        box.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)

