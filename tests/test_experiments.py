import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import time
import unittest
from unittest.mock import Mock, patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtCore import QTimer, QEvent
from PySide6.QtGui import QFontDatabase, QHelpEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QToolTip
from rag_studio.engine import Workspace, AppConfig, SAMPLE
from rag_studio.evaluation.experiments import (STRATEGIES, calls_per_question, run_experiment,
                                               history, report, delete_experiment)
from rag_studio.evaluation.metrics import scores, summary
from rag_studio.evaluation.storage import DatasetStore, annotation
from rag_studio.evaluation.experiment_ui import Setup, Results
from rag_studio.style import STYLESHEET
from rag_studio.window import StudioWindow


class MetricsTests(unittest.TestCase):
    def test_graded_ranking(self):
        result = scores({"a": 3, "b": 2, "c": 1}, ["d", "a", "a", "b"], 5)
        self.assertAlmostEqual(result["Recall"], 2/3)
        self.assertEqual(result["Precision"], .4)
        self.assertEqual(result["Hit Rate"], 1)
        self.assertEqual(result["MRR"], .5)
        expected = (7/math.log2(3) + 3/math.log2(5)) / (7 + 3/math.log2(3) + .5)
        self.assertAlmostEqual(result["NDCG"], expected)
        self.assertEqual(scores({"a": 3, "b": 1}, ["a", "b"], 1)["NDCG"], 1)
        self.assertFalse(any(scores({"a": 1}, [], 3).values()))
        self.assertFalse(any(scores({"a": 1}, ["b", "a"], 1).values()))
        with self.assertRaises(ValueError):
            scores({}, [], 1)


class ExperimentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(cls.temp.cleanup)
        cls.w = Workspace(AppConfig("fake"), Path(cls.temp.name) / "chroma")
        cls.entry = cls.w.import_files([SAMPLE]).entries[0]
        cls.source = next(s for s in cls.w.chunks(cls.entry.document_id) if "BM25" in s.text)

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = DatasetStore(Path(temp.name) / "evaluation.sqlite3")
        self.q = dict(id="1", question="混合检索是如何工作的？", evidence=[annotation(self.source, 3)])
        self.key = self.store.create("README", [self.q])
        self.stop = Event()

    def execute(self, strategies, online=False, progress=None):
        return run_experiment(self.w, self.store, self.key, "对比", strategies, [1, 3, 5], online,
                              self.stop, progress or Mock())

    def test_all_local(self):
        with patch.object(AppConfig, "invoke", side_effect=AssertionError) as call:
            key = self.execute(list(STRATEGIES))
            call.assert_not_called()
        self.store.delete(self.key)
        reopened = DatasetStore(self.store.path)
        info, config, groups = report(reopened, key)
        self.assertEqual(info["status"], "已完成")
        self.assertEqual(len(groups), 10)
        self.assertEqual(history(reopened)[0]["done"], 10)
        for rows in groups.values():
            self.assertEqual(len(rows), 1)
            self.assertNotIn("error", rows[0])
            self.assertEqual(set(rows[0]["scores"]), {"1", "3", "5"})
            self.assertEqual(summary(rows, 5)["count"], 1)
        self.assertEqual(summary(groups["纯 BM25"], 5)["Recall"], 1)
        self.assertEqual(config["questions"][0]["evidence"][0]["text"], self.source.text)
        delete_experiment(reopened, key)
        self.assertFalse(history(reopened))

    def test_skip_and_remap(self):
        self.store.save(self.key, dict(self.q, evidence=[dict(self.q["evidence"][0], chunk=999)]))
        self.store.save(self.key, dict(id="2", question="无标注"))
        self.store.save(self.key, dict(self.q, id="3", evidence=[dict(self.q["evidence"][0], text="已删除")]))
        self.store.save(self.key, dict(self.q, id="4", evidence=[dict(self.q["evidence"][0], document_id="0"*64)]))
        info, cfg, groups = report(self.store, self.execute(["纯 BM25"]))
        self.assertEqual(info["total"], 1)
        self.assertEqual(len(cfg["skipped"]), 3)
        self.assertEqual(cfg["questions"][0]["mapped"][0][1], self.source.chunk)
        self.assertEqual(summary(groups["纯 BM25"], 5)["Recall"], 1)

    def test_independent_candidate_limits(self):
        from types import SimpleNamespace
        chunks = self.w.chunks(self.entry.document_id)
        docs = [SimpleNamespace(metadata=vars(c), page_content=c.text) for c in chunks]
        keys = [(c.document_id, c.chunk) for c in chunks]
        # Even when every logit is below -4, rank all candidates and keep the best K.
        weights = {c.name + "\n" + c.text: i - len(chunks) - 4 for i, c in enumerate(chunks)}
        with patch.object(self.w.store, "similarity_search_with_score",
                          side_effect=lambda q, k, filter: [(d, 0) for d in docs[:k]]) as dense, \
                patch("rag_studio.retrieval.BM25.search", side_effect=lambda q, n: keys[:n]) as sparse, \
                patch("rag_studio.retrieval.rerank", side_effect=lambda q, texts: [weights[t] for t in texts]) as rank:
            exp = self.execute(["混合", "混合 + 重排"])
        _, cfg, groups = report(self.store, exp)
        self.assertEqual(cfg["candidate_limits"], {"1": 2, "3": 6, "5": 10})
        self.assertEqual([call.kwargs["k"] for call in dense.call_args_list], [2, 6, 10])
        self.assertEqual([call.args[1] for call in sparse.call_args_list], [2, 6, 10])
        self.assertEqual(rank.call_count, min(10, len(chunks)))
        by_k = groups["混合 + 重排"][0]["by_k"]
        self.assertEqual([len(by_k[k]["hits"]) for k in ("1", "3", "5")], [1, 3, 5])
        self.assertEqual(by_k["1"]["hits"][0]["chunk"], chunks[1].chunk)
        self.assertEqual(by_k["3"]["hits"][0]["chunk"], chunks[5].chunk)
        self.assertEqual(by_k["3"]["reused_pairs"], 2)
        self.assertEqual(summary(groups["混合 + 重排"], 1)["ms"], by_k["1"]["ms"])

    def test_cancel(self):
        def cancel(done, total, name):
            if done == 1:
                self.stop.set()
        key = self.execute(["纯 BM25", "混合"], progress=cancel)
        info, _, groups = report(self.store, key)
        self.assertEqual(info["status"], "已取消")
        self.assertEqual(len(groups["纯 BM25"]), 1)
        self.assertFalse(groups["混合"])

    def test_plan_once_and_failure(self):
        strategies = ["混合 + 改写", "混合 + 改写 + 重排"]
        self.assertEqual(calls_per_question(STRATEGIES), 3)
        with patch.object(AppConfig, "invoke", return_value="invalid") as call:
            key = self.execute(strategies, True)
            self.assertEqual(call.call_count, 1)
            info, _, groups = report(self.store, key)
            self.assertEqual(info["status"], "全部失败")
            self.assertEqual(summary(groups[strategies[0]], 3), {})
        with patch.object(AppConfig, "invoke", return_value='{"query":"BM25"}') as call:
            key = self.execute(strategies, True)
            self.assertEqual(call.call_count, 1)
            for rows in report(self.store, key)[2].values():
                self.assertEqual(rows[0]["queries"], ["BM25"])

    def test_all_skipped(self):
        self.store.save(self.key, dict(self.q, evidence=[]))
        with patch.object(AppConfig, "invoke") as call:
            info, cfg, groups = report(self.store, self.execute(["混合 + 改写"], True))
            call.assert_not_called()
        self.assertEqual(info["status"], "无有效问题")
        self.assertEqual(cfg["skipped"][0]["reason"], "未标注证据")
        self.assertFalse(groups["混合 + 改写"])

    def test_dialog(self):
        app = QApplication.instance() or QApplication([])
        for font in ("msyh.ttc", "msyhbd.ttc"):
            QFontDatabase.addApplicationFont("C:/Windows/Fonts/" + font)
        app.setStyle("Fusion")
        app.setStyleSheet(STYLESHEET)
        win = StudioWindow(self.w)
        self.addCleanup(win.history.db.close)
        self.addCleanup(win.close)
        win.show()
        QTest.qWait(80)
        for _ in range(500):
            app.processEvents()
            if not win.worker:
                break
            time.sleep(.02)
        win.eval_nav.click()
        page = win.evaluation
        page.store = self.store
        page.reload(self.key)

        def snapshot(widget, filename):
            QTest.qWait(80)
            if os.getenv("EVAL_PREVIEW"):
                widget.grab().save(str(Path(os.environ["EVAL_PREVIEW"]) / (filename + ".png")))

        for question, keyword in (("TraceRAG 支持哪些文件格式？", "TraceRAG 支持 PDF"),
                                  ("如何启用模型问答？", "API Base URL")):
            src = next(s for s in self.w.chunks(self.entry.document_id) if keyword in s.text)
            self.store.save(self.key, dict(question=question, category="关键词匹配",
                                           evidence=[annotation(src, 3)]))
        page.reload(self.key)
        from rag_studio.retrieval import Options
        win.options = Options(bm25_weight=2, rrf_c=10)
        setup = Setup(page)
        self.assertEqual(setup.fusion.bm25.value(), 2)
        self.assertIn("2 / (10 + BM25", setup.fusion.formula.text())
        setup.choose(2)
        self.assertFalse(setup.fusion.isEnabled())
        setup.choose(3)
        setup.fusion.dense.setValue(0)
        setup.fusion.bm25.setValue(0)
        self.assertFalse(setup.start.isEnabled())
        setup.fusion.reset()
        self.assertEqual(win.options.rrf_c, 10)
        setup.show()
        setup.choose(10)
        snapshot(setup, "experiment_setup")
        self.assertEqual(len(setup.strategies), 10)
        self.assertFalse(setup.online)
        self.assertTrue(setup.start.isEnabled())
        setup.close()
        captured = []

        def configure():
            active = app.activeModalWidget()
            if isinstance(active, Setup):
                active.choose(10)
                active.fusion.constant.setValue(8)
                active.fusion.dense.setValue(.75)
                active.start.click()
            elif active:
                active.reject()

        def close_view():
            active = app.activeModalWidget()
            if isinstance(active, Results):
                captured.append(active.table.rowCount())
                active.accept()
            elif win.worker:
                QTimer.singleShot(80, close_view)
            elif active:
                active.reject()

        QTimer.singleShot(80, configure)
        QTimer.singleShot(180, close_view)
        page.experiment.click()
        for _ in range(5000):
            app.processEvents()
            if not win.worker:
                break
            time.sleep(.02)
        self.assertEqual(captured, [10])
        self.assertEqual(history(self.store)[0]["done"], 30)
        key = history(self.store)[0]["id"]
        view = Results(page, key)
        view.show()
        self.assertEqual(view.config["strategies"]["混合"]["rrf_c"], 8)
        self.assertEqual(view.config["strategies"]["混合 + 重排"]["dense_weight"], .75)
        self.assertEqual(view.config["strategies"]["纯 BM25"]["rrf_c"], 60)
        self.assertEqual(win.options.rrf_c, 10)
        self.assertIn("C = 8", view.status.text())
        snapshot(view, "experiment_results")
        self.assertEqual(view.table.rowCount(), 10)
        header = view.table.horizontalHeader()
        self.assertEqual(len(header.findChildren(QLabel, "featureHelp")), 5)
        for width in (1120, 940):
            view.resize(width, view.height())
            app.processEvents()
            for column, cell in header.cells.items():
                icon = cell.findChild(QLabel, "featureHelp")
                title = view.table.horizontalHeaderItem(column)
                self.assertEqual(icon.accessibleName(), title.text() + "说明")
                self.assertTrue(icon.isVisible())
                self.assertEqual(cell.x(), header.sectionViewportPosition(column))
                self.assertTrue(cell.rect().contains(icon.geometry()))
                point = icon.rect().center()
                app.sendEvent(icon, QHelpEvent(QEvent.Type.ToolTip, point, icon.mapToGlobal(point)))
                self.assertEqual(QToolTip.text(), title.toolTip())
        QToolTip.hideText()
        view.cutoff.setCurrentIndex(0)
        self.assertEqual(view.k, 1)
        self.assertTrue(all(not r["scores"]["1"]["Hit Rate"] for r in view.rows))
        first, second, third = view.groups[view.names[0]]
        for row, rank in ((first, 1), (second, 3)):
            for k in (1, 3, 5):
                row["scores"][str(k)]["Hit Rate"] = float(rank <= k)
        third["error"] = "测试错误"
        view.refresh()
        self.assertEqual(view.rows, [second])
        self.assertEqual(view.items.count(), 1)
        self.assertIn(view.questions[second["id"]]["question"], view.detail.toPlainText())
        self.assertIn("标准证据", view.detail.toPlainText())
        self.assertIn("测试错误", view.issues[0])
        self.assertEqual(view.table.item(0, 4).text(), "50.0%")
        view.cutoff.setCurrentIndex(1)
        self.assertEqual(view.items.count(), 0)
        self.assertIn("全部命中", view.detail.toPlainText())
        self.assertEqual(view.table.item(0, 4).text(), "100.0%")
        view.table.setCurrentCell(1, 0)
        self.assertEqual(view.rows, [r for r in view.groups[view.names[1]] if not r["scores"]["3"]["Hit Rate"]])
        self.assertFalse(view.issues)
        view.groups[view.names[1]] = []
        view.refresh()
        self.assertIn("暂无成功执行", view.detail.toPlainText())
        view.close()
        self.assertFalse(win.history.search(""))
