import os
import time
import unittest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtGui import QFontDatabase
from PySide6.QtCore import QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from rag_studio.engine import AppConfig, Workspace, SAMPLE
from rag_studio.evaluation.benchmark import read_package, BUNDLED
from rag_studio.evaluation.storage import DatasetStore, annotation
from rag_studio.evaluation.tuning import grid, split, tune, history, read_run, delete_run, SearchControl, neighbors
from rag_studio.evaluation.tuning_ui import TuningSetup, TuningResults, TuningProgress
from rag_studio.retrieval import Options
from rag_studio.style import STYLESHEET
from rag_studio.window import StudioWindow, EXAMPLE_QUESTIONS


class TuningTests(unittest.TestCase):
    def test_grid_and_split(self):
        opts = grid(Options())
        self.assertEqual(len(opts), 1184)
        self.assertTrue(all(o.bm25_weight + o.dense_weight == 1 for o in opts))
        self.assertEqual(len(grid(Options(multi=True))), 1408)
        pkg = read_package(BUNDLED)
        items = [(q, {}) for q in pkg.questions.values()]
        train, held = split(items, True)
        self.assertEqual((len(train), len(held)), (320, 80))
        self.assertFalse({q["id"] for q, _ in train} & {q["id"] for q, _ in held})
        self.assertEqual(len({q["id"][:5] for q, _ in held}), 80)
        self.assertEqual(split(items[::-1], True)[1], held)
        edge = opts.index(Options(bm25_weight=.1, dense_weight=.9, rrf_c=5))
        self.assertTrue(any(opts[i].bm25_weight == 0 for i in neighbors(opts, edge)))

    def test_hill_and_pause(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = DatasetStore(Path(tmp.name) / "evaluation.sqlite3")
        items = [(dict(id=str(i), question=str(i), category="语义理解"), {("doc", 1): 3}) for i in range(4)]
        prepared = Mock(), {"questions": [], "name": "爬山测试"}, None, items, []
        options = grid(Options(), constants=(60,), cutoffs=(5,), reranks=(False,))
        states = []
        calls = []

        def notify(state):
            states.append(state)
            control.pause.clear()

        control = SearchControl(notify)

        def search(w, question, scope, hist, opt, *_args, **kwargs):
            calls.append(opt.bm25_weight)
            if len(calls) in (1, 5):
                control.pause.set()
            hits = {.5: 1, .6: 2, .7: 4, .8: 3}.get(opt.bm25_weight, 0)
            return ([Mock(document_id="doc", chunk=1)] if int(question) < hits else [],)

        with patch("rag_studio.evaluation.tuning.prepare_dataset", return_value=prepared), \
                patch("rag_studio.evaluation.tuning.retrieve", side_effect=search):
            key = tune(None, store, 1, options, "Recall", Event(), Mock(), control=control)
            self.assertEqual(len(calls), 20)
            self.assertIsNone(states[0]["best"])
            self.assertEqual(states[0]["done"], 1)
            self.assertEqual(states[1]["score"], .25)
            self.assertEqual(states[1]["best"]["bm25_weight"], .5)
            result = read_run(store, key)
            self.assertEqual(result["rows"][0]["options"]["bm25_weight"], .7)
            self.assertEqual(len(result["rows"]), 5)
            calls.clear()
            control.notify = lambda state: control.finish.set() if state["best"] else control.pause.clear()
            key = tune(None, store, 1, options, "Recall", Event(), Mock(), control=control)
            saved = read_run(store, key)
            self.assertTrue(saved["early"])
            self.assertEqual(len(saved["rows"]), 1)
            self.assertEqual(saved["rows"][0]["metrics"]["Recall"], .25)

    def test_real_grid_and_apply(self):
        app = QApplication.instance() or QApplication([])
        for font in ("msyh.ttc", "msyhbd.ttc"):
            QFontDatabase.addApplicationFont("C:/Windows/Fonts/" + font)
        app.setStyle("Fusion")
        app.setStyleSheet(STYLESHEET)
        tmp = TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        w = Workspace(AppConfig(), Path(tmp.name) / "chroma")
        entry = w.import_files([SAMPLE]).entries[0]
        chunks = w.chunks(entry.document_id)
        win = StudioWindow(w)
        self.addCleanup(win.history.db.close)
        self.addCleanup(win.close)
        win.resize(1040, 710)
        win.show()
        QTest.qWait(60)
        deadline = time.monotonic() + 15
        while win.worker and time.monotonic() < deadline:
            QTest.qWait(20)
        self.assertIsNone(win.worker)
        win.open_evaluation()
        page = win.evaluation
        questions = [dict(id=str(i), question=q, evidence=[annotation(next(c for c in chunks if q in c.text), 3)])
                     for i, q in enumerate(EXAMPLE_QUESTIONS)]
        key = page.store.create("README 示例", questions)
        page.reload(key)
        setup = TuningSetup(page)
        setup.show()
        QTest.qWait(100)
        self.assertTrue(setup.start.isEnabled())
        self.assertEqual(setup.algorithm.currentData(), "hill")
        self.assertEqual(setup.objective.currentData(), "NDCG")
        if os.getenv("TUNING_PREVIEW"):
            setup.grab().save(str(Path(os.environ["TUNING_PREVIEW"]) / "tuning.png"))
            win.grab().save(str(Path(os.environ["TUNING_PREVIEW"]) / "tuning_page.png"))
        setup.close()
        original = win.options
        with patch.object(AppConfig, "invoke", side_effect=AssertionError), patch.object(
                w.store, "similarity_search_with_score", wraps=w.store.similarity_search_with_score) as dense:
            run = tune(w, page.store, key, setup.options, "NDCG", Event(), Mock(), method="grid")
            self.assertEqual(dense.call_count, 3 * 8)
        self.assertEqual(win.options, original)
        saved = read_run(DatasetStore(page.store.path), run)
        self.assertEqual(len(saved["rows"]), 1184)
        self.assertEqual(saved["method"], "grid")
        self.assertEqual(saved["holdout"], [])
        self.assertTrue(all(row["metrics"]["NDCG"] <= saved["rows"][0]["metrics"]["NDCG"]
                            for row in saved["rows"]))
        view = TuningResults(page, run)
        view.show()
        QTest.qWait(100)
        self.assertEqual(view.table.rowCount(), 1184)
        if os.getenv("TUNING_PREVIEW"):
            view.grab().save(str(Path(os.environ["TUNING_PREVIEW"]) / "tuning_results.png"))
        view.apply_selected()
        self.assertEqual(win.history.options(), Options(**saved["rows"][0]["options"]))
        stop = Event()
        self.assertIsNone(tune(w, page.store, key, setup.options, "Recall", stop,
                               lambda *_: stop.set()))
        self.assertEqual(len(history(page.store)), 1)
        delete_run(page.store, run)
        self.assertFalse(history(page.store))

        # Exercise the actual worker and modal dialogs with a small holdout set.
        extra = [dict(q, id="extra"+q["id"], question="请问" + q["question"]) for q in questions]
        key = page.store.create("留出验证", questions + extra)
        page.reload(key)
        seen = []

        def start():
            dialog = app.activeModalWidget()
            if isinstance(dialog, TuningSetup):
                dialog.preset(True)
                for group, keep in zip(dialog.groups, ((10,), (60,), (1, 3), (False,))):
                    for value, btn in group.items():
                        btn.setChecked(value in keep)
                dialog.refresh()
                dialog.start.click()
            elif dialog:
                dialog.reject()

        def finish():
            dialog = app.activeModalWidget()
            if isinstance(dialog, TuningResults):
                seen.append(dialog.check.text())
                dialog.reject()
            elif win.worker:
                QTimer.singleShot(40, finish)
            elif dialog:
                dialog.reject()

        QTimer.singleShot(80, start)
        QTimer.singleShot(180, finish)
        page.tuning.click()
        deadline = time.monotonic() + 10
        while win.worker and time.monotonic() < deadline:
            QTest.qWait(20)
        self.assertTrue(seen)
        self.assertIn("留出验证", seen[0])
        saved = read_run(page.store, history(page.store)[0]["id"])
        self.assertEqual(len(saved["rows"]), 2)
        self.assertEqual(len(saved["holdout"]), 1)
        self.assertIn("NDCG", saved["rows"][0]["validation"])
        self.assertEqual(saved["method"], "hill")

        # Pause the worker on its second configuration and resume from the dialog.
        progress = TuningProgress(win)
        progress.show()
        choices = grid(win.options, (10,), (60,), (1, 3), (False,))
        def advance(done, total, message):
            progress.advanced.emit(done, total, message)
            if "第 1 轮" in message and done == 0:
                progress.control.pause.set()
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(tune, w, page.store, key, choices, "NDCG", progress.stop,
                                 advance, control=progress.control)
            try:
                deadline = time.monotonic() + 8
                while not progress.save.isVisible() and not future.done() and time.monotonic() < deadline:
                    QTest.qWait(25)
                self.assertFalse(future.done())
                self.assertIn("当前最佳", progress.details.text())
                self.assertTrue(progress.save.isEnabled())
                if os.getenv("TUNING_PREVIEW"):
                    progress.grab().save(str(Path(os.environ["TUNING_PREVIEW"]) / "tuning_pause.png"))
                progress.toggle.click()
                self.assertFalse(read_run(page.store, future.result(timeout=8))["early"])
            finally:
                progress.reject()
