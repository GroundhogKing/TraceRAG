import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock, patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtCore import QTimer
from PySide6.QtGui import QFontDatabase
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from rag_studio.engine import AppConfig, LibraryEntry, Source, Workspace
from rag_studio.evaluation.assistant import run
from rag_studio.evaluation.storage import DatasetStore
from rag_studio.style import STYLESHEET
from rag_studio.window import StudioWindow


def model_reply(items):
    return json.dumps(dict(items=items), ensure_ascii=False)


class AutomationTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = DatasetStore(self.root / "evaluation.sqlite3")
        self.entry = LibraryEntry("a"*64, "README.md", 9)
        self.sources = [Source(self.entry.name, 0, i, f"段落 {i} · BM25 关键词检索", self.entry.document_id)
                        for i in range(1, 10)]
        self.w = Mock()
        self.w.chunks.return_value = self.sources
        self.model = Mock(label="测试模型")
        self.stop = Event()
        self.progress = Mock()

    def execute(self, key=None, rows=None, n=2):
        return run(self.w, self.store, self.model, [self.entry], key, rows or [], "自动出题",
                   n, "", self.stop, self.progress)

    def test_annotation_all_chunks_and_approval(self):
        key = self.store.create("问题", [dict(id="a", question="算法？"), dict(id="b", question="费用？")])
        rows = self.store.snapshot(key)["questions"]
        self.model.invoke.return_value = model_reply([
            dict(id=1, evidence=[dict(source=1, relevance=2)]), dict(id=2, evidence=[])])
        result = self.execute(key, rows)
        self.assertEqual((result.processed, result.proposed), (2, 1))
        self.assertEqual(self.model.invoke.call_count, 2)
        self.assertEqual(self.store.snapshot(key)["questions"], rows)
        reopened = DatasetStore(self.store.path)
        draft = reopened.pending(key)[0]["record"]
        self.assertEqual([e["chunk"] for e in draft["evidence"]], [1, 9])
        self.assertEqual(draft["evidence"][1]["text"], self.sources[-1].text)
        draft["evidence"].pop()
        reopened.save(key, draft, review=True)
        self.assertFalse(reopened.pending(key))
        self.assertIn(draft, reopened.snapshot(key)["questions"])
        with self.assertRaises(ValueError):
            reopened.save(key, draft, review=True)

    def test_invalid_reference_and_partial_failure(self):
        self.model.invoke.side_effect = [model_reply([dict(id=1, question="问题？", source=1)]),
                                         model_reply([dict(id=1, question="无效引用", source=100)])]
        result = self.execute(n=5)
        self.assertTrue(result.error)
        self.assertEqual(len(self.store.pending(result.key)), 1)
        self.assertFalse(self.store.snapshot(result.key)["questions"])
        self.store.delete(result.key)
        self.assertFalse(self.store.pending(result.key))

    def test_cancel_incomplete_annotation(self):
        key = self.store.create("导入", [dict(id="a", question="算法？")])
        self.model.invoke.return_value = model_reply([dict(id=1, evidence=[dict(source=1, relevance=2)])])
        self.progress.side_effect = lambda i, total: self.stop.set()
        result = self.execute(key, self.store.snapshot(key)["questions"])
        self.assertEqual(result.processed, 0)
        self.assertFalse(self.store.pending(key))

    def test_filter_duplicates_and_reject(self):
        self.model.invoke.return_value = model_reply([dict(id=1, question="问题？", source=1),
                                                      dict(id=2, question="问题", source=2)])
        result = self.execute()
        self.assertEqual(result.proposed, 1)
        draft = self.store.pending(result.key)[0]["record"]
        self.store.discard(result.key, draft["id"])
        self.assertFalse(self.store.pending(result.key))
        self.assertFalse(self.store.snapshot(result.key)["questions"])

    def test_ui_generation_and_review(self):
        app = QApplication.instance() or QApplication([])
        for font in ("msyh.ttc", "msyhbd.ttc"):
            QFontDatabase.addApplicationFont("C:/Windows/Fonts/" + font)
        app.setStyle("Fusion")
        app.setStyleSheet(STYLESHEET)
        workspace = Workspace(AppConfig("test"), self.root / "chroma")
        workspace.library = lambda: [self.entry]
        workspace.chunks = self.w.chunks
        win = StudioWindow(workspace)
        self.addCleanup(win.history.db.close)
        self.addCleanup(win.close)

        def preview(widget, name):
            if os.getenv("EVAL_PREVIEW"):
                widget.grab().save(str(Path(os.environ["EVAL_PREVIEW"]) / (name + ".png")))

        def wait_idle():
            for _ in range(200):
                QTest.qWait(20)
                if not win.worker:
                    return
            self.fail("任务未结束")

        win.show()
        wait_idle()
        win.eval_nav.click()
        page = win.evaluation
        win.use_llm = True
        checks = []

        def confirm():
            d = app.activeModalWidget()
            checks.append(not d.start.isEnabled())
            d.name.setText("文档问答")
            d.toggle(True)
            d.count.setValue(2)
            preview(d, "generate" if d.generate else "annotate")
            if d.start.isEnabled():
                d.start.click()
            else:
                d.reject()

        generated = model_reply([dict(id=1, question="如何检索？", source=1),
                                 dict(id=2, question="有哪些算法？", source=2)])
        with patch.object(AppConfig, "invoke", return_value=generated), patch.object(win, "show_notice") as notice:
            QTimer.singleShot(80, confirm)
            page.generate.click()
            wait_idle()
            notice.assert_not_called()
        self.assertTrue(page.reviewing)
        self.assertEqual(len(page.matches), 2)
        self.assertFalse(page.export.isEnabled())
        preview(win, "review")

        def approve():
            d = app.activeModalWidget()
            checks.append("BM25" in d.body.toPlainText())
            d.question.setPlainText("混合检索如何工作？")
            d.grade.setCurrentIndex(1)
            d.attach()
            d.commit()

        QTimer.singleShot(80, approve)
        page.modify.click()
        self.assertEqual(len(page.questions), 1)
        self.assertEqual(page.questions[0]["evidence"][0]["relevance"], 2)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            page.remove.click()
        self.assertFalse(page.suggestions)
        page.store.save(page.key, dict(question="BM25 是什么？"))
        page.reload(page.key)
        with patch.object(AppConfig, "invoke", return_value=model_reply([
                dict(id=1, evidence=[dict(source=1, relevance=3)])])) as call, patch.object(win, "show_notice") as notice:
            QTimer.singleShot(80, confirm)
            page.annotate.click()
            wait_idle()
            notice.assert_not_called()
            self.assertEqual(call.call_count, 2)
        self.assertTrue(page.reviewing)
        self.assertEqual(len(page.matches), 1)
        self.assertEqual(page.matches[0]["question"], "BM25 是什么？")
        self.assertFalse(page.eligible())
        self.assertEqual(checks, [True, True, True])
        self.assertFalse(win.history.search(""))
