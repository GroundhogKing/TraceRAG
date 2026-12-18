from pathlib import Path
from sqlite3 import Error

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFileDialog, QInputDialog, QLineEdit, QListWidget, QListWidgetItem,
    QMenu, QMessageBox,
)

from .widgets import clear_widgets, icon, label


class ConversationPanel:
    def build_history(self, column):
        column.addSpacing(12)
        column.addWidget(label("历史会话", "section"))
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索标题或对话内容")
        self.search.setClearButtonEnabled(True)
        column.addWidget(self.search)
        self.chats = QListWidget()
        self.chats.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.chats.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.chats.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.chats.customContextMenuRequested.connect(self.chat_menu)
        self.chats.itemClicked.connect(self.restore_chat)
        self.chats.itemActivated.connect(self.restore_chat)
        self.search.textChanged.connect(self.refresh_history)
        column.addWidget(self.chats, 1)
        self.controls.append(self.chats)
        self.refresh_history()

    def refresh_history(self):
        self.chats.clear()
        rows = self.history.search(self.search.text().strip())
        for r in rows:
            item = QListWidgetItem(icon("spark" if r["pinned"] else "chat"), r["title"])
            item.setData(Qt.ItemDataRole.UserRole, dict(r))
            item.setToolTip(f"{r['title']}\n{r['updated']} · {r['total']} 轮")
            self.chats.addItem(item)
            if r["id"] == self.chat_id:
                self.chats.setCurrentItem(item)
        if not rows:
            empty = QListWidgetItem("没有匹配的会话" if self.search.text() else "提问后自动保存")
            empty.setFlags(Qt.ItemFlag.NoItemFlags)
            self.chats.addItem(empty)
        self.manage.setVisible(self.chat_id is not None)

    def restore_chat(self, item):
        info = item.data(Qt.ItemDataRole.UserRole)
        if self.worker or not info:
            return
        self.chat_id = info["id"]
        turns = self.history.turns(self.chat_id)
        self.open_chat()
        self.manage.show()
        self.status.clear()
        self.question.clear()
        self.welcome = None
        clear_widgets(self.messages)
        for t in turns:
            self.add_message(t.question, is_user=True)
            self.add_message(t.answer.text, generated=t.answer.generated, sources=t.answer.sources, trace=t.answer.trace,
                             title=f"{t.mode}  ·  {t.created[:16]}")
        self.show_sources(turns[-1].answer.sources)
        self.scope.setCurrentIndex(self.scope.findData(turns[-1].scope))
        if turns[-1].scope and not self.scope.currentData():
            self.status.setText("原文档或知识库已移除，请重新选择范围")

    def chat_menu(self, pos=None):
        if self.worker:
            return
        if pos is None:
            info = next((r for r in self.history.search() if r["id"] == self.chat_id), None)
            point = self.manage.mapToGlobal(self.manage.rect().bottomLeft())
        else:
            item = self.chats.itemAt(pos)
            info = item.data(Qt.ItemDataRole.UserRole) if item else None
            point = self.chats.viewport().mapToGlobal(pos)
        if not info:
            return
        chat = info["id"]
        menu = QMenu(self)
        pin = menu.addAction("取消置顶" if info["pinned"] else "置顶会话")
        rename = menu.addAction("重命名")
        export = menu.addAction("导出 Markdown")
        menu.addSeparator()
        delete = menu.addAction("删除会话")
        action = menu.exec(point)
        menu.deleteLater()
        try:
            if action is pin:
                self.history.edit(chat, info["title"], not info["pinned"])
            elif action is rename:
                title, ok = QInputDialog.getText(self, "重命名", "会话标题", text=info["title"])
                if ok and title.strip():
                    self.history.edit(chat, title.strip()[:80], info["pinned"])
            elif action is delete:
                if QMessageBox.question(self, "删除会话", "永久删除该会话及引用快照？",
                                        QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
                    self.history.delete(chat)
                    if self.chat_id == chat:
                        self.new_chat()
            elif action is export:
                path, _ = QFileDialog.getSaveFileName(self, "导出会话", f"TraceRAG-{chat}.md", "Markdown (*.md)")
                if path:
                    Path(path).write_text(self.history.markdown(chat), encoding="utf-8")
                    self.status.setText("会话已导出")
            self.refresh_history()
        except (OSError, Error):
            self.show_notice("操作失败", "请检查磁盘空间和文件权限。")
