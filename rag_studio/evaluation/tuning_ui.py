"""Configure local parameter search and review completed runs."""
from threading import Event

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QHeaderView,
                               QMessageBox, QProgressBar, QTableWidget, QTableWidgetItem, QVBoxLayout)

from ..retrieval import Options
from ..widgets import label, panel
from .editor import command, selector
from .metrics import METRICS
from .tuning import WEIGHTS, CONSTANTS, CUTOFFS, SearchControl, grid, tune, history, read_run, delete_run


def describe(row):
    o = row["options"]
    state = "开启" if o["rerank"] else "关闭"
    return (f"BM25 {o['bm25_weight']:.1f}   /   向量 {o['dense_weight']:.1f}   ·   "
            f"C = {o['rrf_c']}   ·   Top {o['k']}   ·   重排{state}")


class TuningSetup(QDialog):
    def __init__(self, page):
        super().__init__(page)
        self.page = page
        self.base = page.host.options
        self.setWindowTitle("自动调优")
        self.resize(840, 535)
        box = QVBoxLayout(self)
        box.setContentsMargins(22, 18, 22, 18)
        box.setSpacing(12)
        head = QHBoxLayout()
        head.addWidget(label("自动调优", "title"), 1)
        self.records = command("调优记录", self.show_history, "tag", "document")
        self.records.setEnabled(bool(history(page.store)))
        head.addWidget(self.records)
        box.addLayout(head)
        fields = QHBoxLayout()
        self.dataset = selector("测试数据集", "library")
        for d in page.datasets:
            self.dataset.addItem(f"{d['name']}  ·  {d['total']} 题", d["id"])
        self.dataset.setCurrentIndex(self.dataset.findData(page.key))
        self.dataset.setPlaceholderText("请先在测试中心加载数据集")
        fields.addWidget(self.dataset, 2)
        self.algorithm = selector("搜索算法", "sliders")
        self.algorithm.addItem("爬山搜索", "hill")
        self.algorithm.addItem("网格搜索", "grid")
        fields.addWidget(self.algorithm, 1)
        fields.addWidget(label("优化目标", "section"))
        self.objective = selector("优化目标", "evaluation")
        for name in METRICS:
            self.objective.addItem(name + "@K", name)
        self.objective.setCurrentIndex(self.objective.findData("NDCG"))
        fields.addWidget(self.objective, 1)
        box.addLayout(fields)
        self.scope = label("", "muted", True)
        box.addWidget(self.scope)
        frame = panel("card")
        self.space = QVBoxLayout(frame)
        self.space.setContentsMargins(16, 14, 16, 14)
        self.space.setSpacing(11)
        bar = QHBoxLayout()
        bar.addWidget(label("参数范围  ·  可多选", "subhead"), 1)
        bar.addWidget(command("精简搜索", lambda: self.preset(True)))
        bar.addWidget(command("全部组合", lambda: self.preset(False)))
        self.space.addLayout(bar)
        self.groups = []
        self.add_choices("BM25 占比", WEIGHTS, lambda n: f"{n/10:.1f}")
        self.space.addWidget(label("向量占比 = 1 − BM25 占比。单查询只启用一路时，等价的 C 值自动合并。", "fine"))
        self.add_choices("RRF 常数 C", CONSTANTS, str)
        self.add_choices("Top K", CUTOFFS, str)
        self.add_choices("重排序", (False, True), lambda enabled: "开启" if enabled else "关闭")
        box.addWidget(frame, 1)
        self.estimate = label("", "notice", True)
        box.addWidget(self.estimate)
        self.hint = label("", "fine", True)
        box.addWidget(self.hint)
        actions = QHBoxLayout()
        actions.addWidget(label("本地搜索 · 可暂停查看参数 · 不调用在线模型", "muted"))
        actions.addStretch()
        actions.addWidget(command("取消", self.reject, ""))
        self.start = command("开始调优", self.accept, "primary")
        actions.addWidget(self.start)
        box.addLayout(actions)
        self.dataset.currentIndexChanged.connect(self.load)
        self.algorithm.currentIndexChanged.connect(self.refresh)
        self.objective.currentIndexChanged.connect(self.refresh)
        self.load()

    def add_choices(self, title, values, caption):
        row = QHBoxLayout()
        name = label(title, "section")
        name.setFixedWidth(94)
        row.addWidget(name)
        group = {}
        for value in values:
            btn = command(caption(value), self.refresh, "choice")
            btn.setCheckable(True)
            btn.setChecked(True)
            btn.setAccessibleName(title + " " + caption(value))
            row.addWidget(btn, 1)
            group[value] = btn
        self.groups.append(group)
        self.space.addLayout(row)

    def preset(self, small):
        for group, subset in zip(self.groups, ((0, 5, 10), (10, 60), (1, 3, 5), (False, True))):
            for value, btn in group.items():
                btn.setChecked(not small or value in subset)
        self.refresh()

    def load(self):
        key = self.dataset.currentData()
        meta = self.page.store.benchmark(key) if key else None
        rows = self.page.store.snapshot(key)["questions"] if key else []
        self.count = sum(bool(q["evidence"]) for q in rows)
        corpus = f"独立基准库 · {len(meta['catalog'])} 篇" if meta else "全部个人资料"
        self.scope.setText(f"{corpus}   ·   已标注 {self.count} 题   ·   混合检索   ·   "
                           f"本地改写{'开' if self.base.rewrite else '关'}   ·   多查询{'开' if self.base.multi else '关'}")
        self.refresh()

    def refresh(self):
        choices = [[v for v, b in group.items() if b.isChecked()] for group in self.groups]
        self.options = grid(self.base, *choices)
        self.start.setEnabled(bool(self.options and self.count))
        if not self.count:
            self.estimate.setText("请先加载内置数据集或选择已标注的自定义数据集。")
        elif not self.options:
            self.estimate.setText("每项参数至少选择一个值。")
        else:
            n = self.count // 5
            self.estimate.setText(f"候选范围 {len(self.options):,} 组   ·   预计搜索 {self.count-n} 题、留出验证 {n} 题"
                                  "   ·   每个 K 独立取 2K 候选")
        hint = ("从对照配置出发，每轮选择提升最大的相邻配置。无提升即停止，可能只找到局部最优。"
                if self.algorithm.currentData() == "hill" else "逐组评估全部候选配置。开启重排耗时较长，建议先用快速集。")
        self.hint.setText(hint + "召回率和命中率通常偏向较大的 K。")

    def show_history(self):
        dialog = TuningResults(self.page, parent=self)
        if dialog.exec():
            self.reject()
        dialog.deleteLater()
        self.records.setEnabled(bool(history(self.page.store)))


class TuningResults(QDialog):
    def __init__(self, page, key=None, parent=None):
        super().__init__(parent or page)
        self.page = page
        self.setWindowTitle("调优记录")
        self.resize(940, 615)
        box = QVBoxLayout(self)
        box.setContentsMargins(20, 18, 20, 18)
        box.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(label("调优结果", "title"))
        self.runs = selector("历史调优", "evaluation")
        head.addWidget(self.runs, 1)
        box.addLayout(head)
        self.info = label("", "muted", True)
        box.addWidget(self.info)
        card = panel("card")
        summary = QVBoxLayout(card)
        summary.setContentsMargins(16, 12, 16, 12)
        self.best = label("", "subhead", True)
        self.baseline = label("", "fine", True)
        self.check = label("", "notice", True)
        for field in (self.best, self.baseline, self.check):
            summary.addWidget(field)
        box.addWidget(card)
        self.table = QTableWidget(0, 10)
        self.table.setHorizontalHeaderLabels(["BM25", "向量", "C", "Top K", "重排", *METRICS])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setShowGrid(False)
        self.table.setStyleSheet("""
            QTableWidget {background:white; color:#353450; border:1px solid #e5e5f3; border-radius:9px;
                selection-background-color:#eae6ff; selection-color:#4939a4;}
            QHeaderView::section {background:#f0effb; color:#504582; border:0; padding:6px; font-size:12px;}
        """)
        box.addWidget(self.table, 1)
        box.addWidget(label("表格显示搜索集均值。应用将更新问答的全局混合检索设置，含查询改写与多查询开关。", "fine", True))
        actions = QHBoxLayout()
        actions.addWidget(command("删除记录", self.remove))
        actions.addStretch()
        actions.addWidget(command("关闭", self.reject, ""))
        actions.addWidget(command("应用所选参数", self.apply_selected, "primary"))
        box.addLayout(actions)
        self.runs.currentIndexChanged.connect(self.load)
        self.reload(key)

    def reload(self, key=None):
        self.runs.blockSignals(True)
        self.runs.clear()
        for run in history(self.page.store):
            self.runs.addItem(f"{run['dataset']}   ·   {run['objective']}   ·   {run['stamp']}", run["id"])
        self.runs.setCurrentIndex(max(0, self.runs.findData(key)))
        self.runs.blockSignals(False)
        if self.runs.count():
            self.load()
        else:
            self.reject()

    def load(self):
        data = read_run(self.page.store, self.runs.currentData())
        self.rows = data["rows"]
        metric = data["objective"]
        first, base = self.rows[0], self.rows[data["baseline"]]
        o = first["options"]
        method = "爬山" if data.get("method") == "hill" else "网格"
        self.info.setText(f"{method} · 已评估 {len(self.rows):,}/{data.get('space', len(self.rows)):,} 组"
                          f"   ·   搜索 {len(data['train'])} 题   ·   验证 {len(data['holdout']) if first['validation'] else 0} 题"
                          f"   ·   跳过 {len(data['skipped'])} 题   ·   {data['seconds']:.1f} 秒"
                          f"   ·   改写{'开' if o['rewrite'] else '关'} / 多查询{'开' if o['multi'] else '关'}")
        self.best.setText(f"搜索首位   {metric} {first['metrics'][metric]:.4f}    ·    " + describe(first))
        self.baseline.setText(f"对照配置   {metric} {base['metrics'][metric]:.4f}    ·    " + describe(base))
        if data.get("early"):
            self.check.setText("提前结束 · 仅保存完整评估的配置，未完成留出验证。")
        elif first["validation"]:
            a, b = first["validation"][metric], base["validation"][metric]
            self.check.setText(f"留出验证   {metric}@K    对照 {b:.4f} → 首位 {a:.4f}   （{a-b:+.4f}）"
                               + ("   验证分数下降，请谨慎应用。" if a < b else ""))
        else:
            self.check.setText("有效题少于 5 道，仅展示搜索结果，没有独立验证。")
        self.table.setRowCount(len(self.rows))
        for i, row in enumerate(self.rows):
            o = row["options"]
            values = [f"{o['bm25_weight']:.1f}", f"{o['dense_weight']:.1f}", str(o["rrf_c"]),
                      str(o["k"]), "开" if o["rerank"] else "关"]
            for j, value in enumerate(values + [f"{row['metrics'][m]:.4f}" for m in METRICS]):
                cell = QTableWidgetItem(value)
                cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if j == 5 + METRICS.index(metric):
                    font = cell.font()
                    font.setBold(True)
                    cell.setFont(font)
                self.table.setItem(i, j, cell)
        self.table.selectRow(0)
        self.table.scrollToTop()

    def apply_selected(self):
        i = self.table.currentRow()
        if i >= 0 and self.page.host.apply_options(Options(**self.rows[i]["options"])):
            self.page.host.status.setText("已应用调优参数")
            self.accept()

    def remove(self):
        if QMessageBox.question(self, "删除调优记录", "确定删除当前调优记录？") == QMessageBox.StandardButton.Yes:
            delete_run(self.page.store, self.runs.currentData())
            self.reload()


class TuningProgress(QDialog):
    advanced = Signal(int, int, str)
    paused = Signal(object)

    def __init__(self, host):
        super().__init__(host)
        self.setWindowTitle("自动调优")
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setMinimumWidth(620)
        self.stop = Event()
        self.control = SearchControl(self.paused.emit)
        self.advanced.connect(self.update_step)
        self.paused.connect(self.show_pause)
        box = QVBoxLayout(self)
        box.setContentsMargins(22, 20, 22, 20)
        box.setSpacing(14)
        self.title = label("正在核验证据…", "subhead")
        box.addWidget(self.title)
        self.bar = QProgressBar()
        self.bar.setFormat("本组 %v / %m 题")
        self.bar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.bar.setRange(0, 0)
        box.addWidget(self.bar)
        self.details = label("暂停后可查看当前参数和已完成配置中的最佳得分。", "muted", True)
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        box.addWidget(self.details)
        actions = QHBoxLayout()
        self.discard = command("取消调优", self.reject)
        actions.addWidget(self.discard)
        actions.addStretch()
        self.save = command("结束并保存", self.finish_early, "")
        self.save.hide()
        actions.addWidget(self.save)
        self.toggle = command("暂停", self.toggle_pause, "primary")
        actions.addWidget(self.toggle)
        box.addLayout(actions)

    def update_step(self, done, total, message):
        if not self.stop.is_set() and not self.control.pause.is_set():
            self.title.setText(message)
            self.bar.setMaximum(total)
            self.bar.setValue(done)

    def toggle_pause(self):
        if self.control.pause.is_set():
            self.save.hide()
            self.toggle.setText("暂停")
            self.title.setText("正在继续调优…")
            self.details.setText("暂停后可查看当前参数和已完成配置中的最佳得分。")
            self.control.pause.clear()
            self.adjustSize()
        else:
            self.toggle.setEnabled(False)
            self.title.setText("正在暂停，请等待当前检索或证据核验结束…")
            self.control.pause.set()

    def show_pause(self, state):
        if self.stop.is_set():
            return
        self.bar.setMaximum(state["total"])
        self.bar.setValue(state["done"])
        self.title.setText(f"已暂停 · {state['phase']} · 已完整评估 {state['completed']} 组")
        metric = state["objective"]
        if state["best"]:
            lines = [f"当前最佳   {metric} {state['score']:.4f}", describe({"options": state["best"]})]
        else:
            lines = ["首组尚未完成，暂无可比较的最佳得分。"]
        status = f"当前配置   {state['done']}/{state['total']} 题"
        if state["partial"] is not None and state["phase"] != "留出验证":
            status += f"   ·   已评估题目均值 {state['partial']:.4f}"
        lines.extend(["", status, describe({"options": state["current"]})])
        if state["best"]:
            lines.extend(["", "提前结束只保存完整配置，不保留未完成的验证结果。"])
        self.details.setText("\n".join(lines))
        self.save.setVisible(bool(state["best"]))
        self.toggle.setText("继续调优")
        self.toggle.setEnabled(True)
        self.adjustSize()

    def finish_early(self):
        self.save.setEnabled(False)
        self.toggle.setEnabled(False)
        self.discard.setEnabled(False)
        self.title.setText("正在保存已完成的配置…")
        self.control.finish.set()

    def reject(self):
        if not self.control.finish.is_set():
            self.stop.set()
            super().reject()


def launch_tuning(page, transfer):
    dialog = TuningSetup(page)
    if not dialog.exec():
        dialog.deleteLater()
        return
    host = page.host
    progress = TuningProgress(host)
    method = dialog.algorithm.currentData()
    args = (host.workspace, page.store, dialog.dataset.currentData(), dialog.options,
            dialog.objective.currentData(), progress.stop, progress.advanced.emit)
    dialog.deleteLater()
    progress.show()

    def finish(key=None, error=None):
        progress.hide()
        progress.deleteLater()
        if error:
            host.show_notice("调优失败", error)
        elif key is None:
            host.status.setText("已取消调优，未保存未完成的搜索")
        else:
            results = TuningResults(page, key)
            results.exec()
            results.deleteLater()

    host.start_task("正在自动调优…", lambda: transfer(lambda: tune(*args, method=method, control=progress.control)),
                    finish, lambda msg: finish(error=msg))
