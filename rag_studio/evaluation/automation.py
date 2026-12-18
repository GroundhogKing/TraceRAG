"""Explicit selection of the documents sent to the configured model."""
from threading import Event

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLineEdit, QListWidgetItem,
                               QProgressDialog, QVBoxLayout)

from ..widgets import Stepper, label
from .assistant import CHUNKS, QUESTIONS, request_count, run
from .editor import command, listing, selector
from .storage import CATEGORIES


class Setup(QDialog):
    def __init__(self, page, generate):
        super().__init__(page)
        self.generate = generate
        self.entries = page.host.entries
        self.model = page.host.workspace.config
        self.names = {d["name"].casefold() for d in page.datasets}
        self.setWindowTitle("从文档生成数据集" if generate else "自动标注证据")
        self.resize(610, 565)
        box = QVBoxLayout(self)
        box.setContentsMargins(22, 18, 22, 18)
        box.setSpacing(12)
        box.addWidget(label(self.windowTitle(), "title"))
        box.addWidget(label(f"{self.model.label}   ·   {self.model.url}", "muted", True))
        self.name = QLineEdit()
        self.name.setMaxLength(100)
        self.name.setPlaceholderText("新数据集名称")
        self.category = selector("问题类型", "sliders")
        self.category.addItem("两种类型交替生成", "")
        for title in CATEGORIES:
            self.category.addItem(title, title)
        self.count = Stepper(1, 100, 10)
        self.count.setAccessibleName("目标题数")
        for button, text in [(self.count.plus, "增加题数"), (self.count.minus, "减少题数")]:
            button.setAccessibleName(text)
            button.setToolTip(text)
        self.scope = selector("标注范围")
        if generate:
            box.addWidget(self.name)
            row = QHBoxLayout()
            row.addWidget(self.category, 1)
            row.addWidget(label("目标题数", "section"))
            row.addWidget(self.count)
            box.addLayout(row)
            self.scope.hide()
            note = "从所选文档均匀抽取片段出题。资料不足或题目重复时，实际题数可能较少。"
        else:
            self.name.hide()
            self.category.hide()
            self.count.hide()
            eligible = page.eligible()
            self.scope.addItem(f"全部未标注问题  ·  {len(eligible)} 道", eligible)
            index = page.list.currentRow()
            if index >= 0 and page.matches[index] in eligible:
                self.scope.addItem("仅当前选中的问题", [page.matches[index]])
            box.addWidget(self.scope)
            note = "逐批检查所选文档的全部片段，跳过已有证据或待审核的问题。未找到证据时保持未标注。"
        box.addWidget(label(note, "muted", True))
        row = QHBoxLayout()
        row.addWidget(label("发送给模型的文档", "subhead"), 1)
        row.addWidget(command("全选", lambda: self.toggle(True)))
        row.addWidget(command("清空", lambda: self.toggle(False)))
        box.addLayout(row)
        self.docs = listing()
        for entry in self.entries:
            item = QListWidgetItem(f"{entry.name}   ·   {entry.chunks} 个片段   ·   {entry.document_id[:8]}")
            item.setCheckState(Qt.CheckState.Unchecked)
            self.docs.addItem(item)
        box.addWidget(self.docs, 1)
        self.estimate = label("", "notice", True)
        box.addWidget(self.estimate)
        box.addWidget(label("确认后将发送文件名、片段原文" + ("及待标注问题" if not generate else "") +
                            "，可能产生费用。模型建议经人工确认后才计入正式数据集。", "fine", True))
        actions = QHBoxLayout()
        actions.addStretch()
        actions.addWidget(command("取消", self.reject, ""))
        self.start = command("确认发送并生成" if generate else "确认发送并标注", self.accept, "primary")
        actions.addWidget(self.start)
        box.addLayout(actions)
        self.docs.itemChanged.connect(self.update_estimate)
        self.count.valueChanged.connect(self.update_estimate)
        self.name.textChanged.connect(self.update_estimate)
        self.scope.currentIndexChanged.connect(self.update_estimate)
        self.update_estimate()

    def toggle(self, checked):
        self.docs.blockSignals(True)
        for i in range(self.docs.count()):
            self.docs.item(i).setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        self.docs.blockSignals(False)
        self.update_estimate()

    def update_estimate(self):
        self.chosen = [entry for i, entry in enumerate(self.entries)
                       if self.docs.item(i).checkState() == Qt.CheckState.Checked]
        chunks = sum(d.chunks for d in self.chosen)
        n = self.count.value() if self.generate else len(self.scope.currentData())
        self.calls = request_count(chunks, n, self.generate)
        name = self.name.text().strip()
        valid = not self.generate or (name and name.casefold() not in self.names)
        if not chunks:
            hint = "请勾选至少一份文档。"
        elif self.generate and len(self.chosen) > CHUNKS * self.calls:
            hint = f"为覆盖每份文档，请增加题数或减少文档（每 {QUESTIONS} 题最多 {CHUNKS} 份）。"
            valid = False
        elif not valid:
            hint = "请输入新数据集名称。" if not name else "数据集名称已存在，请更换。"
        else:
            hint = f"已选 {len(self.chosen)} 份文档  ·  {n} 道题  ·  预计 {self.calls} 次模型请求"
        self.estimate.setText(hint)
        self.start.setEnabled(bool(chunks and n and valid))


class Progress(QProgressDialog):
    advanced = Signal(int, int)

    def __init__(self, parent, total):
        super().__init__("正在读取文档…", "停止后续请求", 0, total, parent)
        self.setWindowTitle("测试数据准备")
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setMinimumWidth(420)
        self.setAutoClose(False)
        self.setAutoReset(False)
        self.stop = Event()
        self.canceled.connect(self.stop.set)
        self.advanced.connect(self.advance)

    def advance(self, current, total):
        if not self.stop.is_set():
            self.setLabelText(f"模型请求 {current} / {total}   ·   已完成的批次将保留")
            self.setValue(current-1)


def launch(page, generate):
    host = page.host
    if not host.entries:
        host.show_notice("资料库为空", "请先导入要用于测试的资料。")
        return
    if not host.use_llm:
        host.show_notice("请先启用模型问答", "在「模型设置」中配置并启用模型，再返回测试中心。")
        return
    if not generate and not page.eligible():
        host.show_notice("没有可标注的问题", "请先添加问题，或处理待审核的建议。")
        return
    setup = Setup(page, generate)
    if not setup.exec():
        setup.deleteLater()
        return
    key = None if generate else page.key
    args = (host.workspace, page.store, setup.model, setup.chosen, key, setup.scope.currentData() or [],
            setup.name.text().strip(), setup.count.value(), setup.category.currentData())
    progress = Progress(host, setup.calls)
    setup.deleteLater()
    progress.show()

    def finish(result):
        cancelled = progress.stop.is_set()
        progress.reset()
        progress.deleteLater()
        if result.key:
            page.reload(result.key)
            if result.proposed:
                page.switch(True)
        state = "已停止" if cancelled or result.error else "已完成"
        host.status.setText(f"{state} · 新增 {result.proposed} 条待审核建议")
        if result.error:
            host.show_notice("模型任务中断", result.error + f"\n已保存 {result.proposed} 条建议。")
        elif not cancelled and result.processed > result.proposed:
            reason = "资料不足或题目重复" if generate else "模型未找到相关证据"
            host.show_notice("部分问题没有建议", f"已生成 {result.proposed} 条建议。"
                              f"另有 {result.processed-result.proposed} 道题因{reason}未进入审核。")

    def fail(message):
        progress.reset()
        progress.deleteLater()
        page.reload(page.key)
        host.show_notice("任务未完成", message)

    host.start_task("模型处理中…", lambda: run(*args, progress.stop, progress.advanced.emit), finish, fail)
