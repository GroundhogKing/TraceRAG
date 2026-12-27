from __future__ import annotations

import re
import sqlite3
from queue import SimpleQueue
from threading import Event
from collections.abc import Callable
from pathlib import Path
from hashlib import sha256

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QDialog, QFileDialog, QHBoxLayout, QMainWindow, QMessageBox, QPlainTextEdit,
    QSizePolicy, QStackedWidget, QVBoxLayout, QWidget,
)

from .history import History
from .mcp_dialog import McpDialog
from .mcp_server import McpServer
from .knowledge_dialog import KnowledgeDialog
from .knowledge_page import KnowledgePage, document_row
from .prompts import PromptLibrary, MODES
from .prompt_dialog import PromptDialog
from .inspector import SettingsDialog, TraceDialog
from .conversations import ConversationPanel
from .provider_dialog import ProviderDialog
from .parsing import SUPPORTED_TYPES, IMAGES
from .report_dialog import ParseReport, show_image
from dataclasses import replace
from .evaluation.page import EvaluationPage
from .engine import Answer, ImportReport, LibraryEntry, SAMPLE, Source, Workspace, WorkspaceError, collect_files
from .widgets import SelectBox, AnswerView, QuestionEdit, button, clear_widgets, icon, label, panel, scroll_column, symbol

EXAMPLE_QUESTIONS = (
    "TraceRAG 支持哪些文件格式？",
    "如何启用模型问答？",
    "混合检索是如何工作的？",
)


class TaskSignals(QObject):
    success = Signal(object)
    failure = Signal(str)


class Worker(QRunnable):
    def __init__(self, operation: Callable):
        super().__init__()
        self.operation = operation
        self.signals = TaskSignals()

    def run(self):
        try:
            result = self.operation()
        except WorkspaceError as error:
            self.signals.failure.emit(str(error))
        except Exception as error:
            self.signals.failure.emit(f"操作失败（{type(error).__name__}）。请检查文件、依赖或索引目录后重试。")
        else:
            self.signals.success.emit(result)


class StudioWindow(QMainWindow, ConversationPanel):
    parsing_status = Signal(str)

    def __init__(self, workspace: Workspace):
        super().__init__()
        self.workspace = workspace
        self.mcp = McpServer(workspace)
        self.mcp_dialog = None
        QApplication.instance().aboutToQuit.connect(self.mcp.stop)
        self.history = History(workspace.index_dir.parent / "history.sqlite3")
        self.chat_id = None
        self.options = self.history.options()
        self.prompts = PromptLibrary(self.history.db)
        self.manage = button("会话管理", role="quiet")
        self.manage.clicked.connect(lambda: self.chat_menu())
        self.vision = None
        self.entries: list[LibraryEntry] = []
        workspace.config, self.use_llm, self.mode_warning = self.history.restore_mode(workspace.config)
        self.profiles = {workspace.config.provider: workspace.config}
        self.worker: Worker | None = None
        self.on_success: Callable | None = None
        self.on_failure: Callable | None = None
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.controls = [self.manage]
        self.library_controls = []
        self.setWindowTitle("TraceRAG")
        self.setWindowIcon(icon("logo", size=32))
        self.resize(1320, 830)
        self.setMinimumSize(1040, 710)
        self.setAcceptDrops(True)

        root = QWidget()
        self.setCentralWidget(root)
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.build_sidebar())
        work_area = QWidget()
        work_layout = QVBoxLayout(work_area)
        work_layout.setContentsMargins(0, 0, 0, 0)
        work_layout.setSpacing(0)
        work_layout.addWidget(self.build_header())
        self.pages = QStackedWidget()
        self.pages.addWidget(self.build_chat())
        self.pages.addWidget(self.build_library())
        self.evaluation = EvaluationPage(self)
        self.pages.addWidget(self.evaluation)
        self.knowledge = KnowledgePage(self)
        self.pages.addWidget(self.knowledge)
        self.controls.append(self.evaluation)
        work_layout.addWidget(self.pages, 1)
        layout.addWidget(work_area, 1)
        self.open_chat()
        self.show_sources([])
        self.refresh_library([])
        self.update_mode()

        self.open_shortcut = QShortcut(QKeySequence("Ctrl+O"), self)
        self.open_shortcut.activated.connect(self.choose_files)
        self.new_shortcut = QShortcut(QKeySequence("Ctrl+N"), self)
        self.new_shortcut.activated.connect(self.new_chat)
        QTimer.singleShot(0, lambda: self.start_task("正在打开资料索引…", self.workspace.library, self.refresh_library))

    def action(self, text: str, name: str, role: str, callback: Callable, hint: str = ""):
        widget = button(text, name, role, hint)
        widget.clicked.connect(callback)
        self.controls.append(widget)
        return widget

    def build_sidebar(self):
        frame = panel("sidebar")
        frame.setFixedWidth(236)
        column = QVBoxLayout(frame)
        column.setContentsMargins(16, 22, 16, 17)
        column.setSpacing(6)

        brand = QWidget()
        row = QHBoxLayout(brand)
        row.setContentsMargins(4, 0, 0, 0)
        row.setSpacing(10)
        row.addWidget(symbol("logo", 24, 44, "#5b47c4", "#fff"))
        row.addWidget(label("TraceRAG", "brand"), 1)
        column.addWidget(brand)
        column.addSpacing(20)
        column.addWidget(self.action("新建对话", "plus", "primary", self.new_chat, "新建对话（Ctrl+N）"))
        column.addSpacing(21)
        section = label("工作空间", "section")
        section.setContentsMargins(10, 0, 0, 4)
        column.addWidget(section)
        self.chat_nav = button("知识问答", "chat", "nav")
        self.library_nav = button("资料库", "library", "nav")
        self.eval_nav = button("测试中心", "evaluation", "nav")
        for widget, callback in [(self.chat_nav, self.open_chat), (self.library_nav, self.open_library),
                                 (self.eval_nav, self.open_evaluation)]:
            widget.setCheckable(True)
            widget.clicked.connect(callback)
            column.addWidget(widget)
        self.build_history(column)
        self.chats.setMinimumHeight(42)

        metric = panel("metric")
        box = QVBoxLayout(metric)
        box.setContentsMargins(13, 12, 13, 12)
        box.setSpacing(4)
        box.addWidget(label("资料索引", "section"))
        self.doc_count = label("0 份文档", "docCount")
        box.addWidget(self.doc_count)
        self.chunk_count = label("0 个片段 · ChromaDB", "fine")
        box.addWidget(self.chunk_count)
        column.addWidget(metric)
        self.mcp_button = button("MCP 服务", "server", "nav")
        self.mcp_button.clicked.connect(self.mcp_settings)
        column.addWidget(self.mcp_button)
        self.rest_button = button("REST API", "api", "nav")
        self.rest_button.clicked.connect(lambda: self.mcp_settings(rest=True))
        column.addWidget(self.rest_button)
        column.addWidget(self.action("Prompt 模板", "document", "nav", self.prompt_settings))
        column.addWidget(self.action("模型设置", "sliders", "nav", self.model_settings))
        return frame

    def mcp_settings(self, *, rest=False):
        if self.mcp_dialog is None:
            self.mcp_dialog = McpDialog(self, rest=rest)
        self.mcp_dialog.tabs.setCurrentIndex(1 if rest else 0)
        self.mcp_dialog.refresh()
        self.mcp_dialog.exec()

    def build_header(self):
        header = panel("header")
        header.setFixedHeight(69)
        row = QHBoxLayout(header)
        row.setContentsMargins(28, 0, 24, 0)
        row.setSpacing(12)
        self.breadcrumb = label("知识问答", "subhead")
        row.addWidget(self.breadcrumb)
        row.addWidget(self.manage)
        row.addStretch(1)
        self.status = label("", "notice")
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.parsing_status.connect(self.status.setText)
        self.workspace.progress = self.parsing_status.emit
        row.addWidget(self.status, 3)
        self.mode_badge = self.action("本地检索", "search", "tag", self.model_settings, "切换问答模式")
        row.addWidget(self.mode_badge)
        row.addWidget(self.action("导入资料", "upload", "primary", self.choose_files, "导入资料（Ctrl+O）"))
        return header

    def build_chat(self):
        page = QWidget()
        layout = QHBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        center = QWidget()
        column = QVBoxLayout(center)
        column.setContentsMargins(24, 24, 24, 22)
        column.setSpacing(12)
        self.chat_scroll, self.messages = scroll_column()
        self.chat_scroll.setMaximumWidth(876)
        self.messages.setContentsMargins(1, 3, 9, 8)
        self.messages.setSpacing(18)
        column.addWidget(self.chat_scroll, 1)
        composer = self.build_composer()
        composer.setMaximumWidth(866)
        column.addWidget(composer)
        center.setMaximumWidth(914)
        viewport = QHBoxLayout()
        viewport.setContentsMargins(0, 0, 0, 0)
        viewport.addWidget(center, 1)
        layout.addLayout(viewport, 1)
        self.source_rail = self.build_sources()
        layout.addWidget(self.source_rail)
        self.show_welcome()
        return page

    def show_welcome(self):
        self.welcome = QWidget()
        self.welcome.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        content = QVBoxLayout(self.welcome)
        content.setContentsMargins(0, 66, 0, 12)
        content.setSpacing(12)
        center = Qt.AlignmentFlag.AlignHCenter
        content.addWidget(symbol("spark", 28, 54), alignment=center)
        content.addWidget(label("想了解什么？", "welcomeTitle"), alignment=center)
        content.addSpacing(15)
        examples = panel("card")
        examples.setFixedWidth(470)
        group = QVBoxLayout(examples)
        group.setContentsMargins(14, 10, 14, 12)
        group.setSpacing(3)
        heading = QHBoxLayout()
        heading.setContentsMargins(10, 0, 0, 4)
        heading.addWidget(label("README.md", "subhead"))
        heading.addStretch()
        self.hero_sample = button("载入示例", "document", "quiet")
        self.hero_sample.clicked.connect(lambda: self.load_sample())
        heading.addWidget(self.hero_sample)
        group.addLayout(heading)
        self.prompt_buttons = []
        for question in EXAMPLE_QUESTIONS:
            prompt = button(question, "arrow", "prompt")
            prompt.clicked.connect(lambda _checked=False, text=question: self.load_sample(text))
            group.addWidget(prompt)
            self.prompt_buttons.append(prompt)
        content.addWidget(examples, alignment=center)
        self.messages.addWidget(self.welcome)

    def build_composer(self):
        composer = panel("composer")
        composer.setMinimumHeight(114)
        layout = QVBoxLayout(composer)
        layout.setContentsMargins(14, 10, 11, 9)
        layout.setSpacing(4)
        self.question = QuestionEdit()
        self.question.setObjectName("question")
        self.question.setAccessibleName("问题输入框")
        self.question.setPlaceholderText("关于你的资料，想问些什么？")
        self.question.setFixedHeight(51)
        self.question.setTabChangesFocus(True)
        self.question.textChanged.connect(self.update_controls)
        self.question.submit.connect(self.send)

        def style_focus(active: bool):
            composer.setProperty("active", active)
            composer.style().unpolish(composer)
            composer.style().polish(composer)

        self.question.focus_changed.connect(style_focus)
        layout.addWidget(self.question)
        tools = QHBoxLayout()
        self.scope = SelectBox("library")
        self.scope.setFixedWidth(169)
        self.scope.setPlaceholderText("请选择资料范围")
        self.scope.setAccessibleName("检索范围")
        self.scope.currentIndexChanged.connect(lambda: self.scope.setToolTip(self.scope.currentText()))
        self.controls.append(self.scope)
        tools.addWidget(self.scope)
        self.strategy = self.action(self.options.title, "sliders", "tag", self.retrieval_settings, "检索设置")
        tools.addWidget(self.strategy)
        self.template_button = self.action("", "spark", "tag", self.prompt_settings)
        tools.addWidget(self.template_button)
        tools.addStretch(1)
        self.question.setToolTip("Enter 发送 · Shift+Enter 换行")
        self.send_button = button("", "send", "send", "发送问题")
        self.send_button.clicked.connect(self.send)
        tools.addWidget(self.send_button)
        self.stop_button = button("停止生成", role="primary")
        self.stop_button.hide()
        tools.addWidget(self.stop_button)
        layout.addLayout(tools)
        return composer

    def build_sources(self):
        rail = panel("rail")
        rail.setFixedWidth(265)
        column = QVBoxLayout(rail)
        column.setContentsMargins(17, 25, 17, 19)
        column.setSpacing(12)
        header = QHBoxLayout()
        header.addWidget(symbol("document", 18, 32))
        header.addWidget(label("参考资料", "subhead"), 1)
        self.source_count = label("0", "sourceNumber")
        self.source_count.setFixedSize(25, 22)
        self.source_count.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(self.source_count)
        column.addLayout(header)
        self.source_scroll, self.source_list = scroll_column()
        self.source_list.setContentsMargins(0, 0, 5, 0)
        self.source_list.setSpacing(9)
        column.addWidget(self.source_scroll, 1)
        return rail

    def build_library(self):
        page, self.file_list = scroll_column()
        content = QWidget()
        content.setMaximumWidth(930)
        column = QVBoxLayout(content)
        column.setContentsMargins(0, 3, 0, 0)
        column.setSpacing(14)
        header = QHBoxLayout()
        header.addWidget(label("资料库", "title"), 1)
        header.addWidget(self.action("导入文件夹", "upload", "tag", self.choose_folder))
        header.addWidget(self.action("新建知识库", "library", "tag", lambda: self.edit_base()))
        self.vision_button = self.action("视觉分析 · 关闭", "sliders", "tag", self.configure_vision)
        header.addWidget(self.vision_button)
        column.addLayout(header)
        column.addWidget(label("支持图片、扫描 PDF、DOCX、PPTX、XLSX、CSV、HTML、Markdown、文本和代码。图片默认使用本地 OCR。", "muted", wrap=True))
        column.addSpacing(7)
        column.addWidget(page, 1)
        wrapper = QWidget()
        layout = QVBoxLayout(wrapper)
        layout.setContentsMargins(30, 26, 30, 25)
        layout.addWidget(content, 1)
        return wrapper

    def open_chat(self):
        self.eval_nav.setChecked(False)
        self.pages.setCurrentIndex(0)
        self.chat_nav.setChecked(True)
        self.library_nav.setChecked(False)
        self.breadcrumb.setText("知识问答")
        self.manage.setVisible(self.chat_id is not None)

    def open_library(self):
        self.eval_nav.setChecked(False)
        self.pages.setCurrentIndex(1)
        self.chat_nav.setChecked(False)
        self.library_nav.setChecked(True)
        self.breadcrumb.setText("资料库")
        self.manage.hide()

    def open_evaluation(self):
        self.pages.setCurrentWidget(self.evaluation)
        self.eval_nav.setChecked(True)
        self.chat_nav.setChecked(False)
        self.library_nav.setChecked(False)
        self.breadcrumb.setText("测试中心")
        self.manage.hide()

    def new_chat(self):
        if self.worker:
            return
        self.chat_id = None
        self.search.clear()
        self.refresh_history()
        self.scope.setCurrentIndex(0)
        self.open_chat()
        if self.welcome is None:
            clear_widgets(self.messages)
            self.show_welcome()
        self.show_sources([])
        self.question.clear()
        self.question.setFocus()
        self.status.clear()

    def update_controls(self):
        idle = self.worker is None
        self.mcp_button.setEnabled(idle or self.mcp.active)
        self.rest_button.setEnabled(idle or self.mcp.active)
        for widget in self.controls + self.library_controls + self.knowledge.controls:
            widget.setEnabled(idle)
        if self.welcome is not None:
            for widget in [self.hero_sample, *self.prompt_buttons]:
                widget.setEnabled(idle)
        self.send_button.setEnabled(idle and bool(self.question.toPlainText().strip()))

    def start_task(self, status: str, operation: Callable, success: Callable, failure: Callable | None = None):
        if self.worker:
            return
        self.status.setText(status)
        self.worker = Worker(operation)
        self.on_success = success
        self.on_failure = failure
        self.worker.signals.success.connect(self.task_succeeded)
        self.worker.signals.failure.connect(self.task_failed)
        self.update_controls()
        self.pool.start(self.worker)

    def release_task(self):
        self.worker = None
        self.on_success = None
        self.on_failure = None
        self.update_controls()
        self.status.clear()

    def task_succeeded(self, result):
        callback = self.on_success
        self.release_task()
        callback(result)

    def task_failed(self, message: str):
        callback = self.on_failure or (lambda text: self.show_notice("操作未完成", text))
        self.release_task()
        callback(message)

    def closeEvent(self, event):
        if self.worker:
            self.status.setText("正在处理，请完成后关闭")
            event.ignore()
            return
        self.mcp.stop()
        super().closeEvent(event)

    def choose_files(self):
        if self.worker:
            return
        paths, _ = QFileDialog.getOpenFileNames(self, "导入资料", "", "支持的资料 (" + " ".join("*" + ext for ext in sorted(SUPPORTED_TYPES)) + ")")
        if paths:
            self.import_files([Path(path) for path in paths])

    def choose_folder(self):
        if self.worker:
            return
        folder = QFileDialog.getExistingDirectory(self, "导入文件夹（包含子文件夹）")
        if folder:
            self.import_files([Path(folder)])

    def dragEnterEvent(self, event):
        if not self.worker and any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        if paths and not self.worker:
            event.acceptProposedAction()
            self.import_files(paths)

    def load_sample(self, question: str = ""):
        try:
            sample_id = sha256(SAMPLE.read_bytes()).hexdigest()
        except OSError:
            self.show_notice("无法载入示例", "请检查项目根目录中的 README.md。")
            return
        self.import_files([SAMPLE], question, sample_id)

    def configure_vision(self):
        profiles = dict(self.profiles)
        active = self.vision or self.workspace.config
        if not self.vision and active.provider == "dashscope":
            active = replace(active, model="qwen-vl-plus")
        profiles[active.provider] = active
        dialog = ProviderDialog(self, profiles, active.provider, Worker, vision=True)
        choice = dialog.exec()
        if choice in (1, 2):
            self.vision = dialog.config() if choice == 2 else None
            self.vision_button.setText("视觉分析 · " + (self.vision.name if self.vision else "关闭"))
        dialog.deleteLater()

    def confirm_vision(self, paths):
        if not self.vision or not any(p.suffix.lower() in IMAGES | {".pdf", ".pptx", ".docx"} for p in paths):
            return True
        msg = (f"本批 {len(paths)} 份资料中的图片、扫描页及支持的嵌入图片将逐张发送至"
               f" {self.vision.label}，可能产生费用。\n\n{self.vision.url}\n\n继续导入？")
        return QMessageBox.question(self, "确认视觉分析", msg, QMessageBox.Yes | QMessageBox.No,
                                    QMessageBox.No) == QMessageBox.Yes

    def open_report(self, entry):
        def display(result):
            info, chunks = result
            dialog = ParseReport(self, entry, info, chunks)
            choice = dialog.exec()
            dialog.deleteLater()
            if choice != 2:
                return
            try:
                path = self.workspace.archive.original(entry.document_id)
            except (WorkspaceError, OSError):
                selected, _ = QFileDialog.getOpenFileName(self, "选择内容相同的原文件")
                if not selected:
                    return
                path = Path(selected)
            if not self.confirm_vision([path]):
                return

            def refreshed(entries):
                self.refresh_library(entries)
                self.open_report(next(e for e in entries if e.document_id == entry.document_id))

            self.start_task("正在重新解析…", lambda: self.workspace.reparse(entry.document_id, self.vision, path), refreshed)

        self.start_task("正在加载解析报告…", lambda: self.workspace.report(entry.document_id), display)

    def import_files(self, paths: list[Path], question: str = "", sample_id=None):
        key = self.knowledge.key if self.pages.currentWidget() is self.knowledge and not sample_id else None

        def scan_complete(result):
            files, errors = result
            if not files:
                self.show_notice("未找到可导入的资料", "\n".join(errors[:5]) or "文件夹及子文件夹中没有支持的文件。")
                return
            if not self.confirm_vision(files):
                return
            self.start_task("正在读取和索引资料…",
                            lambda: self.workspace.import_files(files, self.vision, base_id=key),
                            lambda report: complete(report, errors))

        def complete(report: ImportReport, scan_errors):
            self.refresh_library(report.entries)
            summary = f"加入知识库 {report.joined} 份 · 新建索引 {report.added} 份" if key else f"已导入 {report.added} 份"
            if report.duplicates and not key:
                summary += f" · 已跳过 {report.duplicates} 份重复资料"
            self.status.setText(summary)
            errors = scan_errors + report.errors
            if errors:
                self.show_notice("导入结果", f"{summary}，{len(errors)} 项失败\n" + "\n".join(errors[:8])
                                 + ("\n仅显示前 8 项错误。" if len(errors) > 8 else ""))
            elif sample_id:
                index = self.scope.findData(sample_id)
                if index < 0:
                    self.status.setText("README.md 已变化，请重新载入")
                    return
                self.scope.setCurrentIndex(index)
                self.open_chat()
                self.question.setFocus()
                if question:
                    self.question.setPlainText(question)
                    self.send()
            elif self.pages.currentIndex() == 0:
                self.question.setFocus()

        self.start_task("正在扫描文件…", lambda: collect_files(paths), scan_complete)

    def open_base(self, key):
        self.knowledge.refresh(key)
        self.pages.setCurrentWidget(self.knowledge)
        self.breadcrumb.setText("资料库 / 知识库详情")
        self.status.clear()

    def edit_base(self, base=None):
        dialog = KnowledgeDialog(self, base)
        if dialog.exec():
            self.refresh_library(self.entries)
            if base is None:
                self.open_base(dialog.key)
        dialog.deleteLater()

    def use_base(self, key):
        self.scope.setCurrentIndex(self.scope.findData(key))
        self.open_chat()
        self.question.setFocus()

    def refresh_library(self, entries: list[LibraryEntry]):
        selected = self.scope.currentData()
        missing_scope = self.scope.count() > 0 and self.scope.currentIndex() < 0
        self.bases = self.workspace.archive.bases()
        self.scope.clear()
        self.scope.addItem("全部资料", None)
        for base in self.bases.values():
            self.scope.addItem(base.title, base.id)
        for entry in entries:
            self.scope.addItem(entry.name, entry.document_id)
        self.scope.setCurrentIndex(-1 if missing_scope else self.scope.findData(selected))
        self.entries = entries
        self.doc_count.setText(f"{len(entries)} 份文档")
        self.chunk_count.setText(f"{sum(item.chunks for item in entries)} 个片段 · ChromaDB")
        self.library_controls.clear()
        clear_widgets(self.file_list)
        if self.bases:
            self.file_list.addWidget(label("知识库", "subhead"))
            for base in self.bases.values():
                frame = panel("fileRow")
                row = QHBoxLayout(frame)
                row.setContentsMargins(13, 10, 12, 10)
                row.addWidget(symbol("library", 20, 40))
                info = QVBoxLayout()
                info.addWidget(label(base.name, wrap=True))
                info.addWidget(label(f"{len(base.documents)} 份文档" if base.documents else "编辑知识库以添加文档", "fine"))
                row.addLayout(info, 1)
                details = button("查看详情", "library", "tag")
                details.clicked.connect(lambda _, key=base.id: self.open_base(key))
                row.addWidget(details)
                self.library_controls.append(details)
                edit = button("编辑", role="quiet")
                edit.clicked.connect(lambda _, b=base: self.edit_base(b))
                row.addWidget(edit)
                self.library_controls.append(edit)
                if base.documents:
                    chat = button("在库中提问", role="tag")
                    chat.clicked.connect(lambda _, key=base.id: self.use_base(key))
                    row.addWidget(chat)
                    self.library_controls.append(chat)
                self.file_list.addWidget(frame)
            self.file_list.addWidget(label("全部文档", "subhead"))
        if not entries:
            empty = panel("empty")
            box = QVBoxLayout(empty)
            box.setContentsMargins(20, 30, 20, 30)
            box.setSpacing(10)
            box.setAlignment(Qt.AlignmentFlag.AlignCenter)
            box.addWidget(symbol("library", 23, 50), alignment=Qt.AlignmentFlag.AlignHCenter)
            box.addWidget(label("资料库还没有文档", "subhead"), alignment=Qt.AlignmentFlag.AlignHCenter)
            box.addWidget(label("导入自己的资料，或用 README.md 体验问答。", "muted"))
            sample = button("载入 README.md", "document")
            sample.clicked.connect(lambda: self.load_sample())
            box.addWidget(sample, alignment=Qt.AlignmentFlag.AlignHCenter)
            self.library_controls.append(sample)
            self.file_list.addWidget(empty)
        for entry in entries:
            self.file_list.addWidget(document_row(entry, self.open_report, self.remove_file, self.library_controls))
        if self.pages.currentWidget() is self.knowledge:
            if self.knowledge.key in self.bases:
                self.knowledge.refresh(self.knowledge.key)
            else:
                self.open_library()
        self.update_controls()

    def remove_file(self, entry: LibraryEntry):
        box = QMessageBox(QMessageBox.Icon.Question, "移除资料索引", "", parent=self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(f"从资料库及所有知识库移除「{entry.name}」？解析报告和图片预览也会移除。原始文件及历史会话中的文字快照会保留。")
        remove = box.addButton("移除索引", QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        if box.clickedButton() is remove:
            self.start_task("正在移除索引…", lambda: self.workspace.remove(entry.document_id), self.refresh_library)

    def send(self):
        question = self.question.toPlainText().strip()
        if not question or self.worker:
            return
        template = self.prompts.current
        free = self.use_llm and template is not None and template.mode == "free"
        scope = self.scope.currentData()
        base = self.bases.get(scope)
        if not free and self.scope.currentIndex() < 0:
            self.status.setText("请先选择资料范围")
            return
        if not free and base and not base.documents:
            self.status.setText("知识库为空，请先在资料库中编辑知识库并添加文档")
            return
        if len(question) > 1500:
            self.status.setText("请将问题缩短到 1500 字以内")
            return
        if not self.entries and not self.use_llm:
            self.status.setText("请先导入资料或载入示例")
            return
        self.open_chat()
        if self.welcome is not None:
            self.welcome.hide()
            self.welcome.deleteLater()
            self.welcome = None
        self.question.clear()
        self.question.setFocus()
        self.add_message(question, is_user=True)
        self.show_sources([])
        pending = label("正在生成回答…" if free else "正在查阅资料并生成回答…" if self.use_llm else "正在检索资料…", "muted")
        self.messages.addWidget(pending)
        self.scroll_to_latest()

        use_llm = self.use_llm
        streaming = use_llm and self.workspace.config.streaming
        if streaming:
            cancel = Event()
            pieces = SimpleQueue()
            preview = AnswerView("", markdown=True)
            self.messages.addWidget(preview)
            preview.hide()
            timer = QTimer(preview)
            partial = []

            def refresh():
                if pieces.empty() or cancel.is_set():
                    return
                while not pieces.empty():
                    partial.append(pieces.get_nowait())
                pending.hide()
                preview.set_content("".join(partial))
                preview.show()
                self.scroll_to_latest()

            def stop():
                cancel.set()
                self.stop_button.setEnabled(False)
                self.status.setText("正在停止生成…")

            timer.timeout.connect(refresh)
            timer.start(50)
            self.send_button.hide()
            self.stop_button.setEnabled(True)
            self.stop_button.show()
            self.stop_button.clicked.connect(stop)

        def finish(error=""):
            pending.hide()
            pending.deleteLater()
            if streaming:
                timer.stop()
                if error and not cancel.is_set():
                    refresh()
                preview.hide()
                preview.deleteLater()
                self.stop_button.clicked.disconnect(stop)
                self.stop_button.hide()
                self.send_button.show()
                if cancel.is_set():
                    error = "已停止生成"
            if error:
                text = "".join(partial).strip() if streaming else ""
                if text:
                    self.add_message(text, generated=True, title=f"{error} · 未保存")
                else:
                    self.add_message(error, title="已停止" if streaming and cancel.is_set() else "请求失败")
                if not self.question.toPlainText().strip():
                    self.question.setPlainText(question)
                return False
            return True

        def complete(answer: Answer):
            if not finish():
                return
            mode = self.workspace.config.label if answer.generated else "本地检索"
            try:
                self.chat_id = self.history.append(self.chat_id, question, answer, mode, scope)
                self.search.clear()
                self.refresh_history()
            except sqlite3.Error:
                self.show_notice("会话未保存", "请复制本轮回答并检查磁盘空间或权限。")
            self.add_message(answer.text, generated=answer.generated, sources=answer.sources, title=mode, trace=answer.trace)
            self.show_sources(answer.sources)

        recent = self.history.turns(self.chat_id)[-3:]
        history = tuple((t.question, t.answer.text) for t in recent if t.scope == scope
                        and (not base or free or (t.answer.trace or {}).get("base_documents") == list(base.documents))
                        and (not free or (t.answer.trace or {}).get("prompt", {}).get("mode") == "free"))

        def ask():
            return self.workspace.ask(question, use_llm, scope=scope, history=history,
                                      options=self.options, template=template,
                                      on_chunk=pieces.put if streaming else None,
                                      cancel=cancel if streaming else None)

        self.start_task("模型正在回答…" if use_llm else "正在检索…", ask, complete, finish)

    def add_message(self, text: str, *, is_user: bool = False, generated: bool = False,
                    sources: list[Source] | None = None, title: str = "", trace=None):
        wrapper = QWidget()
        wrapper.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        row = QHBoxLayout(wrapper)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        bubble = panel("userMessage" if is_user else "assistantMessage")
        box = QVBoxLayout(bubble)
        box.setContentsMargins(14, 10, 14, 10)
        box.setSpacing(6)
        if is_user:
            row.addStretch(1)
            bubble.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
            bubble.setMaximumWidth(570)
            question = label(text, wrap=True)
            question.ensurePolished()
            line_width = max(question.fontMetrics().horizontalAdvance(line) for line in text.splitlines())
            question.setMinimumWidth(min(370, line_width + 3))
            question.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            box.addWidget(question)
        else:
            row.addWidget(symbol("spark", 18, 34), alignment=Qt.AlignmentFlag.AlignTop)
            heading = QHBoxLayout()
            heading.addWidget(label(title or ("模型回答" if generated else "本地检索"), "subhead", wrap=True), 1)
            if trace and trace.get("prompt"):
                snapshot = trace["prompt"]
                badge = label(MODES[snapshot["mode"]][0] + "模式", "notice")
                badge.setToolTip(snapshot["name"])
                heading.addWidget(badge)
            copy = button("复制", role="quiet")
            copy.clicked.connect(lambda: QApplication.clipboard().setText(text))
            heading.addWidget(copy)
            box.addLayout(heading)
            box.addWidget(AnswerView(text, markdown=generated))
        if sources or trace:
            links = QHBoxLayout()
            if sources:
                refs = button(f"{len(sources)} 条参考资料", "document", "quiet")
                refs.clicked.connect(lambda: self.show_sources(sources))
                links.addWidget(refs)
            if trace:
                inspect = button(f"检索过程 · {trace['ms']/1000:.2f} s", "sliders", "quiet")
                inspect.clicked.connect(lambda: TraceDialog(self, trace).exec())
                links.addWidget(inspect)
            links.addStretch()
            box.addLayout(links)
        row.addWidget(bubble, 0 if is_user else 1)
        if is_user:
            avatar = label("你", "initial")
            avatar.setFixedSize(34, 34)
            avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
            row.addWidget(avatar, alignment=Qt.AlignmentFlag.AlignTop)
        self.messages.addWidget(wrapper)
        self.scroll_to_latest()

    def show_sources(self, sources: list[Source]):
        self.source_rail.setVisible(self.welcome is None)
        clear_widgets(self.source_list)
        self.source_count.setText(str(len(sources)))
        if not sources:
            empty = panel("empty")
            box = QVBoxLayout(empty)
            box.setContentsMargins(11, 21, 11, 21)
            box.setSpacing(9)
            box.addWidget(symbol("search", 20, 42), alignment=Qt.AlignmentFlag.AlignHCenter)
            heading = label("等待一次检索", "subhead")
            heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
            box.addWidget(heading)
            hint = label("命中的资料片段会出现在这里。", "fine", wrap=True)
            hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
            box.addWidget(hint)
            self.source_list.addWidget(empty)
            return

        self.source_list.addWidget(label("点击片段查看原文与出处。", "fine"))
        for index, source in enumerate(sources, 1):
            card = panel("sourceCard")
            box = QVBoxLayout(card)
            box.setContentsMargins(10, 10, 10, 8)
            box.setSpacing(6)
            heading = QHBoxLayout()
            number = label(str(index), "sourceNumber")
            number.setFixedSize(26, 22)
            number.setAlignment(Qt.AlignmentFlag.AlignCenter)
            heading.addWidget(number, alignment=Qt.AlignmentFlag.AlignTop)
            heading.addWidget(label(source.name, wrap=True), 1)
            box.addLayout(heading)
            box.addWidget(label(source.location, "fine"))
            excerpt = re.sub(r"(?m)^#{1,6}[ \t]+", "", source.text)
            excerpt = re.sub(r"\s+", " ", excerpt).strip()
            box.addWidget(label(excerpt[:86] + ("…" if len(excerpt) > 86 else ""), "fine", wrap=True))
            inspect = button("查看原文", "arrow", "quiet")
            inspect.clicked.connect(lambda _checked=False, item=source, rank=index: self.source_dialog(item, rank))
            box.addWidget(inspect, alignment=Qt.AlignmentFlag.AlignRight)
            self.source_list.addWidget(card)
        self.source_scroll.verticalScrollBar().setValue(0)

    def scroll_to_latest(self):
        bar = self.chat_scroll.verticalScrollBar()
        QTimer.singleShot(35, lambda: bar.setValue(bar.maximum()))

    def source_dialog(self, source: Source, rank: int):
        dialog = QDialog(self)
        dialog.setWindowTitle("参考资料")
        dialog.resize(580, 320)
        box = QVBoxLayout(dialog)
        box.setContentsMargins(20, 18, 20, 17)
        box.addWidget(label(f"[{rank}] {source.name}", "subhead", wrap=True))
        box.addWidget(label(source.location, "muted"))
        if source.asset and source.document_id:
            preview = button("查看图片", "document", "tag")
            preview.clicked.connect(lambda: show_image(dialog, self.workspace.archive.asset(
                source.document_id, source.asset), source.location))
            box.addWidget(preview)
        text = QPlainTextEdit(source.text)
        text.setObjectName("excerpt")
        text.setReadOnly(True)
        box.addWidget(text, 1)
        close = button("关闭")
        close.clicked.connect(dialog.accept)
        box.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)
        dialog.exec()

    def retrieval_settings(self):
        dialog = SettingsDialog(self, self.options)
        if dialog.exec():
            self.apply_options(dialog.options())

    def apply_options(self, options):
        try:
            self.history.save_options(options)
        except sqlite3.Error:
            self.show_notice("保存失败", "请检查磁盘空间和访问权限。")
            return False
        self.options = options
        self.strategy.setText(self.options.title)
        self.update_mode()
        return True

    def prompt_settings(self):
        dialog = PromptDialog(self, self.prompts)
        if dialog.exec():
            self.update_mode()
            if not self.use_llm:
                self.status.setText("模板设置已保存")
        dialog.deleteLater()

    def model_settings(self):
        dialog = ProviderDialog(self, self.profiles, self.workspace.config.provider, Worker)
        choice = dialog.exec()
        if choice == 2:
            self.workspace.config = dialog.config()
            self.profiles[self.workspace.config.provider] = self.workspace.config
        if choice in (1, 2):
            self.use_llm = choice == 2
            self.mode_warning = ""
            try:
                self.history.save_mode(self.workspace.config, self.use_llm)
            except sqlite3.Error:
                self.mode_warning = "本次切换生效，但未能保存问答模式"
            self.update_mode()
        dialog.deleteLater()

    def update_mode(self):
        current = self.prompts.current
        self.template_button.setVisible(self.use_llm)
        name = current.name if current else "Prompt 模板"
        short = name if len(name) <= 7 else name[:6] + "…"
        self.template_button.setText(short)
        self.template_button.setToolTip(f"Prompt 模板 · {current.name} · {MODES[current.mode][0]}模式" if current else "未使用模板，点击管理自定义模板")
        self.strategy.setVisible(not self.use_llm or current is None or current.mode != "free")
        cfg = self.workspace.config
        self.mode_badge.setText(cfg.name if self.use_llm else "本地检索")
        self.mode_badge.setIcon(icon("spark" if self.use_llm else "search"))
        self.mode_badge.setToolTip(self.mode_warning or (cfg.label if self.use_llm else "切换问答模式"))
        self.mode_badge.setText("检查模型设置" if self.mode_warning else self.mode_badge.text())

    def show_notice(self, title: str, text: str):
        dialog = QMessageBox(QMessageBox.Icon.Information, title, "", parent=self)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(text)
        dialog.addButton("关闭", QMessageBox.ButtonRole.AcceptRole)
        dialog.exec()
