"""Paired retrieval comparisons using only persisted question and result snapshots."""
from collections import Counter

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHeaderView, QHBoxLayout,
                               QTableWidget, QTableWidgetItem, QVBoxLayout)

from ..rankings import diagnose, show_candidates
from ..retrieval import Options
from ..widgets import label
from .editor import command, editor, listing, selector
from .experiments import history, report
from .metrics import METRICS, result_at, summary


def paired(left, right, a, b):
    # Dataset-local IDs may change on import. Reject ambiguous duplicates
    # across runs, even when only one copy finished successfully.
    def index(config, rows):
        def key(q):
            evidence = tuple(sorted((*mapped, e["text"]) for mapped, e in zip(q["mapped"], q["evidence"])))
            return q["question"], evidence, q["id"] if left is right else None

        keys = {q["id"]: key(q) for q in config["questions"]}
        counts = Counter(keys.values())
        return {keys[r["id"]]: r for r in rows if not r.get("error") and counts[keys[r["id"]]] == 1}

    first, second = index(left, a), index(right, b)
    return [(row, second[key]) for key, row in first.items() if key in second]


def describe_result(row, q, k):
    result = result_at(row, k)
    scores = row["scores"][str(k)]
    lines = [q["category"] + "  ·  " + q["question"],
             f"Recall {scores['Recall']:.1%}   ·   NDCG {scores['NDCG']:.3f}   ·   {result['ms']:.1f} ms",
             "查询  " + " / ".join(row["queries"]), "", "标准证据诊断"]
    lines.extend(diagnose(result, q, k))
    lines += ["", f"检索排名  ·  Top {k}"]
    for rank, hit in enumerate(result["hits"][:k], 1):
        marker = "  ★" if hit.get("relevance") else ""
        lines.append(f"#{rank}  {hit['name']}  ·  片段 {hit['chunk']}{marker}")
    if not result["hits"]:
        lines.append("未返回片段")
    lines += ["", "标准证据原文"]
    for e, (_, chunk, grade) in zip(q["evidence"], q["mapped"]):
        lines.append(f"{e['document']}  ·  片段 {chunk}  ·  等级 {grade}\n{e['text']}")
    return "\n".join(lines)


def settings(config, name, k):
    opts = Options(**config["strategies"][name])
    parts = [config["planner"]]
    if opts.method != "bm25" and opts.dense_weight:
        parts.append(config.get("embedding") or (config.get("benchmark") or {}).get("settings", {}).get("embedding")
                     or "向量模型未知")
    if opts.method == "hybrid":
        parts.append(f"BM25 {opts.bm25_weight:g} / 向量 {opts.dense_weight:g} / C {opts.rrf_c}")
    limit = config.get("candidate_limits", {}).get(str(k))
    parts.append(f"候选 {limit}" if limit else "旧版共用排名")
    return "  ·  ".join(parts)


class Comparison(QDialog):
    def __init__(self, view):
        super().__init__(view)
        self.view = view
        self.k = view.k
        self.a = view.names[view.table.currentRow()]
        self.setWindowTitle("实验对比")
        self.resize(1100, 730)
        box = QVBoxLayout(self)
        box.setContentsMargins(20, 16, 20, 16)
        box.setSpacing(10)
        bar = QHBoxLayout()
        bar.addWidget(label(f"实验对比  ·  Top {self.k}", "title"))
        bar.addWidget(label("B  对比测试", "section"))
        self.runs = selector("对比测试", "evaluation")
        for r in history(view.store):
            self.runs.addItem(f"{r['name']}  ·  {r['time']}  ·  {r['status']}", r["id"])
        self.runs.setCurrentIndex(self.runs.findData(view.runs.currentData()))
        bar.addWidget(self.runs, 3)
        self.strategy = selector("对比策略", "sliders")
        bar.addWidget(self.strategy, 2)
        box.addLayout(bar)
        self.status = label("", "notice", True)
        box.addWidget(self.status)
        self.table = QTableWidget(3, 7)
        self.table.setHorizontalHeaderLabels(["共同样本", *METRICS, "均时 ms"])
        self.table.setStyleSheet("QTableWidget {background:white;gridline-color:#eeedf8;}"
                                 "QHeaderView::section {background:#f0effb;color:#504582;padding:6px;border:0;}")
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setFixedHeight(130)
        box.addWidget(self.table)
        filters = QHBoxLayout()
        self.count = label("", "subhead")
        filters.addWidget(self.count, 1)
        filters.addWidget(label("按指标筛选变化", "fine"))
        self.score_box = selector("变化指标", "sliders")
        self.score_box.setFixedWidth(156)
        self.score_box.addItems(METRICS)
        filters.addWidget(self.score_box)
        self.trend = selector("变化方向", "evaluation")
        self.trend.setFixedWidth(156)
        self.trend.addItems(["全部问题", "效果提升", "效果下降", "持平"])
        filters.addWidget(self.trend)
        box.addLayout(filters)
        columns = QHBoxLayout()
        self.items = listing()
        columns.addWidget(self.items, 3)
        self.details, self.buttons = [], []
        for side in ("A", "B"):
            col = QVBoxLayout()
            button = command(side + "  ·  候选排名", lambda s=side: self.inspect(s), "tag")
            self.buttons.append(button)
            col.addWidget(button)
            detail = editor(side + "  ·  逐题诊断", "")
            detail.setReadOnly(True)
            col.addWidget(detail)
            self.details.append(detail)
            columns.addLayout(col, 4)
        box.addLayout(columns, 1)
        bottom = QHBoxLayout()
        bottom.addWidget(label("仅比较双方成功且问题、标准证据一致的题。跨记录排除重复歧义题。均时越低越快。", "fine", True), 1)
        bottom.addWidget(command("完成", self.accept, "primary"))
        box.addLayout(bottom)
        self.runs.currentIndexChanged.connect(self.load)
        self.strategy.currentIndexChanged.connect(self.refresh)
        self.score_box.currentIndexChanged.connect(self.filter_rows)
        self.trend.currentIndexChanged.connect(self.filter_rows)
        self.items.currentRowChanged.connect(self.describe)
        self.load()

    def load(self):
        same = self.runs.currentData() == self.view.runs.currentData()
        if same:
            self.info, self.config, self.groups = self.view.info, self.view.config, self.view.groups
        else:
            self.info, self.config, self.groups = report(self.view.store, self.runs.currentData())
        self.questions = {q["id"]: q for q in self.config["questions"]}
        self.strategy.blockSignals(True)
        self.strategy.clear()
        self.strategy.addItems(list(self.groups))
        if same:
            self.strategy.setCurrentText(next((s for s in self.groups if s != self.a), self.a))
        elif self.a in self.groups:
            self.strategy.setCurrentText(self.a)
        self.strategy.blockSignals(False)
        self.refresh()

    def refresh(self):
        view, k = self.view, self.k
        b = self.strategy.currentText()
        left, right = view.groups[self.a], self.groups[b]
        compatible = k in self.config["ks"]
        self.pairs = paired(view.config, self.config, left, right) if compatible else []
        notes = []
        for side, info, config, name in (("A", view.info, view.config, self.a), ("B", self.info, self.config, b)):
            notes.append(f"{side}   {info['name']}  /  {name}   ·   {settings(config, name, k)}")
        if not compatible:
            notes.append(f"B 未测试 Top {k}，请选择其他记录或返回切换 K。")
        elif not self.pairs:
            notes.append("没有可配对的成功结果，请检查题目、标注及执行状态。")
        else:
            excluded = [len(c["questions"]) + len(c["skipped"]) - len(self.pairs)
                        for c in (view.config, self.config)]
            notes.append(f"共同 {len(self.pairs)} 题  ·  未配对 A {excluded[0]} / B {excluded[1]}")
            if sorted(d["document_id"] for d in view.config["documents"]) != sorted(
                    d["document_id"] for d in self.config["documents"]):
                notes[-1] += "  ·  检索文档不同，差异可能来自语料变化"
        self.status.setText("\n".join(notes))
        self.table.clearContents()
        if self.pairs:
            a_avg, b_avg = [summary(rows, k) for rows in zip(*self.pairs)]
            for i, title in enumerate(("A  基准", "B  对比", "B − A")):
                values = [title]
                for metric in (*METRICS, "ms"):
                    a_val, b_val = a_avg[metric], b_avg[metric]
                    value = (a_val, b_val, b_val - a_val)[i]
                    if metric in ("Recall", "Precision", "Hit Rate"):
                        values.append(f"{value*100:+.1f} 个百分点" if i == 2 else f"{value:.1%}")
                    else:
                        fmt = ".1f" if metric == "ms" else ".3f"
                        values.append(format(value, ("+" if i == 2 else "") + fmt))
                for j, text in enumerate(values):
                    cell = QTableWidgetItem(text)
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    self.table.setItem(i, j, cell)
        self.filter_rows()

    def filter_rows(self):
        metric, trend = self.score_box.currentText(), self.trend.currentIndex()
        self.items.clear()
        self.describe(-1)
        self.rows = []
        for pair in self.pairs:
            a, b = [row["scores"][str(self.k)][metric] for row in pair]
            change = 1 if b > a else 2 if b < a else 3
            if trend and change != trend:
                continue
            self.rows.append(pair)
            q = self.view.questions[pair[0]["id"]]["question"]
            self.items.addItem(f"{('','↑','↓','=')[change]} {a:.3f} → {b:.3f}   " + " ".join(q.split()))
            self.items.item(len(self.rows)-1).setToolTip(q)
        self.count.setText(f"逐题对比  ·  {len(self.rows)} / {len(self.pairs)} 题")
        if self.rows:
            self.items.setCurrentRow(0)

    def describe(self, index):
        for i, questions in enumerate((self.view.questions, self.questions)):
            if index < 0:
                self.buttons[i].setEnabled(False)
                self.details[i].clear()
                continue
            row = self.rows[index][i]
            self.buttons[i].setEnabled(bool(result_at(row, self.k).get("path")))
            self.details[i].setPlainText(describe_result(row, questions[row["id"]], self.k))

    def inspect(self, side):
        i = int(side == "B")
        row = self.rows[self.items.currentRow()][i]
        question = (self.view.questions, self.questions)[i][row["id"]]
        show_candidates(self, result_at(row, self.k)["path"], row["queries"], self.k, question["mapped"])
