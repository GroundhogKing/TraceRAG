import sqlite3
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QVBoxLayout)

from .llm import WorkspaceError
from .widgets import button, label


class KnowledgeDialog(QDialog):
    def __init__(self, host, base=None):
        super().__init__(host)
        self.archive = host.workspace.archive
        self.key = base.id if base else None
        self.setWindowTitle("编辑知识库" if base else "新建知识库")
        self.resize(540, 490)
        box = QVBoxLayout(self)
        box.setContentsMargins(22, 20, 22, 20)
        box.setSpacing(12)
        box.addWidget(label(self.windowTitle(), "title"))
        self.name = QLineEdit(base.name if base else "")
        self.name.setPlaceholderText("知识库名称")
        self.name.setMaxLength(60)
        box.addWidget(self.name)
        box.addWidget(label("勾选已导入的文档。同一份文档可加入多个知识库。", "muted", True))
        self.docs = QListWidget()
        check = Path(__file__).with_name("check.svg").resolve().as_posix()
        self.docs.setStyleSheet(f"""
            QListWidget::indicator {{
                width: 16px; height: 16px; border-radius: 4px;
                background: white; border: 1px solid #918baa;
            }}
            QListWidget::indicator:checked {{
                background: #6047c8; border-color: #6047c8; image: url("{check}");
            }}
        """)
        self.docs.setAccessibleName("知识库文档")
        members = set(base.documents) if base else set()
        for entry in host.entries:
            item = QListWidgetItem(f"{entry.name}   ·   {entry.chunks} 个片段   ·   {entry.document_id[:8]}", self.docs)
            item.setData(Qt.ItemDataRole.UserRole, entry.document_id)
            item.setCheckState(Qt.CheckState.Checked if entry.document_id in members else Qt.CheckState.Unchecked)
        box.addWidget(self.docs, 1)
        self.notice = label("", "notice", True)
        box.addWidget(self.notice)
        self.docs.itemChanged.connect(self.update_count)
        self.update_count()
        actions = QHBoxLayout()
        if base:
            delete = button("删除知识库", role="quiet")
            delete.setAutoDefault(False)
            delete.clicked.connect(self.delete_base)
            actions.addWidget(delete)
        actions.addStretch()
        cancel = button("取消", role="quiet")
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        save = button("保存", role="primary")
        save.setDefault(True)
        save.clicked.connect(self.save)
        actions.addWidget(save)
        box.addLayout(actions)

    def selected(self):
        return [item.data(Qt.ItemDataRole.UserRole) for item in
                (self.docs.item(i) for i in range(self.docs.count()))
                if item.checkState() == Qt.CheckState.Checked]

    def update_count(self):
        self.notice.setText(f"已选 {len(self.selected())} / {self.docs.count()} 份文档" if self.docs.count()
                            else "请先导入资料，再编辑知识库添加文档。")

    def save(self):
        try:
            self.key = self.archive.save_base(self.name.text(), self.selected(), self.key)
        except (WorkspaceError, sqlite3.Error) as error:
            self.notice.setText(str(error))
            return
        self.accept()

    def delete_base(self):
        if QMessageBox.question(self, "删除知识库", "确认删除此知识库？资料库中的文档和其他知识库会保留。") != QMessageBox.StandardButton.Yes:
            return
        try:
            self.archive.delete_base(self.key)
        except sqlite3.Error as error:
            self.notice.setText(str(error))
            return
        self.accept()
