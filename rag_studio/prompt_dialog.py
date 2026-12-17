import sqlite3
from uuid import uuid4
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QVBoxLayout, QListWidget,
                               QLineEdit, QPlainTextEdit, QMessageBox)
from .prompts import MODES, Template
from .widgets import label, button, panel


class PromptDialog(QDialog):
    def __init__(self, parent, library):
        super().__init__(parent)
        self.library = library
        self.items = dict(library.items)
        self.setWindowTitle("Prompt 模板")
        self.resize(820, 560)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 20, 22, 18)
        outer.setSpacing(12)
        outer.addWidget(label("Prompt 模板", "title"))
        outer.addWidget(label("模板用于模型回答。原问题、历史和参考片段由程序自动添加，无需填写占位符。", "muted", True))
        body = QHBoxLayout()
        body.setSpacing(16)
        outer.addLayout(body, 1)
        left = QVBoxLayout()
        self.listing = QListWidget()
        self.listing.setFixedWidth(190)
        self.listing.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.listing.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.empty = label("暂无模板\n在右侧填写第一份模板", "muted", True)
        self.empty.setFixedWidth(190)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        left.addWidget(self.empty, 1)
        left.addWidget(self.listing, 1)
        add = button("新建模板", "plus")
        add.clicked.connect(lambda: self.create(False))
        left.addWidget(add)
        body.addLayout(left)
        card = panel("card")
        body.addWidget(card, 1)
        edit = QVBoxLayout(card)
        edit.setContentsMargins(18, 14, 18, 16)
        edit.setSpacing(9)
        row = QHBoxLayout()
        self.kind = label("", "section")
        row.addWidget(self.kind, 1)
        self.clone = button("复制为新模板", role="quiet")
        self.clone.clicked.connect(lambda: self.create(True))
        row.addWidget(self.clone)
        self.remove = button("删除", role="quiet")
        self.remove.clicked.connect(self.delete_template)
        row.addWidget(self.remove)
        edit.addLayout(row)
        self.name = QLineEdit()
        self.name.setMaxLength(32)
        self.name.setPlaceholderText("输入模板名称")
        self.name.setAccessibleName("模板名称")
        edit.addWidget(self.name)
        edit.addWidget(label("回答模式", "section"))
        modes = QHBoxLayout()
        self.buttons = {}
        for key, (title, hint) in MODES.items():
            b = button(title, role="choice", hint=hint)
            b.setCheckable(True)
            b.clicked.connect(lambda _, k=key: self.switch_mode(k))
            self.buttons[key] = b
            modes.addWidget(b)
        edit.addLayout(modes)
        self.hint = label("", "notice", True)
        edit.addWidget(self.hint)
        title = QHBoxLayout()
        title.addWidget(label("角色与回答要求", "section"), 1)
        self.counter = label("", "fine")
        title.addWidget(self.counter)
        edit.addLayout(title)
        self.body = QPlainTextEdit()
        self.body.setObjectName("excerpt")
        self.body.setAccessibleName("角色与回答要求")
        self.body.setPlaceholderText("描述助手的角色、任务、回答格式和注意事项…")
        edit.addWidget(self.body, 1)
        bottom = QHBoxLayout()
        outer.addLayout(bottom)
        self.preview_button = button("预览系统提示词", "search")
        self.preview_button.clicked.connect(self.preview)
        bottom.addWidget(self.preview_button)
        bottom.addStretch()
        cancel = button("取消")
        cancel.clicked.connect(self.reject)
        self.disable = button("保存并停用模板")
        self.disable.clicked.connect(lambda: self.commit(False))
        self.save = button("保存并使用", "spark", "primary")
        self.save.clicked.connect(lambda: self.commit(True))
        bottom.addWidget(cancel)
        bottom.addWidget(self.disable)
        bottom.addWidget(self.save)
        self.name.textChanged.connect(self.changed)
        self.body.textChanged.connect(self.changed)
        self.listing.currentRowChanged.connect(self.select)
        self.reload(library.selected)

    def reload(self, key):
        self.listing.blockSignals(True)
        self.listing.clear()
        self.listing.addItems([t.name for t in self.items.values()])
        self.listing.blockSignals(False)
        if self.items:
            self.listing.setCurrentRow(list(self.items).index(key) if key else 0)
        else:
            self.select(-1)

    def select(self, index):
        self.key = list(self.items)[index] if index >= 0 else None
        item = self.items.get(self.key, Template("", ""))
        self.kind.setText("模板名称" if self.key else "创建模板")
        for widget in (self.name, self.body):
            widget.blockSignals(True)
        self.name.setText(item.name)
        self.body.setPlainText(item.body)
        for widget in (self.name, self.body):
            widget.blockSignals(False)
        self.switch_mode(item.mode)

    def switch_mode(self, key):
        self.mode = key
        for mode, b in self.buttons.items():
            b.setChecked(mode == key)
        self.hint.setText(MODES[key][1])
        self.changed()

    def changed(self):
        item = Template(self.name.text().strip(), self.body.toPlainText(), self.mode)
        self.counter.setText(f"{len(item.body)} / 6000")
        if self.key is None and (item.name or item.body):
            self.key = uuid4().hex
            self.listing.blockSignals(True)
            self.listing.addItem(item.name)
            self.listing.setCurrentRow(0)
            self.listing.blockSignals(False)
        active = self.key is not None
        self.empty.setVisible(not active)
        self.listing.setVisible(active)
        self.clone.setVisible(active)
        self.remove.setVisible(active)
        self.preview_button.setVisible(active)
        self.disable.setVisible(active)
        self.save.setText("保存并使用" if active else "保存")
        if not active:
            return
        self.items[self.key] = item
        self.listing.currentItem().setText(item.name or "未命名")

    def create(self, clone):
        old = self.items.get(self.key)
        base = old.name[:24] + " 副本" if clone else "新模板"
        name, i = base, 2
        while name in {t.name for t in self.items.values()}:
            name = f"{base} {i}"
            i += 1
        key = uuid4().hex
        self.items[key] = Template(name, old.body, old.mode) if clone else Template(name, "")
        self.reload(key)
        self.name.setFocus()
        self.name.selectAll()

    def delete_template(self):
        msg = "删除此模板？历史回答仍保留当时的提示词。"
        if QMessageBox.question(self, "Prompt 模板", msg, QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No) != QMessageBox.Yes:
            return
        del self.items[self.key]
        self.reload(self.library.selected if self.library.selected in self.items else None)

    def preview(self):
        if self.key is None:
            self.name.setFocus()
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("系统提示词预览 · 不调用模型")
        dialog.resize(540, 400)
        box = QVBoxLayout(dialog)
        item = self.items[self.key]
        for has_sources in ([False] if item.mode == "free" else [True, False]):
            try:
                prompt = item.system(has_sources)
            except ValueError as exc:
                QMessageBox.information(self, "请检查模板", str(exc))
                return
            box.addWidget(label("自由问答" if item.mode == "free" else
                                ("有参考片段" if has_sources else "无参考片段"), "section"))
            text = QPlainTextEdit(prompt)
            text.setReadOnly(True)
            text.setObjectName("excerpt")
            box.addWidget(text)
        dialog.exec()
        dialog.deleteLater()

    def commit(self, use=True):
        try:
            self.library.save(self.items, self.key if use else None)
        except (ValueError, sqlite3.Error) as exc:
            QMessageBox.information(self, "无法保存", str(exc))
            return
        self.accept()

