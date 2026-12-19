from pathlib import Path
import sqlite3

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QInputDialog, QLineEdit,
                               QMessageBox, QVBoxLayout, QWidget)

from ..llm import WorkspaceError
from ..widgets import label, symbol
from .automation import launch
from .experiment_ui import launch_experiment, show_results
from .tuning_ui import launch_tuning
from .editor import QuestionDialog, card, command, listing
from .exchange import export_dataset, import_dataset
from .benchmark_ui import evidence, launch_benchmark
from .storage import DatasetStore


def transfer(operation):
    try:
        return operation()
    except (ValueError, OSError, sqlite3.Error) as exc:
        raise WorkspaceError(str(exc)) from exc


class EvaluationPage(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.store = DatasetStore(host.workspace.index_dir.parent / "evaluation.sqlite3")
        self.key = None
        self.rows = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 24)
        layout.setSpacing(16)
        bar = QHBoxLayout()
        bar.addWidget(label("测试数据集", "title"))
        bar.addStretch()
        self.benchmark = command("内置数据集", lambda: launch_benchmark(self, transfer), "tag", "library")
        bar.addWidget(self.benchmark)
        bar.addWidget(command("导入", self.load, "", "upload"))
        self.export = command("导出", self.save, "", "document")
        bar.addWidget(self.export)
        bar.addWidget(command("新建数据集", self.create, "primary", "plus"))
        layout.addLayout(bar)
        ai = QHBoxLayout()
        self.generate = command("从文档生成数据集", lambda: launch(self, True), "tag", "spark")
        self.annotate = command("自动标注证据", lambda: launch(self, False), "tag", "spark")
        ai.addWidget(self.generate)
        ai.addWidget(self.annotate)
        ai.addStretch()
        self.tuning = command("自动调优", lambda: launch_tuning(self, transfer), "tag", "sliders")
        ai.addWidget(self.tuning)
        self.experiments = command("测试记录", lambda: show_results(self), "", "document")
        self.experiment = command("新建检索测试", lambda: launch_experiment(self), "primary", "evaluation")
        ai.addWidget(self.experiments)
        ai.addWidget(self.experiment)
        layout.addLayout(ai)
        main = QHBoxLayout()
        main.setSpacing(14)
        layout.addLayout(main, 1)
        left, right = card(main, 2), card(main, 5)
        self.total = label("", "section")
        left.addWidget(self.total)
        self.sets = listing()
        self.sets.currentRowChanged.connect(self.select)
        left.addWidget(self.sets, 1)
        controls = QHBoxLayout()
        self.rename = command("重命名", lambda: self.create(True))
        self.drop = command("删除数据集", lambda: self.delete(True))
        controls.addWidget(self.rename)
        controls.addWidget(self.drop)
        left.addLayout(controls)

        tabs = QHBoxLayout()
        self.official = command("正式问题", lambda: self.switch(False), "choice")
        self.review = command("待审核", lambda: self.switch(True), "choice")
        for tab in (self.official, self.review):
            tab.setCheckable(True)
            tabs.addWidget(tab)
        tabs.addStretch()
        right.addLayout(tabs)
        head = QHBoxLayout()
        self.stats = label("", "subhead")
        head.addWidget(self.stats, 1)
        self.new = command("新建问题", self.edit, "tag", "plus")
        head.addWidget(self.new)
        right.addLayout(head)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索题号、问题或类型")
        self.search.textChanged.connect(self.filter)
        right.addWidget(self.search)
        self.blank = QWidget()
        empty = QVBoxLayout(self.blank)
        center = Qt.AlignmentFlag.AlignCenter
        empty.setAlignment(center)
        empty.addWidget(symbol("document", 24, 48), alignment=center)
        self.tip = label("", "subhead")
        empty.addWidget(self.tip, alignment=center)
        self.first = command("新建数据集", self.begin, "", "plus")
        empty.addWidget(self.first, alignment=center)
        right.addWidget(self.blank, 1)
        self.list = listing()
        self.list.currentRowChanged.connect(self.highlight)
        self.list.itemDoubleClicked.connect(lambda: self.edit(True))
        right.addWidget(self.list, 1)
        tools = QHBoxLayout()
        self.summary = label("", "fine", True)
        tools.addWidget(self.summary, 1)
        self.remove = command("删除问题", self.delete)
        self.modify = command("编辑与标注", lambda: self.edit(True), "")
        tools.addWidget(self.remove)
        tools.addWidget(self.modify)
        right.addLayout(tools)
        self.reload()

    def begin(self):
        if self.key is None:
            self.create()
        else:
            self.edit()

    def reload(self, key=None, qid=None):
        self.datasets = self.store.datasets()
        self.total.setText(f"我的数据集  ·  {len(self.datasets)}")
        self.sets.blockSignals(True)
        self.sets.clear()
        for d in self.datasets:
            suffix = f"  ·  待审核 {d['pending']}" if d["pending"] else ""
            self.sets.addItem(f"{d['name']}   ·   {d['total']}{suffix}")
            self.sets.item(self.sets.count()-1).setToolTip(d["name"])
        index = next((i for i, d in enumerate(self.datasets) if d["id"] == key), 0 if self.datasets else -1)
        self.sets.setCurrentRow(index)
        self.sets.blockSignals(False)
        self.select(index)
        if qid:
            self.list.setCurrentRow(next(i for i, q in enumerate(self.matches) if q["id"] == qid))

    def select(self, index):
        self.key = self.datasets[index]["id"] if index >= 0 else None
        self.questions = self.store.snapshot(self.key)["questions"] if self.key else []
        self.suggestions = {p["record"]["id"]: p for p in self.store.pending(self.key)} if self.key else {}
        self.review.setText(f"待审核  {len(self.suggestions)}")
        self.meta = self.store.benchmark(self.key) if self.key else None
        for w in (self.rename, self.new, self.annotate):
            w.setEnabled(bool(self.key) and not self.meta)
        self.rename.setVisible(not self.meta)
        self.annotate.setVisible(not self.meta)
        self.review.setVisible(not self.meta)
        self.remove.setVisible(not self.meta)
        self.drop.setText("移除" if self.meta else "删除数据集")
        for w in (self.drop, self.export, self.search):
            w.setEnabled(bool(self.key))
        self.switch(bool(self.suggestions and not self.questions))

    def eligible(self):
        return [q for q in self.questions if not q["evidence"] and q["id"] not in self.suggestions]

    def switch(self, reviewing):
        self.reviewing = reviewing
        self.official.setChecked(not reviewing)
        self.review.setChecked(reviewing)
        self.rows = [p["record"] for p in self.suggestions.values()] if reviewing else self.questions
        self.new.setVisible(not reviewing and not self.meta)
        self.export.setEnabled(bool(self.key) and not reviewing)
        self.modify.setText("查看证据" if self.meta else "审核建议" if reviewing else "编辑与标注")
        self.remove.setText("退回建议" if reviewing else "删除问题")
        self.search.clear()
        self.filter()

    def filter(self):
        term = self.search.text().strip().casefold()
        self.matches = [q for q in self.rows if any(term in q[k].casefold()
                        for k in ("id", "question", "category"))]
        count = sum(bool(q["evidence"]) for q in self.rows)
        self.stats.setText(f"{len(self.rows)} 道问题    ·    {count} 道已标注证据")
        if self.meta:
            self.stats.setText(f"内置只读   ·   {count} 道已标注   ·   {len(self.meta['catalog'])} 篇独立文档")
        if self.reviewing:
            self.stats.setText(f"{len(self.rows)} 条建议待确认")
        self.list.clear()
        for q in self.matches:
            status = f"{len(q['evidence'])} 条证据" if q["evidence"] else "未标注"
            suggestion = self.suggestions.get(q["id"])
            if self.reviewing:
                origin = "文档出题" if suggestion["generated"] else "自动标注"
                status += f"  ·  {origin}  ·  {suggestion['model']}"
            elif suggestion:
                status = "已有待审核建议"
            info = "   ·   ".join([q["category"], status])
            if self.meta:
                info = f"{q['id']}   ·   {self.meta['sources'][q['id'][:3]]['domain']}   ·   {info}"
            self.list.addItem(" ".join(q["question"].split()) + "\n" + info)
        self.list.setVisible(bool(self.matches))
        self.blank.setVisible(not self.matches)
        self.tip.setText("没有匹配的问题" if self.rows else
                         "添加第一道测试问题" if self.key else "创建第一份测试数据集")
        if self.reviewing and not self.rows:
            self.tip.setText("暂无待审核建议")
        self.first.setVisible(not self.rows and not self.reviewing)
        self.first.setText("新建问题" if self.key else "新建数据集")
        self.list.setCurrentRow(0 if self.matches else -1)
        self.highlight(self.list.currentRow())

    def highlight(self, index):
        self.remove.setEnabled(index >= 0)
        self.modify.setEnabled(index >= 0)
        action = "双击核对证据" if self.reviewing or self.meta else "双击问题编辑"
        self.summary.setText(f"共 {len(self.matches)} 道  ·  {action}" if index >= 0 else "")

    def create(self, rename=False):
        old = self.datasets[self.sets.currentRow()]["name"] if rename else ""
        name, ok = QInputDialog.getText(self, "重命名" if rename else "新建数据集", "数据集名称", text=old)
        if not ok:
            return
        try:
            if rename:
                self.store.rename(self.key, name)
                self.reload(self.key)
            else:
                self.reload(self.store.create(name))
        except sqlite3.IntegrityError:
            self.host.show_notice("名称已存在", "请使用其他数据集名称。")
        except (ValueError, sqlite3.Error) as exc:
            self.host.show_notice("无法保存", str(exc))

    def edit(self, existing=False):
        record = self.matches[self.list.currentRow()] if existing else None
        if self.meta:
            return evidence(self, record) if record else None
        reviewing = self.reviewing and existing
        if record and record["id"] in self.suggestions and not reviewing:
            self.switch(True)
            self.list.setCurrentRow(next(i for i, q in enumerate(self.matches) if q["id"] == record["id"]))
            return self.edit(True)
        dialog = QuestionDialog(self, record, review=reviewing)
        if dialog.exec():
            self.reload(self.key)
            self.switch(bool(reviewing and self.suggestions))
            if not self.reviewing:
                self.list.setCurrentRow(next(i for i, q in enumerate(self.matches) if q["id"] == dialog.saved_id))
        dialog.deleteLater()

    def delete(self, dataset=False):
        qid = None if dataset else self.matches[self.list.currentRow()]["id"]
        msg = (f"删除当前数据集及全部 {len(self.rows)} 道问题和证据？" if dataset
               else "删除选中的问题及其证据？")
        reviewing = self.reviewing and not dataset
        if reviewing:
            msg = "退回这条模型建议？已有的正式问题不会改变。"
        elif dataset and self.meta:
            msg = "移除当前内置数据集？独立索引和历史测试将保留，可重新加载。"
        elif dataset:
            msg = "删除当前数据集、全部问题、证据及待审核建议？已保存的测试快照需单独删除。"
        elif qid in self.suggestions:
            msg = "删除选中的问题及其待审核建议？"
        if QMessageBox.question(self, "确认退回" if reviewing else "确认删除", msg, QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No) == QMessageBox.Yes:
            try:
                if reviewing:
                    self.store.discard(self.key, qid)
                else:
                    self.store.delete(self.key, qid)
                self.reload(self.key)
                if reviewing and self.suggestions:
                    self.switch(True)
            except sqlite3.Error as exc:
                self.host.show_notice("无法删除", str(exc))

    def load(self):
        path, _ = QFileDialog.getOpenFileName(self, "导入为新数据集", "", "测试数据集 (*.json *.xlsx)")
        if path:
            self.host.start_task("正在导入数据集…", lambda: transfer(lambda: import_dataset(self.store, path)),
                                 self.reload)

    def save(self):
        path, kind = QFileDialog.getSaveFileName(self, "导出数据集及证据原文", "TraceRAG",
                                                 "JSON (*.json);;Excel (*.xlsx)")
        if not path:
            return
        target = Path(path)
        if not target.suffix:
            target = target.with_suffix(".xlsx" if "xlsx" in kind else ".json")
            if target.exists() and QMessageBox.question(self, "覆盖文件", "目标文件已存在，是否覆盖？",
                                                        QMessageBox.Yes | QMessageBox.No,
                                                        QMessageBox.No) != QMessageBox.Yes:
                return
        key = self.key
        self.host.start_task("正在导出数据集…", lambda: transfer(lambda: export_dataset(self.store, key, target)),
                             lambda _: self.host.status.setText("数据集已导出"))
