import json
import os
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtGui import QFontDatabase
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from rag_studio.engine import Workspace, AppConfig, SAMPLE
from rag_studio.evaluation.storage import DatasetStore
from rag_studio.evaluation.exchange import export_dataset, import_dataset
from rag_studio.evaluation.editor import QuestionDialog
from rag_studio.inspector import SettingsDialog, TraceDialog
from rag_studio.retrieval import Options
from rag_studio.style import STYLESHEET
from rag_studio.window import StudioWindow


class DatasetTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = DatasetStore(self.root / "evaluation.sqlite3")
        self.key = self.db.create("中文测试")
        self.q = dict(question="=1+2", category="关键词匹配",
                      evidence=[dict(document_id="a"*64, document="文件.md", text="=原文\n保留", chunk=1),
                                dict(document_id="b"*64, document="资料.pdf", page=2, text="第2页", chunk=4,
                                     relevance=2, position="第 2 页")])

    def test_roundtrip(self):
        self.db.save(self.key, self.q)
        self.db.save(self.key, dict(question="未标注"))
        original = self.db.snapshot(self.key)
        for ext in ("json", "xlsx"):
            path = self.root / ("测试." + ext)
            export_dataset(self.db, self.key, path)
            copy = self.db.snapshot(import_dataset(self.db, path))
            self.assertNotEqual(original["name"], copy["name"])
            self.assertEqual(original["questions"], copy["questions"])
            if ext == "xlsx":
                from openpyxl import load_workbook
                book = load_workbook(path)
                self.assertEqual(book["问题"]["B2"].data_type, "s")
                book["证据"]["A2"] = "missing"
                book.save(path)
                with self.assertRaises(ValueError):
                    import_dataset(self.db, path)

    def test_legacy_migration(self):
        self.db.save(self.key, self.q)
        db = self.db.connect()
        with db:
            for column in ("reference_answer", "difficulty", "tags"):
                db.execute(f"ALTER TABLE questions ADD COLUMN {column} TEXT")
            db.execute("UPDATE questions SET category='精确匹配'")
        db.close()
        store = DatasetStore(self.db.path)
        q = store.snapshot(self.key)["questions"][0]
        self.assertEqual(set(q), {"question", "category", "evidence", "id"})
        self.assertEqual(q["category"], "关键词匹配")
        self.assertEqual(len(q["evidence"]), 2)
        self.assertTrue(list(self.root.glob("*.bak")))
        with self.assertRaises(ValueError):
            store.save(self.key, dict(q, category="其他"))

    def test_invalid_import_rolls_back(self):
        q = dict(self.q, id="1")
        for invalid in [q, dict(id="2", question=" "), dict(q, id="3", evidence=[{}])]:
            path = self.root / "bad.json"
            path.write_text(json.dumps(dict(version=1, name="新数据集", questions=[q, invalid])))
            with self.assertRaises(ValueError):
                import_dataset(self.db, path)
            self.assertEqual(len(self.db.datasets()), 1)

    def test_persistence_and_cascade(self):
        self.db.rename(self.key, "入门")
        qid = self.db.save(self.key, self.q)
        reopened = DatasetStore(self.db.path)
        reopened.save(self.key, dict(self.q, id=qid, question="修改", evidence=[]))
        self.assertEqual(reopened.snapshot(self.key)["questions"][0]["question"], "修改")
        self.db.delete(self.key, qid)
        self.assertEqual(reopened.snapshot(self.key)["questions"], [])
        self.db.save(self.key, self.q)
        self.db.delete(self.key)
        db = reopened.connect()
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT count(*) FROM evidence").fetchone()[0], 0)


class EvaluationWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(cls.temp.cleanup)
        cls.app = QApplication.instance() or QApplication([])
        for font in ("msyh.ttc", "msyhbd.ttc"):
            QFontDatabase.addApplicationFont("C:/Windows/Fonts/" + font)
        cls.app.setStyle("Fusion")
        cls.app.setStyleSheet(STYLESHEET)
        cls.w = Workspace(AppConfig(), Path(cls.temp.name) / "chroma")
        cls.entry = cls.w.import_files([SAMPLE]).entries[0]

    def wait(self, win):
        limit = time.monotonic() + 50
        QTest.qWait(60)
        while win.worker and time.monotonic() < limit:
            self.app.processEvents()
            time.sleep(0.02)
        self.assertIsNone(win.worker)

    def test_single_routes(self):
        settings = SettingsDialog(None, Options())
        for method in ("dense", "bm25"):
            settings.methods[method].click()
            opts = settings.options()
            self.assertEqual(opts, Options(False, False, False, 5, method))
            guard = (patch("rag_studio.retrieval.BM25", side_effect=AssertionError) if method == "dense"
                     else patch.object(self.w.store, "similarity_search_with_score", side_effect=AssertionError))
            with guard:
                result = self.w.ask("混合检索是如何工作的？", False,
                                    scope=self.entry.document_id, options=opts)
            self.assertTrue(result.sources)
            self.assertEqual(result.trace["sparse" if method == "dense" else "dense"], 0)
            self.assertIsNone(result.trace["ranks"][0]["rrf"])
            self.assertNotIn("RRF", result.trace["steps"][2]["title"])
            TraceDialog(None, result.trace).close()
            empty = self.w.ask("问题", False, scope="unknown", options=opts)
            self.assertFalse(empty.sources)

    def test_annotation(self):
        win = StudioWindow(self.w)
        self.addCleanup(win.history.db.close)
        self.addCleanup(win.close)
        win.show()
        self.wait(win)
        win.eval_nav.click()
        page = win.evaluation
        self.assertTrue(page.isVisible())
        key = page.store.create("README 问答")
        page.reload(key)
        d = QuestionDialog(page)
        d.show()
        d.question.setPlainText("TraceRAG 使用哪种关键词检索算法？")
        self.assertFalse(d.category.isEditable())
        self.assertEqual([d.category.itemText(i) for i in range(d.category.count())], ["语义理解", "关键词匹配"])
        d.category.setCurrentIndex(1)
        d.documents.setCurrentIndex(1)
        self.wait(win)
        d.search.setText("BM25")
        self.assertTrue(d.matches)
        d.add.click()
        d.grade.setCurrentIndex(1)
        d.add.click()
        self.assertEqual(len(d.evidence), 1)
        self.assertEqual(d.evidence[0]["relevance"], 2)
        QTest.qWait(100)
        if os.getenv("EVAL_PREVIEW"):
            d.grab().save(str(Path(os.environ["EVAL_PREVIEW"]) / "editor.png"))
        d.commit()
        page.reload(key, d.saved_id)
        self.assertEqual(page.rows[0]["evidence"][0]["document_id"], self.entry.document_id)
        self.assertEqual(page.rows[0]["evidence"][0]["text"], d.matches[0].text)
        page.search.setText("无关词")
        self.assertFalse(page.matches)
        page.search.clear()
        QTest.qWait(100)
        if os.getenv("EVAL_PREVIEW"):
            win.grab().save(str(Path(os.environ["EVAL_PREVIEW"]) / "page.png"))
        d = QuestionDialog(page, page.rows[0])
        self.assertEqual(d.category.currentText(), "关键词匹配")
        d.selected.setCurrentRow(0)
        self.assertIn("BM25", d.body.toPlainText())
        d.detach()
        d.reject()
        self.assertEqual(len(page.store.snapshot(key)["questions"][0]["evidence"]), 1)
        win.entries = []
        orphan = QuestionDialog(page, page.rows[0])
        orphan.selected.setCurrentRow(0)
        self.assertIn("未入库", orphan.selected.item(0).text())
        self.assertIn("BM25", orphan.body.toPlainText())
        orphan.reject()
        self.assertEqual(win.history.search(""), [])
        win.chat_nav.click()
        self.assertFalse(win.eval_nav.isChecked())
