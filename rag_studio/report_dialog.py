from collections import Counter
from dataclasses import asdict
import json
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QVBoxLayout, QTabWidget, QWidget,
                               QPlainTextEdit, QProgressBar, QLineEdit, QListWidget,
                               QFileDialog, QMessageBox, QLabel)
from .widgets import label, panel, button, scroll_column
from .llm import WorkspaceError


def show_image(parent, data, title):
    pixmap = QPixmap()
    if not data or not pixmap.loadFromData(data):
        QMessageBox.information(parent, "预览不可用", "图片预览已移除或无法读取。")
        return
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    dialog.resize(880, 640)
    box = QVBoxLayout(dialog)
    from PySide6.QtWidgets import QScrollArea
    area = QScrollArea()
    area.setAlignment(Qt.AlignmentFlag.AlignCenter)
    view = QLabel()
    area.setWidget(view)
    box.addWidget(area)
    row = QHBoxLayout()
    row.addStretch()
    def size(fit):
        image = pixmap.scaled(800, 525, Qt.AspectRatioMode.KeepAspectRatio,
                              Qt.TransformationMode.SmoothTransformation) if fit else pixmap
        view.setPixmap(image)
        view.resize(image.size())
    for text, fit in [("适应窗口", True), ("实际尺寸", False)]:
        action = button(text)
        action.clicked.connect(lambda _, value=fit: size(value))
        row.addWidget(action)
    box.addLayout(row)
    size(True)
    dialog.exec()
    dialog.deleteLater()


class ParseReport(QDialog):
    def __init__(self, parent, entry, info, chunks):
        super().__init__(parent)
        self.archive = parent.workspace.archive
        self.doc = entry.document_id
        self.entry = entry
        self.info = info
        self.chunks = chunks
        self.setWindowTitle("文档解析报告")
        self.resize(830, 655)
        main = QVBoxLayout(self)
        main.setContentsMargins(22, 18, 22, 18)
        main.setSpacing(12)
        top = QHBoxLayout()
        top.addWidget(label("解析报告", "title"))
        top.addStretch()
        top.addWidget(label(info["created"] if info else "旧版索引", "fine"))
        main.addLayout(top)
        main.addWidget(label(entry.name, "subhead", True))
        tabs = QTabWidget()
        tabs.addTab(self.overview(), "解析总览")
        tabs.addTab(self.browser(), f"内容块与元数据  ·  {len(chunks)}")
        self.full = QPlainTextEdit()
        self.full.setObjectName("excerpt")
        self.full.setReadOnly(True)
        self.full.setPlainText(self.markdown())
        tabs.addTab(self.full, "解析全文")
        main.addWidget(tabs, 1)
        actions = QHBoxLayout()
        for title, callback in [("原文件位置", self.folder), ("导出 Markdown", self.export),
                                ("重新解析", lambda: self.done(2))]:
            btn = button(title)
            btn.clicked.connect(callback)
            btn.setEnabled(info is not None or title != "原文件位置")
            actions.addWidget(btn)
        actions.addStretch()
        done = button("完成", role="primary")
        done.clicked.connect(self.accept)
        actions.addWidget(done)
        main.addLayout(actions)

    def markdown(self):
        if not self.info:
            return "\n\n".join(c.text for c in self.chunks)
        parts = []
        for block in self.info["blocks"]:
            heading = [block["kind"], block["method"]]
            if block["page"]:
                heading.append(f"第 {block['page']} 页")
            if block["position"]:
                heading.append(block["position"])
            parts.append("### " + " · ".join(heading) + "\n\n" + block["text"])
        return "\n\n".join(parts)

    def overview(self):
        area, content = scroll_column()
        content.setContentsMargins(12, 14, 15, 12)
        content.setSpacing(12)
        info = self.info
        if not info:
            content.addWidget(label("此文档在旧版中导入。可以查看已保存的片段，重新解析后可查看完整统计和图片。", "muted", True))
            return area
        timings = info["timings"]
        total = sum(timings.values())
        blocks = info["blocks"]
        counts = Counter(b["method"] for b in blocks)
        units = "工作表" if self.entry.name.lower().endswith(".xlsx") else "页"
        summary = f"{info['size']/1024:,.1f} KB"
        if info["pages"]:
            summary += f"    ·    {info['pages']} {units}"
        summary += f"    ·    {len(blocks)} 个内容块    ·    {counts['OCR']} 个 OCR 结果    ·    {counts['视觉描述']} 个视觉描述"
        content.addWidget(label(summary, "muted", True))
        cards = QWidget()
        row = QHBoxLayout(cards)
        row.setContentsMargins(0, 0, 0, 0)
        for name, value in [("提取字符", info["chars"]), ("识别表格", info["tables"]),
                            ("图片与扫描页", info["images"]), ("已索引片段", len(self.chunks))]:
            card = panel("metric")
            layout = QVBoxLayout(card)
            layout.setContentsMargins(14, 12, 14, 12)
            layout.addWidget(label(name, "section"))
            layout.addWidget(label(f"{value:,}", "docCount"))
            row.addWidget(card, 1)
        content.addWidget(cards)
        title = QHBoxLayout()
        title.addWidget(label("解析与入库耗时", "subhead"), 1)
        title.addWidget(label(f"共 {total/1000:.2f} 秒", "notice"))
        content.addLayout(title)
        for stage, ms in timings.items():
            row = QHBoxLayout()
            name = label(stage)
            name.setFixedWidth(128)
            row.addWidget(name)
            bar = QProgressBar()
            bar.setRange(0, 1000)
            bar.setValue(round(1000 * ms / max(total, 0.001)))
            bar.setFixedHeight(8)
            bar.setTextVisible(False)
            row.addWidget(bar, 1)
            number = label(f"{ms:,.1f} ms" if ms else "未执行", "fine")
            number.setAlignment(Qt.AlignmentFlag.AlignRight)
            number.setFixedWidth(110)
            row.addWidget(number)
            content.addLayout(row)
        content.addWidget(label("视觉模型  " + (info["vision"] or "未启用") + "    ·    BM25 在检索时按需构建", "fine", True))
        if info["warnings"]:
            content.addWidget(label(f"需要留意  ·  {len(info['warnings'])} 条", "subhead"))
            content.addWidget(label("\n".join(info["warnings"]), "muted", True))
        else:
            content.addWidget(label("解析完成，未记录警告。", "notice"))
        return area

    def browser(self):
        body = QWidget()
        row = QHBoxLayout(body)
        left = QVBoxLayout()
        search = QLineEdit()
        search.setPlaceholderText("搜索片段、类型或位置")
        search.setClearButtonEnabled(True)
        self.list = QListWidget()
        self.list.setFixedWidth(220)
        left.addWidget(search)
        left.addWidget(self.list, 1)
        row.addLayout(left)
        right = QVBoxLayout()
        self.metadata = label("", "muted", True)
        self.metadata.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.body = QPlainTextEdit()
        self.body.setReadOnly(True)
        self.body.setObjectName("excerpt")
        self.preview = button("查看图片", "document")
        self.preview.clicked.connect(self.preview_asset)
        right.addWidget(self.metadata)
        right.addWidget(self.body, 1)
        controls = QHBoxLayout()
        self.raw = button("完整元数据", "sliders", "tag")
        self.raw.clicked.connect(self.show_metadata)
        controls.addWidget(self.raw)
        controls.addStretch()
        controls.addWidget(self.preview)
        right.addLayout(controls)
        row.addLayout(right, 1)
        self.list.currentRowChanged.connect(self.select)
        search.textChanged.connect(self.filter)
        self.filter("")
        return body

    def filter(self, text):
        self.list.clear()
        self.matches = [c for c in self.chunks if text.casefold() in
                        f"{c.kind} {c.location} {c.text}".casefold()]
        self.list.addItems([f"#{c.chunk:03d}   {c.kind or '正文'}   {c.method}" for c in self.matches])
        self.list.setCurrentRow(0 if self.matches else -1)
        self.select(self.list.currentRow())

    def select(self, index):
        self.preview.hide()
        self.raw.setEnabled(index >= 0)
        if index < 0:
            self.metadata.setText("未找到匹配片段")
            self.body.clear()
            return
        c = self.matches[index]
        self.metadata.setText(f"{c.location}  ·  {len(c.text)} 字符\n"
                              f"内容块 {c.block or '—'}   /   {c.kind or '旧版'}   /   {c.method or '未知'}\n"
                              f"文档 ID   {self.doc[:16]}…")
        self.body.setPlainText(c.text)
        if c.asset or (c.page and self.entry.name.lower().endswith(".pdf") and self.info):
            self.preview.setText("查看图片" if c.asset else "预览 PDF 原页")
            self.preview.show()

    def show_metadata(self):
        source = self.matches[self.list.currentRow()]
        data = asdict(source)
        data.pop("text")
        if not data["characters"]:
            data["characters"] = len(source.text)
        if self.info:
            data.update(parsed_at=self.info["created"], source_path=self.info["path"])
            if source.method == "视觉描述":
                data["model"] = self.info["vision"]
        dialog = QDialog(self)
        dialog.resize(580, 430)
        dialog.setWindowTitle("片段元数据")
        view = QPlainTextEdit(json.dumps(data, ensure_ascii=False, indent=2))
        view.setObjectName("excerpt")
        view.setReadOnly(True)
        QVBoxLayout(dialog).addWidget(view)
        dialog.exec()
        dialog.deleteLater()

    def preview_asset(self):
        c = self.matches[self.list.currentRow()]
        try:
            if c.asset:
                data = self.archive.asset(self.doc, c.asset)
            else:
                import pymupdf
                from .parsing import pdf_image
                with pymupdf.open(self.archive.original(self.doc)) as doc:
                    data = pdf_image(doc[c.page - 1])
            show_image(self, data, c.location)
        except Exception:
            QMessageBox.information(self, "无法预览", "请检查原文件是否已移动或更改。")

    def folder(self):
        try:
            path = self.archive.original(self.doc)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))
        except (OSError, WorkspaceError):
            QMessageBox.information(self, "文件不可用", "原文件已移动或更改。")

    def export(self):
        path, _ = QFileDialog.getSaveFileName(self, "导出解析全文", Path(self.entry.name).stem + "-解析.md", "Markdown (*.md)")
        if path:
            try:
                if self.info and Path(path).resolve() == Path(self.info["path"]).resolve():
                    raise ValueError
                Path(path).write_text(self.full.toPlainText(), encoding="utf-8")
            except (ValueError, OSError):
                QMessageBox.information(self, "导出失败", "请另选可写位置，避免覆盖原文件。")

