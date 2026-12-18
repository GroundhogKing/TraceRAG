from pathlib import Path
from threading import Event

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QDialog, QFileDialog, QHBoxLayout, QProgressDialog, QVBoxLayout

from ..widgets import label
from .benchmark import BUNDLED, LEGACY, cache, install, read_package
from .editor import card, command, editor, selector
from .storage import CATEGORIES


def details(parent, title, text):
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    dialog.resize(670, 480)
    box = QVBoxLayout(dialog)
    box.setContentsMargins(20, 20, 20, 20)
    box.addWidget(label(title, "title"))
    content = editor(title, text)
    content.setReadOnly(True)
    box.addWidget(content)
    box.addWidget(command("关闭", dialog.accept, "primary"), alignment=Qt.AlignmentFlag.AlignRight)
    dialog.exec()
    dialog.deleteLater()


def evidence(page, q):
    lines = [f"{q['id']}   ·   {q['category']}", q["question"]]
    for e in q["evidence"]:
        d = next(d for d in page.meta["sources"].values() if d["sha256"] == e["document_id"])
        lines.extend(["", f"{d['title']}   ·   片段 {e['chunk']}   ·   相关度 {e['relevance']}",
                      e["text"], f"{d['author']}   ·   {d['license']}", d["source_url"]])
    details(page, "查看证据", "\n".join(lines))


class Picker(QDialog):
    def __init__(self, page):
        super().__init__(page)
        self.setWindowTitle("内置数据集")
        self.resize(720, 436)
        self.pkg = None
        self.size = None
        box = QVBoxLayout(self)
        box.setContentsMargins(22, 20, 22, 20)
        box.setSpacing(14)
        top = QHBoxLayout()
        top.addWidget(label("TraceRAG-Bench Lite", "title"), 1)
        self.sources = command("来源与许可", self.show_sources, "tag", "document")
        top.addWidget(self.sources)
        box.addLayout(top)
        self.info = label("", "muted", True)
        box.addWidget(self.info)
        area = QHBoxLayout()
        box.addLayout(area, 1)
        col = card(area)
        col.addWidget(label("选择题量", "subhead"))
        self.presets = QHBoxLayout()
        self.buttons = {}
        col.addLayout(self.presets)
        filters = QHBoxLayout()
        self.domain = selector("主文档领域", "library")
        self.category = selector("题目类型", "sliders")
        self.category.addItem("全部类型", "")
        for c in CATEGORIES:
            self.category.addItem(c, c)
        for field in (self.domain, self.category):
            field.currentIndexChanged.connect(self.refresh)
            filters.addWidget(field, 1)
        col.addLayout(filters)
        self.count = label("", "notice", True)
        col.addWidget(self.count)
        self.scope = label("", "fine", True)
        box.addWidget(self.scope)
        actions = QHBoxLayout()
        actions.addWidget(command("选择 ZIP 数据包", self.browse, "", "upload"))
        if LEGACY.is_file() and BUNDLED.is_file():
            self.switch = command("切换版本", self.switch_package, "quiet")
            actions.addWidget(self.switch)
        actions.addStretch()
        actions.addWidget(command("取消", self.reject))
        self.start = command("加载数据集", self.accept, "primary")
        actions.addWidget(self.start)
        box.addLayout(actions)
        last = cache(page.store) / "latest.zip"
        self.open_package(next((p for p in (BUNDLED, last, LEGACY) if p.is_file()), None))

    def switch_package(self):
        self.open_package(LEGACY if self.path == BUNDLED else BUNDLED)

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择 Bench Lite 数据包", "", "Bench Lite (*.zip)")
        if path:
            self.open_package(Path(path))

    def open_package(self, path):
        self.path = path
        if hasattr(self, "switch"):
            self.switch.setText("切换至旧版 v1.0" if path == BUNDLED else "切换至合并版 v2.0")
        self.pkg = None
        self.scope.clear()
        for btn in self.buttons.values():
            self.presets.removeWidget(btn)
            btn.hide()
            btn.deleteLater()
        self.buttons.clear()
        self.domain.clear()
        self.domain.addItem("全部领域", "")
        self.info.setText(f"尚未找到数据包。请选择 {BUNDLED.name}，无需解压。")
        if path:
            try:
                pkg = read_package(path)
            except (ValueError, OSError) as exc:
                self.info.setText(f"无法加载数据包 · {str(exc)[:150]}")
            else:
                for key, title in pkg.sizes.items():
                    btn = command(title, lambda k=key: self.choose(k), "choice")
                    btn.setCheckable(True)
                    self.buttons[key] = btn
                    self.presets.addWidget(btn)
                domains = sorted({d["domain"] for d in pkg.docs.values()})
                prefix = domains[0].partition(" / ")[0] + " / "
                if not all(domain.startswith(prefix) for domain in domains):
                    prefix = ""
                    for group in sorted({d.split(" / ")[0] for d in domains if " / " in d}):
                        self.domain.addItem(group + "（全部子领域）", group)
                for domain in domains:
                    self.domain.addItem(domain.removeprefix(prefix), domain)
                self.category.setCurrentIndex(0)
                self.pkg = pkg
                self.info.setText(f"{prefix}v{pkg.version}   ·   {len(pkg.docs)} 篇文档   ·   {len(domains)} 个领域"
                                  f"   ·   {len(pkg.questions)} 题   ·   {sum(len(q['evidence']) for q in pkg.questions.values())} 条证据")
                self.scope.setText(f"筛选只改变题目。检索始终覆盖本包全部 {len(pkg.docs)} 篇文档，不读取个人资料库。"
                                   "首次加载需建立索引，取消后可复用已完成的文档。")
                self.choose(next(iter(self.buttons)))
        for widget in (*self.buttons.values(), self.domain, self.category, self.sources):
            widget.setEnabled(bool(self.pkg))
        self.refresh()

    def choose(self, key):
        self.size = key
        for name, btn in self.buttons.items():
            btn.setChecked(name == key)
        self.refresh()

    def refresh(self):
        self.selection = (self.size, self.domain.currentData(), self.category.currentData())
        ids = self.pkg.select(*self.selection) if self.pkg else []
        self.start.setEnabled(bool(ids))
        semantic = sum(uid[4] == "S" for uid in ids)
        self.count.setText(f"已选 {len(ids)} 题   ·   语义理解 {semantic}   ·   关键词匹配 {len(ids)-semantic}"
                           f"   ·   覆盖 {len({q[:3] for q in ids})} 篇主文档"
                           if self.pkg else "加载数据包后可按领域和题目类型筛选。")

    def show_sources(self):
        details(self, "来源与许可", "\n\n".join(
            f"{d['id']}   ·   {d['domain']}   ·   {d['title']}\n{d['author']}   ·   {d['license']}\n"
            f"{d['source_url']}\n{d['license_url']}\n"
            f"{d.get('source_snapshot_url', '')}\n{d.get('changes', '')}".rstrip()
            for d in self.pkg.docs.values()))


class IndexProgress(QProgressDialog):
    advanced = Signal(int, int, str)

    def update_step(self, done, total, text):
        if not self.stop.is_set():
            self.setLabelText(f"{text}    ·    文档 {done} / {total}")
            self.setValue(done)


def launch_benchmark(page, transfer):
    dialog = Picker(page)
    accepted = dialog.exec()
    pkg, selection = dialog.pkg, dialog.selection
    dialog.deleteLater()
    if not accepted:
        return
    host = page.host
    progress = IndexProgress("正在准备独立索引…", "取消加载", 0, len(pkg.docs), host)
    progress.setWindowTitle("加载内置数据集")
    progress.setWindowModality(Qt.WindowModality.WindowModal)
    progress.setMinimumWidth(400)
    progress.setAutoClose(False)
    progress.setAutoReset(False)
    progress.stop = Event()
    progress.canceled.connect(progress.stop.set)
    progress.advanced.connect(progress.update_step)
    progress.show()

    def finish(key=None, error=None):
        progress.reset()
        progress.deleteLater()
        if error:
            host.show_notice("数据集加载失败", error)
        elif key is None:
            host.status.setText("已取消加载")
        else:
            page.reload(key)
            host.status.setText("内置数据集已就绪，可新建检索测试")

    args = (page.store, host.workspace.config, pkg, *selection, progress.stop, progress.advanced.emit)
    host.start_task("正在加载内置数据集…", lambda: transfer(lambda: install(*args)),
                    finish, lambda msg: finish(error=msg))
