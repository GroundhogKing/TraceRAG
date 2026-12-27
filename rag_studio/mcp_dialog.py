import json
import sqlite3

from PySide6.QtCore import QTimer, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QDialog, QHBoxLayout, QHeaderView,
    QMessageBox, QPlainTextEdit, QTableWidget, QTableWidgetItem, QVBoxLayout, QTabWidget, QWidget, QGridLayout,
)

from .llm import WorkspaceError
from .mcp_server import DEFAULT_PORT, HOST, RESOURCES, TOOLS
from .mcp_storage import MAX_CALLS
from .rest_routes import PREFIX, ROUTES
from .widgets import Stepper, button, label, panel


class McpDialog(QDialog):
    def __init__(self, parent, *, rest=False):
        super().__init__(parent)
        self.server = parent.mcp
        self.db = parent.history.db
        row = self.db.execute("SELECT config FROM preferences WHERE id=4").fetchone()
        config = json.loads(row[0]) if row else {}
        self.setWindowTitle("本机服务 · MCP 与 REST API")
        self.setFixedWidth(656)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(14)
        header = QHBoxLayout()
        header.addWidget(label("本机服务", "title"))
        header.addStretch()
        self.status = label("", "notice")
        header.addWidget(self.status)
        layout.addLayout(header)
        layout.addWidget(label("仅监听本机。两种协议共用端口和令牌，权限独立。开放全文后，客户端可读取所有库内文档。", "muted", True))

        connection = panel("card")
        box = QVBoxLayout(connection)
        box.setContentsMargins(16, 14, 16, 14)
        box.setSpacing(10)
        protocols = QHBoxLayout()
        protocols.addWidget(label("启动时开启", "section"))
        self.enable_mcp = QCheckBox("MCP 服务")
        self.enable_rest = QCheckBox("REST API")
        self.enable_mcp.setChecked(config.get("mcp_enabled", bool(row) or not rest))
        self.enable_rest.setChecked(config.get("rest_enabled", not row and rest))
        for check in (self.enable_mcp, self.enable_rest):
            protocols.addSpacing(12)
            protocols.addWidget(check)
            check.toggled.connect(self.refresh)
        protocols.addStretch()
        box.addLayout(protocols)
        address = QHBoxLayout()
        self.url = label("", "subhead")
        address.addWidget(self.url, 1)
        address.addWidget(label("端口", "section"))
        self.port = Stepper(1024, 65535, config.get("port", DEFAULT_PORT), "本机服务端口", width=134)
        address.addWidget(self.port)
        box.addLayout(address)
        actions = QHBoxLayout()
        self.address = button("复制地址")
        self.token = button("复制令牌")
        self.address.clicked.connect(lambda: self.copy(self.url.text(), "地址已复制"))
        self.token.clicked.connect(self.copy_token)
        self.rotate = button("重新生成令牌")
        self.rotate.clicked.connect(self.rotate_token)
        actions.addWidget(self.address)
        actions.addWidget(self.token)
        actions.addWidget(self.rotate)
        actions.addStretch()
        actions.addWidget(label("固定令牌 · 加密保存", "fine"))
        box.addLayout(actions)
        layout.addWidget(connection)

        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        tools = QWidget()
        self.tabs.addTab(tools, "MCP 服务")
        box = QVBoxLayout(tools)
        box.setContentsMargins(16, 14, 16, 16)
        box.setSpacing(12)
        def choices(heading, items, selected):
            box.addWidget(label(heading, "section"))
            checks = {}
            for name, title in items.items():
                check = QCheckBox(title)
                check.setChecked(name in selected)
                check.toggled.connect(self.refresh)
                checks[name] = check
                line = QHBoxLayout()
                line.addWidget(check, 1)
                line.addWidget(label(name, "fine"))
                box.addLayout(line)
            return checks

        self.checks = choices("可用工具  ·  只读", TOOLS, config.get("tools", TOOLS))
        # Preserve the original permissions when upgrading a tools-only profile.
        self.resource_checks = choices("可用资源  ·  只读", RESOURCES, config.get("resources", () if row else RESOURCES))
        rest_page = QWidget()
        self.tabs.addTab(rest_page, "REST API")
        grid = QGridLayout(rest_page)
        grid.setContentsMargins(16, 14, 16, 14)
        grid.setVerticalSpacing(10)
        grid.setHorizontalSpacing(12)
        grid.setColumnStretch(2, 1)
        self.rest_heading = label("", "section")
        grid.addWidget(self.rest_heading, 0, 0, 1, 3)
        self.rest_checks = {}
        names = dict(list_knowledge_bases="知识库列表", list_documents="文档列表",
                     search="检索片段", get_chunk="片段与上下文",
                     knowledge_bases="知识库详情", documents="文档全文")
        selected = config.get("rest", ROUTES)
        for index, (name, (method, path)) in enumerate(ROUTES.items(), 1):
            check = QCheckBox(names[name])
            check.setChecked(name in selected)
            check.toggled.connect(self.refresh)
            self.rest_checks[name] = check
            grid.addWidget(check, index, 0)
            badge = label(method)
            badge.setAlignment(Qt.AlignCenter)
            badge.setFixedSize(48, 22)
            fg, bg = ("#176a57", "#e1f5ee") if method == "GET" else ("#5944b5", "#eeeaff")
            badge.setStyleSheet(f"color:{fg};background:{bg};border-radius:6px;font-size:11px;font-weight:700")
            grid.addWidget(badge, index, 1)
            route = label(path, "fine")
            route.setTextInteractionFlags(Qt.TextSelectableByMouse)
            route.setToolTip(method + " " + PREFIX + path)
            grid.addWidget(route, index, 2)
        self.rest_docs = QCheckBox("开放本机 Swagger UI 和 OpenAPI 文档")
        self.rest_docs.setChecked(config.get("rest_docs", False))
        self.rest_docs.toggled.connect(self.refresh)
        self.open_docs = button("打开文档", "arrow", hint="在浏览器中打开本机 Swagger UI")
        self.open_docs.clicked.connect(self.browse_docs)
        docs_row = QHBoxLayout()
        docs_row.addWidget(self.rest_docs)
        docs_row.addStretch()
        docs_row.addWidget(self.open_docs)
        grid.addLayout(docs_row, 7, 0, 1, 3)
        grid.addWidget(label("文档页无需令牌。调试接口时，在 Authorize 中粘贴令牌。", "fine"), 8, 0, 1, 3)
        self.tabs.setCurrentIndex(1 if rest else 0)
        self.tabs.currentChanged.connect(self.refresh)
        layout.addWidget(label("启动时保存设置。停止服务会同时关闭两种协议。关闭窗口后继续运行，退出应用时停止。", "fine", True))
        footer = QHBoxLayout()
        self.calls = button("调用记录", "document")
        self.calls.clicked.connect(self.show_calls)
        footer.addWidget(self.calls)
        self.message = label("", "notice", True)
        footer.addWidget(self.message, 1)
        close = button("关闭窗口")
        close.clicked.connect(self.accept)
        footer.addWidget(close)
        self.toggle = button("启动服务", role="primary")
        self.toggle.setDefault(True)
        self.toggle.setFocus()
        self.toggle.clicked.connect(self.toggle_service)
        footer.addWidget(self.toggle)
        layout.addLayout(footer)
        self.port.valueChanged.connect(self.refresh)
        self.timer = QTimer(self)
        self.shown_error = ""
        self.timer.timeout.connect(self.refresh)
        self.refresh()

    def browse_docs(self):
        if not QDesktopServices.openUrl(QUrl(f"http://{HOST}:{self.port.value()}/docs")):
            self.message.setText("无法打开浏览器")

    def copy(self, text, message):
        QApplication.clipboard().setText(text)
        self.message.setText(message)

    def copy_token(self):
        try:
            self.copy(self.server.access_token(), "令牌已复制，请妥善保管")
        except WorkspaceError as exc:
            QMessageBox.warning(self, "无法复制令牌", str(exc))

    def rotate_token(self):
        if QMessageBox.question(self, "重新生成令牌", "旧令牌将立即失效，所有客户端都需要更新令牌。继续吗？",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            self.server.access_token(rotate=True)
            self.message.setText("已更换，请复制新令牌")
        except WorkspaceError as exc:
            QMessageBox.warning(self, "更换失败", str(exc))

    def show_calls(self):
        dialog = CallDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def refresh(self):
        active = self.server.active
        running = self.server.running
        if active and not self.timer.isActive():
            self.timer.start(200)
        if not active:
            self.timer.stop()
        state = "已停止"
        if active:
            state = "正在停止…" if self.server.stopping else ("运行中" if running else "正在启动…")
        self.status.setText(state)
        mcp = self.enable_mcp.isChecked()
        rest = self.enable_rest.isChecked()
        self.parent().mcp_button.setText("MCP 服务  ·  运行中" if running and mcp else "MCP 服务")
        self.parent().rest_button.setText("REST API  ·  运行中" if running and rest else "REST API")
        for widget in (self.port, self.enable_mcp, self.enable_rest):
            widget.setEnabled(not active)
        showing_rest = self.tabs.currentIndex() == 1
        path = PREFIX if showing_rest else "/mcp"
        self.url.setText(f"http://{HOST}:{self.port.value()}{path}")
        self.address.setEnabled(rest if showing_rest else mcp)
        options = [*self.checks.values(), *self.resource_checks.values()]
        for check in options:
            check.setEnabled(mcp and not active)
        for check in (*self.rest_checks.values(), self.rest_docs):
            check.setEnabled(rest and not active)
        self.open_docs.setEnabled(running and rest and self.rest_docs.isChecked())
        count = sum(check.isChecked() for check in self.rest_checks.values())
        self.rest_heading.setText(f"只读接口  ·  已选 {count} / {len(ROUTES)}" if rest else "请在上方勾选 REST API")
        self.toggle.setText("停止服务" if active else "启动服务")
        valid = (mcp or rest) and (not mcp or any(c.isChecked() for c in options)) and (not rest or count > 0)
        self.toggle.setEnabled(running or (not active and valid))
        self.toggle.setToolTip("" if valid else "请为每种已开启的协议至少选择一项能力。")
        if self.shown_error != self.server.error:
            self.shown_error = self.server.error
            self.message.setText(self.shown_error)

    def toggle_service(self):
        self.message.clear()
        if self.server.active:
            self.server.stop()
        else:
            tools = [name for name, check in self.checks.items() if check.isChecked()]
            resources = [name for name, check in self.resource_checks.items() if check.isChecked()]
            rest = [name for name, check in self.rest_checks.items() if check.isChecked()]
            port = self.port.value()
            mcp_enabled = self.enable_mcp.isChecked()
            rest_enabled = self.enable_rest.isChecked()
            docs = self.rest_docs.isChecked()
            config = dict(port=port, tools=tools, resources=resources, mcp_enabled=mcp_enabled,
                          rest_enabled=rest_enabled, rest=rest, rest_docs=docs)
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO preferences VALUES(4, ?)",
                                (json.dumps(config),))
            try:
                self.server.start(port, tools if mcp_enabled else (), resources if mcp_enabled else (),
                                  rest=rest if rest_enabled else (), rest_docs=rest_enabled and docs)
            except WorkspaceError as exc:
                QMessageBox.warning(self, "启动失败", str(exc))
        self.refresh()


class CallDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.server = parent.server
        self.bases = {b.id: b.name for b in parent.parent().bases.values()}
        self.docs = {d.document_id: d.name for d in parent.parent().entries}
        self.rows = []
        self.setWindowTitle("客户端调用记录")
        self.resize(940, 570)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(12)
        header = QHBoxLayout()
        header.addWidget(label("客户端调用记录", "title"))
        header.addStretch()
        self.count = label("", "notice")
        header.addWidget(self.count)
        self.clear_button = button("清空记录")
        self.clear_button.clicked.connect(self.clear)
        header.addWidget(self.clear_button)
        layout.addLayout(header)
        layout.addWidget(label(f"保留最近 {MAX_CALLS} 次 MCP 和 REST 调用。客户端根据请求头推测。记录不含令牌、检索词或文档原文。", "muted", True))
        columns = ["本地时间", "协议", "客户端", "操作", "知识库", "状态", "返回数", "耗时"]
        self.table = QTableWidget(0, len(columns))
        self.table.setHorizontalHeaderLabels(columns)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setStyleSheet("""
            QTableWidget { background: white; alternate-background-color: #f7f8fc;
                border: 1px solid #e5e6f1; selection-background-color: #eeeafd; selection-color: #48359e; }
            QHeaderView::section { background: #efeff8; color: #535871; padding: 7px; border: none; }
            QTableWidget::item { padding: 4px; font-size: 13px; }
        """)
        for i, width in enumerate((163, 62, 112, 173, 110, 70, 73, 85)):
            self.table.setColumnWidth(i, width)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        self.table.currentCellChanged.connect(self.details)
        layout.addWidget(self.table, 1)
        layout.addWidget(label("文档来源  ·  选择一条记录查看", "section"))
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setFixedHeight(85)
        layout.addWidget(self.detail)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.reload)
        self.timer.start(1500)
        self.reload()

    def reload(self):
        try:
            rows = self.server.storage.recent()
        except (OSError, sqlite3.Error):
            self.count.setText("读取失败，请检查数据目录")
            return
        self.count.setText(self.server.log_error or f"共 {len(rows)} 条")
        self.clear_button.setEnabled(bool(rows))
        if rows and self.rows and rows[0]["id"] == self.rows[0]["id"] and len(rows) == len(self.rows):
            return
        index = self.table.currentRow()
        selected = self.rows[index]["id"] if index >= 0 else None
        self.table.blockSignals(True)
        self.rows = rows
        self.table.setRowCount(len(rows))
        target = 0
        for i, row in enumerate(rows):
            if row["id"] == selected:
                target = i
            base = self.bases.get(row["base"], "已删除" if row["base"] else "—")
            values = (row["local_time"], row["protocol"], row["client"], row["tool"], base, row["status"],
                      row["total"] if row["total"] is not None else "—", f"{row['elapsed']} ms")
            for j, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                if j == 1 or j >= 5:
                    item.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(i, j, item)
        if rows:
            self.table.selectRow(target)
        self.table.blockSignals(False)
        self.details()

    def details(self):
        i = self.table.currentRow()
        if i < 0:
            self.detail.setPlainText("暂无调用记录。客户端发起调用后，记录会自动显示在这里。")
            return
        row = self.rows[i]
        refs = json.loads(row["refs"])
        lines = [f"{self.docs.get(doc, doc[:10])}  ·  " + (f"片段 {chunk}" if chunk else "文档全文")
                 for doc, chunk in refs]
        self.detail.setPlainText("\n".join(lines) or "本次调用没有返回文档片段。")

    def clear(self):
        if QMessageBox.question(self, "清空记录", "确定清空所有 MCP 和 REST 调用记录？此操作无法撤销。",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
            try:
                self.server.storage.clear()
                self.reload()
            except (sqlite3.Error, OSError):
                QMessageBox.warning(self, "清空失败", "请检查数据目录。")
