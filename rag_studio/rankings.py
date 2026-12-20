"""Read-only replay of the candidate snapshot shared by chat and experiments."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHeaderView, QPlainTextEdit, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from .widgets import button, label


def route_rank(path, index, channel):
    if not path[("dense", "sparse")[channel]]:
        return "关闭"
    ranks = []
    for query, pair in enumerate(path["routes"], 1):
        route = pair[channel]
        if index in route:
            prefix = f"Q{query} " if len(path["routes"]) > 1 else ""
            ranks.append(f"{prefix}#{route.index(index)+1}")
    return " / ".join(ranks) or "—"


def outcome(path, index, k):
    if index not in path["final"]:
        return f"候选截断（上限 {path['limit']}）"
    rank = path["final"].index(index) + 1
    if rank <= k:
        return f"入选 #{rank}"
    if path["bge"] is not None and index < k:
        return "重排后跌出 Top K"
    return "排名未进 Top K"


def diagnose(result, question, k):
    path = result.get("path")
    hits = [(h["doc"], h["chunk"]) for h in result["hits"][:k]]
    lines = []
    if not path:
        lines.append("缺少阶段快照，仅显示最终排名。")
    for evidence, (doc, chunk, grade) in zip(question["evidence"], question["mapped"]):
        title = f"{evidence['document']} · 片段 {chunk} · {grade} 级"
        key = (doc, chunk)
        if not path:
            verdict = f"入选 #{hits.index(key)+1}" if key in hits else "未入选"
        else:
            index = next((i for i, item in enumerate(path["initial"]) if tuple(item) == key), None)
            if index is None:
                verdict = "启用的召回通道均未返回该片段"
            else:
                stages = [outcome(path, index, k), "向量 " + route_rank(path, index, 0),
                          "BM25 " + route_rank(path, index, 1),
                          ("融合" if path["rrf"] is not None else "初始") + f" #{index+1}"]
                if path["bge"] is not None and index in path["final"]:
                    stages.append(f"重排 #{path['final'].index(index)+1}")
                verdict = "  ·  ".join(stages)
        lines.append(title + "\n" + verdict)
    return lines


class CandidateDialog(QDialog):
    def __init__(self, parent, path, queries, k, evidence=()):
        super().__init__(parent)
        self.setWindowTitle("检索过程 · 候选排名")
        self.resize(1040, 570)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(10)
        layout.addWidget(label(f"候选排名  ·  {len(path['initial'])} 条  →  Top {k}", "title"))
        query_text = QPlainTextEdit()
        query_text.setReadOnly(True)
        query_text.setObjectName("excerpt")
        query_text.setPlainText("\n".join(f"Q{i}   {q}" for i, q in enumerate(queries, 1)))
        query_text.setFixedHeight(28 + query_text.fontMetrics().lineSpacing() * len(queries))
        layout.addWidget(query_text)
        fusion = path["rrf"] is not None
        headers = ["文档 · 片段", "向量", "BM25", "融合" if fusion else "初始",
                   "RRF", "重排", "BGE", "结果"]
        table = QTableWidget(len(path["initial"]), len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.verticalHeader().hide()
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setStyleSheet("QTableWidget {background:white;gridline-color:#eeedf8;}"
                            "QHeaderView::section {background:#f0effb;color:#504582;padding:7px;border:0;}")
        grades = {(doc, chunk): grade for doc, chunk, grade in evidence}
        for i, (doc, chunk) in enumerate(path["initial"]):
            grade = grades.get((doc, chunk))
            title = f"{path['documents'][doc]} · {chunk}"
            if grade:
                title = f"★ {grade} 级  " + title
            reranked = path["bge"] is not None and i in path["final"]
            cells = [title, route_rank(path, i, 0), route_rank(path, i, 1), f"#{i+1}",
                     f"{path['rrf'][i]:.6f}" if fusion else "—",
                     f"#{path['final'].index(i)+1}" if reranked else "—",
                     f"{path['bge'][i]:.3f}" if reranked else "—", outcome(path, i, k)]
            for j, text in enumerate(cells):
                cell = QTableWidgetItem(text)
                cell.setToolTip(text if j else title + "\n" + doc)
                if j:
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if grade:
                    cell.setBackground(QColor("#f2efff"))
                if j == 7:
                    cell.setForeground(QColor("#13745a" if i in path["final"][:k] else "#a3521b"))
                table.setItem(i, j, cell)
        table.horizontalHeader().setMinimumSectionSize(64)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        table.horizontalHeader().resizeSection(0, 265)
        table.horizontalHeader().setStretchLastSection(True)
        table.resizeRowsToContents()
        layout.addWidget(table, 1)
        note = "★ 标准证据。 " if grades else ""
        note += "按融合或初始排名排列。— 表示未返回或无此项。"
        note += "重排已关闭。" if path["bge"] is None else "BGE 分数仅用于排序。"
        layout.addWidget(label(note, "fine", True))
        close = button("完成", role="primary")
        close.clicked.connect(self.accept)
        layout.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)


def show_candidates(parent, path, queries, k, evidence=()):
    dialog = CandidateDialog(parent, path, queries, k, evidence)
    dialog.exec()
    dialog.deleteLater()
