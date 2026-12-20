"""Configuration, progress and persisted retrieval results."""
from datetime import datetime
import sqlite3
from threading import Event

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QGridLayout, QHBoxLayout,
                               QHeaderView, QLineEdit, QMessageBox, QProgressDialog,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ..models import EMBEDDING_MODEL
from ..rankings import show_candidates
from .comparison import Comparison, describe_result
from ..fusion_ui import FusionControls
from ..retrieval import Options, rrf_term
from ..widgets import help_icon, label
from .editor import card, command, editor, listing, selector
from .experiments import (STRATEGIES, calls_per_question, delete_experiment,
                          history, report, run_experiment)
from .metrics import METRICS, result_at, summary


class Setup(QDialog):
    def __init__(self, page):
        super().__init__(page)
        self.setWindowTitle("新建检索测试")
        self.resize(880, 675)
        self.page = page
        box = QVBoxLayout(self)
        box.setContentsMargins(22, 18, 22, 18)
        box.setSpacing(12)
        box.addWidget(label("新建检索测试", "title"))
        top = QHBoxLayout()
        self.name = QLineEdit(datetime.now().strftime("检索测试 %m-%d %H:%M"))
        self.name.setMaxLength(80)
        self.name.setPlaceholderText("测试名称")
        self.datasets = selector("测试数据集", "library")
        for d in page.datasets:
            self.datasets.addItem(f"{d['name']}   ·   {d['total']} 题", d["id"])
        self.datasets.setCurrentIndex(self.datasets.findData(page.key))
        top.addWidget(self.name, 1)
        top.addWidget(self.datasets, 1)
        box.addLayout(top)
        self.coverage = label("", "muted", True)
        box.addWidget(self.coverage)
        columns = QHBoxLayout()
        box.addLayout(columns, 1)
        left, right = card(columns, 7), card(columns, 5)
        actions = QHBoxLayout()
        actions.addWidget(label("检索策略", "subhead"), 1)
        actions.addWidget(command("三组基线", lambda: self.choose(3)))
        actions.addWidget(command("全部消融", lambda: self.choose(10)))
        left.addLayout(actions)
        self.buttons = {}
        grid = QGridLayout()
        for i, strategy in enumerate(STRATEGIES):
            btn = command(strategy, self.refresh, "choice")
            btn.setCheckable(True)
            btn.setChecked(i < 3)
            grid.addWidget(btn, i // 2, i % 2)
            self.buttons[strategy] = btn
        left.addLayout(grid)
        self.fusion = FusionControls(page.host.options, explain=True)
        left.addWidget(self.fusion)
        self.fusion.changed.connect(self.refresh)
        left.addStretch()
        right.addWidget(label("Top K  ·  可多选", "subhead"))
        ks = QGridLayout()
        self.cutoffs = {}
        for k in range(1, 9):
            btn = command(str(k), self.refresh, "choice")
            btn.setCheckable(True)
            btn.setChecked(k in (1, 3, 5))
            ks.addWidget(btn, (k-1)//4, (k-1)%4)
            self.cutoffs[k] = btn
        right.addLayout(ks)
        right.addWidget(label("查询优化方式", "section"))
        self.planner = selector("查询优化方式", "sliders")
        self.planner.addItem("本地规则 · 无模型费用", False)
        if page.host.use_llm:
            self.planner.addItem(page.host.workspace.config.label, True)
        right.addWidget(self.planner)
        self.privacy = label("", "fine", True)
        right.addWidget(self.privacy)
        right.addWidget(label("融合示例  ·  单次查询", "section"))
        self.example = label("", "muted", True)
        right.addWidget(self.example)
        right.addStretch()
        right.addWidget(label("五项指标", "section"))
        right.addWidget(label("Recall、Precision、Hit Rate、MRR、NDCG", "muted", True))
        self.estimate = label("", "notice", True)
        box.addWidget(self.estimate)
        bottom = QHBoxLayout()
        bottom.addStretch()
        bottom.addWidget(command("取消", self.reject, ""))
        self.start = command("开始测试", self.accept, "primary")
        bottom.addWidget(self.start)
        box.addLayout(bottom)
        self.planner.currentIndexChanged.connect(self.refresh)
        self.datasets.currentIndexChanged.connect(self.load)
        self.name.textChanged.connect(self.refresh)
        self.load()

    def choose(self, count):
        for i, btn in enumerate(self.buttons.values()):
            btn.setChecked(i < count)
        self.refresh()

    def load(self):
        rows = self.page.store.snapshot(self.datasets.currentData())["questions"]
        self.count = sum(bool(q["evidence"]) for q in rows)
        meta = self.page.store.benchmark(self.datasets.currentData())
        self.documents = len(meta["catalog"]) if meta else len(self.page.host.entries)
        scope = "独立基准库 v" + meta["version"] if meta else "全部资料"
        self.coverage.setText(f"{scope}  ·  {self.documents} 份文档  ·  向量模型 {EMBEDDING_MODEL}    /    "
                              f"已标注 {self.count} 题，未标注 {len(rows)-self.count} 题。仅测试正式问题，运行前核验证据。")
        self.refresh()

    def refresh(self):
        self.strategies = [s for s, b in self.buttons.items() if b.isChecked()]
        self.ks = [k for k, b in self.cutoffs.items() if b.isChecked()]
        hybrid = any(STRATEGIES[s].method == "hybrid" for s in self.strategies)
        self.fusion.setEnabled(hybrid)
        if not hybrid:
            self.example.setText("选择任一混合策略后，可调整权重与常数。")
        elif not self.fusion.valid:
            self.example.setText("两路权重不能同时为 0。")
        else:
            b, d, c = self.fusion.bm25.value(), self.fusion.dense.value(), self.fusion.constant.value()
            first = rrf_term(b, 1, c)
            both = rrf_term(b, 10, c) + rrf_term(d, 10, c)
            if b and d:
                order = "两者同分" if abs(first - both) < 1e-12 else ("A 排在前面" if first > both else "B 排在前面")
                self.example.setText(f"A  仅 BM25 第 1 名    {first:.6f}\n"
                                     f"B  两路均为第 10 名    {both:.6f}\n"
                                     f"{order}，重排序前按得分从高到低排列。")
            else:
                self.example.setText("已停用权重为 0 的检索通道。仅使用" +
                                     (" BM25 " if b else "向量") + "检索。")
        calls = calls_per_question(self.strategies)
        self.online = bool(self.planner.currentData() and calls)
        self.planner.setEnabled(bool(calls))
        if self.online:
            self.privacy.setText(f"将问题发往 {self.page.host.workspace.config.url} 进行查询优化，可能计费。不发送证据和答案。")
        else:
            self.privacy.setText("使用本地检索，不请求模型或生成回答。启用模型问答后可选择模型优化查询。")
        self.start.setText("确认发送并测试" if self.online else "开始测试")
        ready = bool(self.name.text().strip() and self.documents and self.count and self.ks and self.strategies)
        self.start.setEnabled(ready and (not hybrid or self.fusion.valid))
        if not self.documents:
            self.estimate.setText("请先导入资料，或选择内置数据集。")
        elif not self.count:
            self.estimate.setText("请先为正式问题标注证据或通过审核。")
        elif not ready:
            self.estimate.setText("请填写名称，至少选择一种策略和一个 K 值。")
        else:
            self.estimate.setText(f"{len(self.strategies)} 组策略  ·  最多 {self.count * len(self.strategies) * len(self.ks)} 次检索"
                                  f"  ·  最多 {self.count * calls if self.online else 0} 次模型请求  ·  每个 K 独立取 2K 候选")


class Progress(QProgressDialog):
    advanced = Signal(int, int, str)

    def __init__(self, host):
        super().__init__("正在核对证据…", "取消测试", 0, 0, host)
        self.setWindowTitle("检索测试")
        self.setMinimumWidth(440)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setAutoClose(False)
        self.setAutoReset(False)
        self.stop = Event()
        self.canceled.connect(self.stop.set)
        self.advanced.connect(self.update_progress)

    def update_progress(self, done, total, name):
        if not self.stop.is_set():
            self.setMaximum(total)
            self.setLabelText(f"{name}    ·    已完成 {done} / {total}\n取消后保留已完成的结果。")
            self.setValue(done)


def launch_experiment(page):
    host = page.host
    if not page.datasets:
        host.show_notice("还不能开始测试", "请先加载内置数据集或准备已标注的自定义数据集。")
        return
    dialog = Setup(page)
    accepted = dialog.exec()
    dialog.deleteLater()
    if not accepted:
        return
    args = (host.workspace, page.store, dialog.datasets.currentData(), dialog.name.text().strip(),
            dialog.strategies, dialog.ks, dialog.online)
    fusion = Options(**dialog.fusion.values()) if dialog.fusion.isEnabled() else None
    progress = Progress(host)
    progress.show()

    def finish(key=None, error=None):
        progress.reset()
        progress.deleteLater()
        if error:
            host.show_notice("测试中断", error)
        elif key is None:
            host.status.setText("测试已取消")
        else:
            show_results(page, key)

    host.start_task("正在测试检索效果…",
                    lambda: run_experiment(*args, progress.stop, progress.advanced.emit, fusion=fusion),
                    finish, lambda msg: finish(error=msg))


def show_results(page, key=None):
    if not history(page.store):
        page.host.show_notice("暂无测试记录", "点击「新建检索测试」开始首次测试。")
        return
    dialog = Results(page, key)
    dialog.exec()
    dialog.deleteLater()


METRIC_HINTS = {
    "Recall": "召回率：标准证据找全了多少？\n例如有 3 条标准证据，前 K 条找到 2 条，召回率为 66.7%。",
    "Precision": "精确率：前 K 个位置里有多少是标准证据？\n例如 Top 5 命中 2 条，精确率为 40%。空位也计入分母。",
    "Hit Rate": "命中率：有多少问题至少找到 1 条标准证据？\n例如 100 题中有 90 题在前 K 条里命中，命中率为 90%。",
    "MRR": "平均倒数排名：第一条标准证据出现得越早越好。\n排第 1 得 1 分，第 2 得 0.5 分，前 K 条未命中得 0 分，再按题平均。",
    "NDCG": "归一化折损累计增益：越相关的证据排得越靠前，得分越高。\n与理想排名比较，满分为 1。前 K 条未命中得 0 分。",
}


class MetricHeader(QHeaderView):
    """Keep the original header data and center each metric with its help icon."""

    def __init__(self, table):
        super().__init__(Qt.Orientation.Horizontal, table)
        self.cells = {}
        for column, name in enumerate(METRICS, 2):
            cell = QWidget(self.viewport())
            row = QHBoxLayout(cell)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(4)
            row.setAlignment(Qt.AlignmentFlag.AlignCenter)
            row.addWidget(label(name, "metricName"))
            row.addWidget(help_icon(name, METRIC_HINTS[name]))
            cell.setToolTip(METRIC_HINTS[name])
            cell.setToolTipDuration(10000)
            self.cells[column] = cell
        self.sectionResized.connect(self.align_cells)
        self.geometriesChanged.connect(self.align_cells)
        table.horizontalScrollBar().valueChanged.connect(self.align_cells)

    def initStyleOptionForIndex(self, option, index):
        super().initStyleOptionForIndex(option, index)
        if index in self.cells:
            option.text = ""

    def align_cells(self):
        for column, cell in self.cells.items():
            cell.setGeometry(self.sectionViewportPosition(column), 0,
                             self.sectionSize(column), self.viewport().height())


class Results(QDialog):
    def __init__(self, page, key=None):
        super().__init__(page)
        self.store = page.store
        self.setWindowTitle("检索测试记录")
        self.resize(990, 700)
        box = QVBoxLayout(self)
        box.setContentsMargins(20, 16, 20, 16)
        box.setSpacing(10)
        bar = QHBoxLayout()
        bar.addWidget(label("检索测试", "title"))
        self.runs = selector("历史测试", "evaluation")
        bar.addWidget(self.runs, 1)
        self.cutoff = selector("Top K", "sliders")
        self.cutoff.setFixedWidth(126)
        bar.addWidget(self.cutoff)
        bar.addWidget(command("实验对比", self.compare, "primary", "evaluation"))
        box.addLayout(bar)
        self.status = label("", "notice", True)
        box.addWidget(self.status)
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeader(MetricHeader(self.table))
        self.table.setHorizontalHeaderLabels(["检索策略", "成功 / 执行", *METRICS, "均时 ms"])
        self.table.setStyleSheet("""
            QTableWidget {background:white; border:1px solid #e5e5f3; border-radius:9px;
            font-size:13px; selection-background-color:#eeebff; selection-color:#4939a4;}
            QLabel#featureHelp:!hover {background:#dfdcff; color:#563bbd;}
            QLabel#metricName {color:#504582; font-size:12px; font-weight:600;}
            QHeaderView::section {background:#f0effb; color:#504582; border:0; padding:6px; font-size:12px;}""")
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setMinimumSectionSize(23)
        self.table.verticalHeader().setDefaultSectionSize(24)
        self.table.horizontalHeader().setMinimumSectionSize(94)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for col, hint in enumerate((
            "成功检索次数 / 已执行次数，未命中也算执行成功",
            *(METRIC_HINTS[name] for name in METRICS),
            "平均检索耗时，包含查询优化，不含答案生成"), 1):
            self.table.horizontalHeaderItem(col).setToolTip(hint)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 242)
        box.addWidget(self.table, 3)
        self.note = label("", "fine", True)
        box.addWidget(self.note)
        line = QHBoxLayout()
        self.filter_box = selector("证据命中情况", "sliders")
        self.filter_box.addItems(["完全未命中", "部分命中", "全部证据命中", "全部问题"])
        self.filter_box.setFixedWidth(172)
        line.addWidget(self.filter_box)
        self.misses = label("", "subhead")
        line.addWidget(self.misses, 1)
        self.candidates = command("候选排名", self.inspect, "tag")
        line.addWidget(self.candidates)
        self.skips = command("查看跳过原因", self.show_skips, "tag")
        line.addWidget(self.skips)
        box.addLayout(line)
        columns = QHBoxLayout()
        self.items = listing()
        columns.addWidget(self.items, 2)
        self.detail = editor("选择问题查看检索排名与标准证据", "")
        self.detail.setReadOnly(True)
        columns.addWidget(self.detail, 3)
        box.addLayout(columns, 2)
        actions = QHBoxLayout()
        actions.addWidget(command("删除测试", self.remove))
        actions.addStretch()
        actions.addWidget(command("完成", self.accept, "primary"))
        box.addLayout(actions)
        self.runs.currentIndexChanged.connect(self.load)
        self.cutoff.currentIndexChanged.connect(self.refresh)
        self.table.currentCellChanged.connect(self.select)
        self.filter_box.currentIndexChanged.connect(lambda: self.select(self.table.currentRow()))
        self.items.currentRowChanged.connect(self.describe)
        self.reload(key)

    def reload(self, key):
        self.runs.blockSignals(True)
        self.runs.clear()
        for row in history(self.store):
            self.runs.addItem(f"{row['name']}   ·   {row['time']}   ·   {row['status']}", row["id"])
        self.runs.setCurrentIndex(max(0, self.runs.findData(key)))
        self.runs.blockSignals(False)
        if self.runs.count():
            self.load()
        else:
            self.accept()

    def load(self):
        self.info, self.config, self.groups = report(self.store, self.runs.currentData())
        cfg = self.config
        self.questions = {q["id"]: q for q in cfg["questions"]}
        count = sum(map(len, self.groups.values()))
        self.status.setText(f"{self.info['dataset_name']}  ·  {len(cfg['documents'])} 份资料  ·  "
                            f"{cfg['planner']}  ·  有效题 {len(self.questions)}  ·  跳过 {len(cfg['skipped'])}  ·  "
                            f"已执行 {count}/{self.info['total']}  {self.info['details']}")
        if any(o.get("method", "hybrid") != "bm25" and o.get("dense_weight", 1)
               for o in cfg["strategies"].values()):
            model = cfg.get("embedding") or (cfg.get("benchmark") or {}).get("settings", {}).get("embedding")
            self.status.setText(self.status.text() + f"  ·  向量模型 {model or '旧版未记录'}")
        hybrid = next((o for o in cfg["strategies"].values() if o.get("method", "hybrid") == "hybrid"), None)
        if hybrid:
            self.status.setText(self.status.text() + "\n" + Options(**hybrid).fusion_summary)
        if cfg.get("benchmark"):
            meta = cfg["benchmark"]
            self.status.setToolTip(f"独立基准库 v{meta['version']}\n题集 SHA-256  {meta['questions_sha256']}\n"
                                   f"索引标识  {meta['corpus']}")
        else:
            self.status.setToolTip("")
        self.cutoff.blockSignals(True)
        self.cutoff.clear()
        for k in cfg["ks"]:
            self.cutoff.addItem(f"Top {k}", k)
        self.cutoff.setCurrentIndex(self.cutoff.count()-1)
        self.cutoff.blockSignals(False)
        self.refresh()

    def refresh(self):
        self.k = self.cutoff.currentData()
        self.names = list(self.groups)
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.names))
        self.table.setMaximumHeight(42 + max(3, len(self.names)) * 24)
        for i, name in enumerate(self.names):
            rows = self.groups[name]
            avg = summary(rows, self.k)
            cells = [name, f"{avg.get('count', 0)} / {len(rows)}"]
            for metric in METRICS:
                cells.append((f"{avg[metric]:.3f}" if metric in ("MRR", "NDCG") else
                              f"{avg[metric]:.1%}") if avg else "—")
            cells.append(f"{avg['ms']:.1f}" if avg else "—")
            for j, text in enumerate(cells):
                cell = QTableWidgetItem(text)
                if j:
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(i, j, cell)
        index = max(0, self.table.currentRow())
        self.table.setCurrentCell(index, 0)
        self.table.blockSignals(False)
        limit = self.config.get("candidate_limits", {}).get(str(self.k))
        mode = (f"Top {self.k} 独立排名，每路召回和融合后重排各最多 {limit} 条。均时含复用步骤的首次耗时。"
                if limit else f"旧版记录，共用最大 K 的排名及耗时，截断至 Top {self.k}。")
        self.note.setText(mode + "不足 K 条按空位计算。有效题数不同时，请谨慎比较。")
        self.select(index)

    def select(self, index, *_):
        if index < 0:
            return
        results = self.groups[self.names[index]]
        valid = [r for r in results if not r.get("error")]
        mode = self.filter_box.currentIndex()
        self.rows = []
        partial = 0
        for row in valid:
            score = row["scores"][str(self.k)]
            group = 0 if not score["Hit Rate"] else 1 if score["Recall"] < 1 else 2
            partial += group == 1
            if mode in (group, 3):
                self.rows.append(row)
        self.misses.setText(f"{len(self.rows)} / {len(valid)} 题   ·   部分命中 {partial} 题")
        self.issues = [f"跳过  ·  {q['reason']}  ·  {q['question']}" for q in self.config["skipped"]]
        self.issues.extend(f"失败  ·  {r['error']}  ·  {self.questions[r['id']]['question']}"
                           for r in results if r.get("error"))
        self.skips.setEnabled(bool(self.issues))
        self.skips.setText("查看跳过与失败原因" if len(valid) < len(results) else "查看跳过原因")
        self.items.clear()
        self.candidates.setEnabled(False)
        self.detail.clear()
        self.items.setVisible(bool(self.rows))
        for r in self.rows:
            question = " ".join(self.questions[r["id"]]["question"].split())
            self.items.addItem(question)
            self.items.item(self.items.count() - 1).setToolTip(question)
        if self.rows:
            self.items.setCurrentRow(0)
        elif valid:
            self.detail.setPlainText(f"Top {self.k} 下，成功执行的 {len(valid)} 道题全部命中至少一条标准证据。"
                                     if mode == 0 else "当前筛选条件下没有问题。")
        else:
            self.detail.setPlainText("本组暂无成功执行的检索，请查看测试状态。")

    def describe(self, i):
        if i < 0:
            return
        row = self.rows[i]
        result = result_at(row, self.k)
        q = self.questions[row["id"]]
        self.candidates.setEnabled(bool(result.get("path")))
        self.detail.setPlainText(describe_result(row, q, self.k))

    def inspect(self):
        row = self.rows[self.items.currentRow()]
        show_candidates(self, result_at(row, self.k)["path"], row["queries"], self.k,
                        self.questions[row["id"]]["mapped"])

    def compare(self):
        dialog = Comparison(self)
        dialog.exec()
        dialog.deleteLater()

    def show_skips(self):
        dialog = QDialog(self)
        dialog.setWindowTitle(self.skips.text())
        dialog.resize(600, 360)
        layout = QVBoxLayout(dialog)
        text = editor("未计分原因", "\n\n".join(self.issues))
        text.setReadOnly(True)
        layout.addWidget(text)
        layout.addWidget(command("完成", dialog.accept, "primary"))
        dialog.exec()
        dialog.deleteLater()

    def remove(self):
        if QMessageBox.question(self, "删除测试", "删除这次测试的结果与快照？原数据集不受影响。",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
            try:
                delete_experiment(self.store, self.runs.currentData())
            except sqlite3.Error as exc:
                QMessageBox.information(self, "删除失败", str(exc))
                return
            self.reload(None)
