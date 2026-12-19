from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import time
import unittest
from unittest.mock import patch, Mock
from zipfile import ZipFile

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtCore import QTimer
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication
from rag_studio.engine import AppConfig, Workspace, WorkspaceError
from rag_studio.evaluation.benchmark import BUNDLED, LEGACY, read_package, install, isolated, cache
from rag_studio.evaluation.benchmark_ui import Picker
from rag_studio.evaluation.experiment_ui import Setup
from rag_studio.evaluation.experiments import run_experiment, report
from rag_studio.evaluation.storage import DatasetStore
from rag_studio.style import STYLESHEET
from rag_studio.window import StudioWindow


def fixture(path, fault=""):
    docs, questions, labels = [], [], {}
    groups = dict(quick_20=[], standard_100=[], full_200=[])
    with ZipFile(path, "w") as z:
        for i in range(1, 21):
            key = f"D{i:02d}"
            raw = f"# {key}\n\n## 介绍\n测试文档 {key} 的编号是 {i}。".encode()
            file = f"documents/{key}-测试.md"
            docs.append(dict(id=key, domain="测试甲" if i <= 10 else "测试乙", title=key,
                             file=file, author="Test", license="Test", license_url="https://example.org/",
                             source_url="https://example.org/", sha256=sha256(raw).hexdigest()))
            z.writestr("lite/" + file, raw)
            for code, category in (("S", "语义理解"), ("K", "关键词匹配")):
                for n in range(1, 6):
                    uid = f"{key}-{code}0{n}"
                    labels[uid] = [[key, 1, 3]]
                    anchor = dict(document=key, section="介绍", quote=f"测试文档 {key}", relevance=3)
                    questions.append(dict(id=uid, question=f"{uid} 编号是多少？", category=category,
                                          primary_document=key, evidence=[anchor]))
                    groups["full_200"].append(uid)
                    preferred = code == ("S" if i % 2 else "K")
                    if n == 1 and preferred:
                        groups["quick_20"].append(uid)
                    if n <= 2 or n == 3 and preferred:
                        groups["standard_100"].append(uid)
        if fault == "sha":
            docs[0]["sha256"] = "0"*64
        if fault == "quote":
            questions[0]["evidence"][0]["quote"] = "missing"
        if fault == "id":
            questions[1]["id"] = questions[0]["id"]
        if fault == "path":
            z.writestr("../bad", "test")
        if fault == "subset":
            groups["quick_20"].pop()
        if fault != "anchors":
            z.writestr("lite/labels.json", json.dumps(labels))
        z.writestr("lite/manifest.json", json.dumps(dict(version="1.0", documents=docs)))
        z.writestr("lite/questions.json", json.dumps(dict(version="1.0", questions=questions)))
        z.writestr("lite/subsets.json", json.dumps(groups))


class BenchTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.zip = self.root / "bench.zip"
        self.store = DatasetStore(self.root / "evaluation.sqlite3")
        self.config = AppConfig()
        fixture(self.zip)

    def test_bundled_snapshot(self):
        pkg = read_package(BUNDLED)
        old = read_package(LEGACY)
        self.assertNotEqual(pkg.corpus, old.corpus)
        self.assertEqual([len(pkg.select(s)) for s in pkg.sizes], [40, 200, 400])
        self.assertEqual(pkg.select("full_400", "Kubernetes"), old.select("full_200"))
        self.assertEqual(len(pkg.select("full_400", "Kubernetes / cluster-administration")), 20)
        self.assertEqual(len(pkg.select("standard_200", "深度学习", "语义理解")), 25)
        previous = read_package(BUNDLED.with_name("TraceRAG-Bench-Lite-v2.0.zip"))
        self.assertEqual(pkg.version, "2.1")
        self.assertEqual(pkg.docs, previous.docs)
        self.assertEqual(pkg.subsets, previous.subsets)
        self.assertEqual({u: q["question"] for u, q in pkg.questions.items()},
                         {u: q["question"] for u, q in previous.questions.items()})
        self.assertEqual(sum(len(v) for v in pkg.labels.values()), 620)
        self.assertIn(["D19", 4, 3], pkg.labels["D19-S05"])
        self.assertIn(["D33", 5, 2], pkg.labels["D37-K04"])
        self.assertNotIn(["D33", 4, 2], pkg.labels["D37-K04"])
        # Use real parsing, Chroma and SQLite without running 1,188 embedding inferences.
        with patch("rag_studio.engine.SemanticEmbeddings") as model:
            model.return_value.embed_documents.side_effect = lambda texts: [[1., 0.]] * len(texts)
            key = install(self.store, self.config, pkg, "full_400", "", "", Event(), Mock())
        rows = {q["id"]: q for q in self.store.snapshot(key)["questions"]}
        ws = isolated(self.store, self.config, pkg.corpus)
        chunks = {(doc, c.chunk): c for doc, d in pkg.docs.items() for c in ws.chunks(d["sha256"])}
        self.assertEqual(len(chunks), 1188)
        with ZipFile(BUNDLED) as z:
            self.assertIsNone(z.testzip())
            root = BUNDLED.stem + "/"
            self.assertEqual(json.loads(z.read(root + "anchors.json")),
                             {u: q["evidence"] for u, q in pkg.questions.items()})
            for size in pkg.sizes:
                data = json.loads(z.read(root + "datasets/" + size + ".json"))
                self.assertEqual(data["version"], 2)
                self.assertEqual(data["questions"], [rows[uid] for uid in pkg.select(size)])
            for line in z.read(root + "chunks.jsonl").splitlines():
                record = json.loads(line)
                c = chunks.pop((record["source"], record["chunk"]))
                self.assertEqual((c.document_id, c.name, c.text, c.page, c.position),
                                 tuple(record[k] for k in ("document_id", "document", "text", "page", "position")))
            self.assertFalse(chunks)
        exp = run_experiment(Workspace(self.config, self.root / "user"), self.store, key, "完整",
                             ["纯 BM25"], [5], False, Event(), Mock())
        info, cfg, _ = report(self.store, exp)
        self.assertEqual(info["status"], "已完成")
        self.assertEqual(len(cfg["questions"]), 400)

    def test_validation(self):
        pkg = read_package(self.zip)
        self.assertEqual(len(pkg.select("standard_100", "测试甲")), 50)
        self.assertEqual(len(pkg.select("full_200", "", "关键词匹配")), 100)
        for fault in ("sha", "id", "quote", "path", "subset"):
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                fixture(self.zip, fault)
                read_package(self.zip)

    def test_isolation_and_restart(self):
        pkg = read_package(self.zip)
        stop = Event()

        def load():
            return install(self.store, self.config, pkg, "quick_20", "", "", stop, Mock())

        stop.set()
        self.assertIsNone(load())
        stop.clear()
        pkg.labels["D20-K05"][0][1] = 99
        with self.assertRaisesRegex(ValueError, "D20-K05"):
            load()
        self.assertFalse(self.store.datasets())
        pkg.labels["D20-K05"][0][1] = 1
        key = load()
        self.store = DatasetStore(self.store.path)
        fixture(self.zip, "anchors")
        pkg = read_package(self.zip)
        with patch.object(Workspace, "import_files", side_effect=AssertionError):
            self.assertEqual(load(), key)
        self.assertEqual(len(self.store.datasets()), 1)
        full = install(self.store, self.config, pkg, "full_200", "", "", stop, Mock())
        self.assertEqual(len(self.store.snapshot(full)["questions"]), 200)
        self.assertEqual(self.store.benchmark(key)["corpus"], self.store.benchmark(full)["corpus"])
        self.assertTrue((cache(self.store) / "latest.zip").exists())
        q = self.store.snapshot(key)["questions"][0]
        for fn, args in [(self.store.save, (key, q)), (self.store.delete, (key, q["id"])),
                         (self.store.rename, (key, "other")), (self.store.propose, (key, [q], "test", False))]:
            with self.assertRaisesRegex(ValueError, "只读"):
                fn(*args)
        user = Workspace(self.config, self.root / "chroma")
        with patch.object(user, "library", side_effect=AssertionError):
            exp = run_experiment(user, self.store, key, "test", ["纯 BM25", "混合"], [3], False, stop, Mock())
        info, cfg, _ = report(self.store, exp)
        self.assertEqual(info["status"], "已完成")
        self.assertEqual(len(cfg["documents"]), 20)
        self.assertFalse(user.index_dir.exists())
        bench = isolated(self.store, self.config, cfg["benchmark"]["corpus"])
        bench.remove(q["evidence"][0]["document_id"])
        with self.assertRaisesRegex(WorkspaceError, "索引"):
            run_experiment(user, self.store, key, "test", ["纯 BM25"], [1], False, stop, Mock())
        self.assertEqual(load(), key)
        self.store.delete(key)
        self.assertIsNone(self.store.benchmark(key))
        self.assertEqual(len(report(self.store, exp)[1]["questions"]), 20)

    def test_picker_and_setup(self):
        app = QApplication.instance() or QApplication([])
        for font in ("msyh.ttc", "msyhbd.ttc"):
            QFontDatabase.addApplicationFont("C:/Windows/Fonts/" + font)
        app.setStyle("Fusion")
        app.setStyleSheet(STYLESHEET)
        win = StudioWindow(Workspace(self.config, self.root / "chroma"))
        self.addCleanup(win.history.db.close)
        self.addCleanup(win.close)
        win.show()

        def wait():
            app.processEvents()
            end = time.monotonic() + 45
            while win.worker and time.monotonic() < end:
                app.processEvents()
                time.sleep(.02)
            self.assertIsNone(win.worker)

        wait()
        win.eval_nav.click()
        page = win.evaluation
        custom = self.store.create("自定义")
        page.reload(custom)

        picker = Picker(page)
        picker.show()
        picker.buttons["full_400"].click()
        app.processEvents()
        self.assertIn("400 题", picker.count.text())
        if os.getenv("EVAL_PREVIEW"):
            picker.grab().save(str(Path(os.environ["EVAL_PREVIEW"]) / "benchmark.png"))
        picker.switch.click()
        self.assertEqual(picker.size, "quick_20")
        picker.switch.click()
        self.assertEqual(picker.size, "quick_40")
        picker.close()

        def accept():
            dialog = app.activeModalWidget()
            if isinstance(dialog, Picker):
                dialog.buttons["standard_100"].click()
                dialog.domain.setCurrentIndex(1)
                dialog.category.setCurrentIndex(1)
                dialog.accept()

        with patch("rag_studio.evaluation.benchmark_ui.BUNDLED", self.zip), patch.object(win, "show_notice") as notice:
            QTimer.singleShot(100, accept)
            page.benchmark.click()
            wait()
            notice.assert_not_called()
        app.processEvents()
        app.processEvents()
        if os.getenv("EVAL_PREVIEW"):
            page.grab().save(str(Path(os.environ["EVAL_PREVIEW"]) / "benchpage.png"))
        self.assertEqual(len(page.questions), 25)
        self.assertFalse(page.annotate.isEnabled())
        self.assertEqual(page.modify.text(), "查看证据")
        page.search.setText(page.questions[0]["id"])
        self.assertEqual(len(page.matches), 1)
        page.search.clear()
        setup = Setup(page)
        self.assertTrue(setup.start.isEnabled())
        self.assertIn("独立基准库", setup.coverage.text())
        setup.datasets.setCurrentIndex(setup.datasets.findData(custom))
        self.assertFalse(setup.start.isEnabled())
        setup.close()
        page.reload(custom)
        self.assertTrue(page.annotate.isEnabled())
