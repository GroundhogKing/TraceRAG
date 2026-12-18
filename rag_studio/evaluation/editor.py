"""Annotate questions against local text chunks, retaining immutable source text."""
import sqlite3

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLineEdit, QListWidget,
                               QMessageBox, QPlainTextEdit, QVBoxLayout, QComboBox)

from ..widgets import SelectBox, button, label, panel
from .storage import CATEGORIES, annotation


def command(text, callback, role="quiet", glyph=""):
    b = button(text, glyph, role)
    b.setAutoDefault(False)
    b.clicked.connect(lambda: callback())
    return b


def selector(title, glyph="document"):
    box = SelectBox(glyph)
    box.setAccessibleName(title)
    box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    box.setMinimumContentsLength(4)
    return box


def card(layout, stretch=1):
    frame = panel("card")
    layout.addWidget(frame, stretch)
    col = QVBoxLayout(frame)
    col.setContentsMargins(16, 16, 16, 16)
    col.setSpacing(10)
    return col


def listing():
    items = QListWidget()
    items.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    items.setTextElideMode(Qt.TextElideMode.ElideRight)
    return items


def editor(title, value):
    widget = QPlainTextEdit()
    widget.setObjectName("excerpt")
    widget.setAccessibleName(title)
    widget.setPlainText(value)
    widget.setPlaceholderText(title)
    widget.setMinimumHeight(65)
    return widget


class QuestionDialog(QDialog):
    def __init__(self, page, record=None, *, review=False):
        super().__init__(page)
        self.host = page.host
        self.store = page.store
        self.key = page.key
        self.review = review
        self.record = record or {}
        self.evidence = [dict(e) for e in self.record.get("evidence", [])]
        self.matches = []
        self.sources = []
        self.setWindowTitle("审核模型建议" if review else "编辑问题" if record else "新建问题")
        self.resize(940, 680)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)
        layout.addWidget(label(self.windowTitle(), "title"))
        columns = QHBoxLayout()
        columns.setSpacing(14)
        layout.addLayout(columns, 1)
        left, right = card(columns), card(columns)
        left.addWidget(label("问题", "subhead"))
        self.question = editor("输入要测试的问题", self.record.get("question", ""))
        left.addWidget(self.question, 2)
        left.addWidget(label("问题类型", "section"))
        self.category = selector("问题类型", "sliders")
        self.category.addItems(CATEGORIES)
        self.category.setCurrentText(self.record.get("category", CATEGORIES[0]))
        left.addWidget(self.category)
        tools = QHBoxLayout()
        self.count = label("", "subhead")
        tools.addWidget(self.count, 1)
        self.remove = command("移除", self.detach)
        tools.addWidget(self.remove)
        left.addLayout(tools)
        self.selected = listing()
        self.selected.currentRowChanged.connect(self.inspect)
        self.selected.itemClicked.connect(lambda: self.inspect(self.selected.currentRow()))
        left.addWidget(self.selected, 3)
        left.addWidget(label("选中已标注的证据可查看快照或调整相关等级。", "fine", True))

        right.addWidget(label("从资料库标注", "subhead"))
        self.documents = selector("选择文档", "library")
        self.documents.addItem("选择一份已导入的文档" if self.host.entries else "资料库为空，请先导入资料", None)
        for entry in self.host.entries:
            self.documents.addItem(f"{entry.name}  ·  {entry.document_id[:8]}", entry.document_id)
        self.documents.currentIndexChanged.connect(self.load)
        right.addWidget(self.documents)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索片段正文或位置")
        self.search.textChanged.connect(self.filter)
        right.addWidget(self.search)
        self.chunks = listing()
        self.chunks.currentRowChanged.connect(self.preview)
        self.chunks.itemClicked.connect(lambda: self.preview(self.chunks.currentRow()))
        right.addWidget(self.chunks, 2)
        self.location = label("", "notice", True)
        right.addWidget(self.location)
        self.body = editor("选择片段查看原文，允许跨文档添加多条证据。", "")
        self.body.setReadOnly(True)
        right.addWidget(self.body, 3)
        choices = QHBoxLayout()
        self.grade = selector("相关等级", "sliders")
        for i, title in enumerate(["部分相关", "高度相关", "完全相关"], 1):
            self.grade.addItem(f"{i} · {title}", i)
        self.grade.setCurrentIndex(2)
        choices.addWidget(self.grade, 1)
        self.add = command("添加证据", self.attach, "tag", "plus")
        choices.addWidget(self.add)
        right.addLayout(choices)
        actions = QHBoxLayout()
        note = "请核对原文和等级，修改等级后点「更新证据」。" if review else "证据会保存原文和位置，删除资料后仍可查看。"
        actions.addWidget(label(note, "fine"), 1)
        actions.addWidget(command("取消", self.reject, ""))
        actions.addWidget(command("通过并保存" if review else "保存问题", self.commit, "primary"))
        layout.addLayout(actions)
        self.refresh()
        self.preview(-1)
        if review and self.evidence:
            self.selected.setCurrentRow(0)
        self.question.setFocus()

    def done(self, result):
        if not self.host.worker:
            super().done(result)

    def load(self):
        doc = self.documents.currentData()
        self.sources = []
        self.filter()
        if not doc:
            return
        self.documents.setEnabled(False)
        self.location.setText("正在读取片段…")

        def done(sources):
            self.documents.setEnabled(True)
            self.sources = sources
            self.search.clear()
            self.filter()

        def failed(message):
            done([])
            self.location.setText(message)

        self.host.start_task("读取证据…", lambda: self.host.workspace.chunks(doc), done, failed)

    def filter(self):
        term = self.search.text().strip().casefold()
        self.matches = [s for s in self.sources if term in (s.location + " " + s.text).casefold()]
        self.chunks.clear()
        self.chunks.addItems([f"#{s.chunk}   {' '.join(s.text.split())[:65]}" for s in self.matches])
        self.chunks.setCurrentRow(0 if self.matches else -1)
        self.preview(self.chunks.currentRow())

    def preview(self, index):
        self.active = annotation(self.matches[index], 3) if index >= 0 else None
        self.show_active()

    def inspect(self, index):
        self.remove.setEnabled(index >= 0)
        if index >= 0:
            self.active = self.evidence[index]
            self.show_active()

    def show_active(self):
        e = self.active
        self.add.setEnabled(bool(e))
        self.body.setPlainText(e["text"] if e else "")
        self.location.setToolTip(e["document_id"] if e else "")
        if not e:
            self.location.setText("未找到片段" if self.documents.currentData() else "原文预览")
            return
        saved = next((x for x in self.evidence if self.same(x, e)), None)
        self.grade.setCurrentIndex(saved["relevance"] - 1 if saved else 2)
        self.add.setText("更新证据" if saved else "添加证据")
        where = [e["document"], f"片段 {e['chunk']}", e["position"]]
        if e["page"]:
            where.append(f"第 {e['page']} 页")
        self.location.setText(" · ".join(filter(None, where)))

    @staticmethod
    def same(a, b):
        return (a["document_id"], a["chunk"]) == (b["document_id"], b["chunk"])

    def refresh(self):
        self.selected.clear()
        present = {entry.document_id for entry in self.host.entries}
        for e in self.evidence:
            missing = " · 未入库" if e["document_id"] not in present else ""
            grade = self.grade.itemText(e["relevance"] - 1).split(" · ")[-1]
            self.selected.addItem(f"{grade}  ·  {e['document']}  ·  片段 {e['chunk']}{missing}")
        self.count.setText(f"标准证据  ·  {len(self.evidence)}")
        self.remove.setEnabled(False)

    def attach(self):
        e = dict(self.active, relevance=self.grade.currentData())
        index = next((i for i, x in enumerate(self.evidence) if self.same(x, e)), len(self.evidence))
        self.evidence[index:index+1] = [e]
        self.refresh()
        self.selected.setCurrentRow(index)

    def detach(self):
        index = self.selected.currentRow()
        if index >= 0:
            self.evidence.pop(index)
            self.refresh()
            self.preview(self.chunks.currentRow())

    def commit(self):
        if self.host.worker:
            return
        q = dict(self.record, question=self.question.toPlainText().strip(),
                 category=self.category.currentText(), evidence=self.evidence)
        if not q["question"]:
            self.question.setFocus()
            QMessageBox.information(self, "请填写问题", "问题不能为空。")
            return
        try:
            self.saved_id = self.store.save(self.key, q, review=self.review)
        except (ValueError, sqlite3.Error) as exc:
            QMessageBox.information(self, "无法保存问题", str(exc))
            return
        self.accept()
