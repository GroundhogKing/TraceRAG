from pathlib import Path
import sqlite3

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from .widgets import button, clear_widgets, label, panel, scroll_column, symbol


def document_row(entry, report_callback, remove_callback, controls, *, member=False):
    frame = panel("fileRow")
    row = QHBoxLayout(frame)
    row.setContentsMargins(13, 10, 12, 10)
    row.setSpacing(12)
    row.addWidget(symbol("document", 20, 40))
    info = QVBoxLayout()
    info.setSpacing(4)
    info.addWidget(label(entry.name, wrap=True))
    info.addWidget(label(f"{Path(entry.name).suffix[1:].upper()} · {entry.chunks} 个片段 · {entry.document_id[:8]}", "fine"))
    row.addLayout(info, 1)
    report = button("解析报告", "document", "tag")
    report.clicked.connect(lambda: report_callback(entry))
    row.addWidget(report)
    remove = button("移出本库" if member else "移除索引", role="quiet")
    remove.clicked.connect(lambda: remove_callback(entry))
    row.addWidget(remove)
    controls.extend([report, remove])
    return frame


class KnowledgePage(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.key = None
        self.controls = []
        wrapper = QVBoxLayout(self)
        wrapper.setContentsMargins(30, 24, 30, 24)
        content = QWidget()
        content.setMaximumWidth(930)
        wrapper.addWidget(content, 1)
        column = QVBoxLayout(content)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(14)
        nav = QHBoxLayout()
        nav.addWidget(host.action("返回资料库", "library", "quiet", host.open_library))
        nav.addStretch()
        nav.addWidget(host.action("编辑知识库", "sliders", "tag",
                                  lambda: host.edit_base(host.bases[self.key])))
        column.addLayout(nav)
        card = panel("card")
        summary = QHBoxLayout(card)
        summary.setContentsMargins(18, 18, 18, 18)
        summary.setSpacing(14)
        summary.addWidget(symbol("library", 26, 52))
        info = QVBoxLayout()
        self.title = label("", "title", True)
        self.metrics = label("", "muted")
        info.addWidget(self.title)
        info.addWidget(self.metrics)
        summary.addLayout(info, 1)
        self.ask = host.action("在库中提问", "chat", "primary", lambda: host.use_base(self.key))
        summary.addWidget(self.ask)
        column.addWidget(card)
        tools = QHBoxLayout()
        tools.addWidget(label("库内文档", "subhead"), 1)
        tools.addWidget(host.action("导入文件夹", "library", "tag", host.choose_folder))
        tools.addWidget(host.action("导入文件", "upload", "tag", host.choose_files))
        column.addLayout(tools)
        column.addWidget(label("可拖入文件或文件夹，自动包含子文件夹。移出本库后，资料库和其他知识库仍保留该文档。", "fine", True))
        scroll, self.rows = scroll_column()
        column.addWidget(scroll, 1)

    def refresh(self, key):
        self.key = key
        base = self.host.bases[key]
        members = set(base.documents)
        entries = [doc for doc in self.host.entries if doc.document_id in members]
        self.title.setText(base.name)
        self.metrics.setText(f"{len(entries)} 份文档   ·   {sum(doc.chunks for doc in entries)} 个片段")
        self.ask.setVisible(bool(entries))
        self.controls.clear()
        clear_widgets(self.rows)
        if not entries:
            empty = panel("empty")
            box = QVBoxLayout(empty)
            box.setContentsMargins(20, 34, 20, 34)
            box.setAlignment(Qt.AlignmentFlag.AlignCenter)
            box.addWidget(label("知识库还没有文档", "subhead"), alignment=Qt.AlignmentFlag.AlignHCenter)
            box.addWidget(label("导入文件或文件夹，也可以通过「编辑知识库」选择已有文档。", "muted", True))
            self.rows.addWidget(empty)
        for entry in entries:
            self.rows.addWidget(document_row(entry, self.host.open_report, self.remove_member,
                                             self.controls, member=True))

    def remove_member(self, entry):
        try:
            self.host.workspace.archive.remove_member(self.key, entry.document_id)
        except sqlite3.Error as error:
            self.host.show_notice("移出失败", str(error))
            return
        self.host.refresh_library(self.host.entries)
        self.host.status.setText("已移出本库，资料索引已保留")
