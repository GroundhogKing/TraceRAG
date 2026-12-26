import os
import time
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtWidgets import QApplication, QTabWidget
from rag_studio.report_dialog import ParseReport
from PySide6.QtTest import QTest
from docx import Document

from rag_studio.engine import AppConfig, SAMPLE as README, Workspace, read_pages
from rag_studio.window import StudioWindow
from rag_studio.inspector import TraceDialog, SettingsDialog
from rag_studio.retrieval import Options
from itertools import product
from rag_studio.style import STYLESHEET


SAMPLE = Path(__file__).with_name("fixtures") / "retrieval.md"


class StudioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = TemporaryDirectory(ignore_cleanup_errors=True)
        cls.root = Path(cls.temp.name)
        cls.w = Workspace(AppConfig("test"), cls.root / "index")
        cls.app = QApplication.instance() or QApplication([])
        from PySide6.QtGui import QFontDatabase
        for font in ("msyh.ttc", "msyhbd.ttc"):
            QFontDatabase.addApplicationFont("C:/Windows/Fonts/" + font)
        cls.app.setStyle("Fusion")
        cls.app.setStyleSheet(STYLESHEET)

    def test_upgrade_from_bge_small(self):
        import chromadb
        from chromadb.config import Settings
        from rag_studio.models import SemanticEmbeddings
        folder = self.root / "from-small"
        client = chromadb.PersistentClient(path=str(folder), settings=Settings(anonymized_telemetry=False))
        old = client.create_collection("zhiyu_bge_zh_v1")
        meta = dict(name="文档.md", document_id="old", chunk=1, page=0)
        old.add(ids=["old:0"], documents=["测试服务配置"], metadatas=[meta], embeddings=[[0.1]*512])
        (folder / "bge-migrated").touch()
        ws = Workspace(AppConfig(), folder)
        with patch.object(SemanticEmbeddings, "embed_documents", side_effect=RuntimeError("interrupted")):
            with self.assertRaises(RuntimeError):
                ws.library()
        self.assertFalse((folder / "bge-m3-v1-ready").exists())
        self.assertEqual(ws.library()[0].chunks, 1)
        result = ws.store.get(include=["embeddings", "metadatas", "documents"])
        self.assertEqual(result["ids"], ["old:0"])
        self.assertEqual(result["metadatas"], [meta])
        self.assertEqual(result["documents"], ["测试服务配置"])
        self.assertEqual(len(result["embeddings"][0]), 1024)
        self.assertEqual(len(old.get(include=["embeddings"])["embeddings"][0]), 512)
        ws.remove("old")
        self.assertFalse(Workspace(AppConfig(), folder).library())

    def test_legacy(self):
        import chromadb
        import sqlite3
        from chromadb.config import Settings
        from rag_studio.history import History
        folder = self.root / "legacy"
        client = chromadb.PersistentClient(path=str(folder), settings=Settings(anonymized_telemetry=False))
        old = client.create_collection("zhiyu_lexical_v1")
        old.add(ids=["legacy:0"], documents=["出差补贴每日 200 元"], embeddings=[[0.1, 0.2]],
                metadatas=[dict(name="出差.txt", document_id="legacy", chunk=1, page=0)])
        w = Workspace(AppConfig(), folder)
        self.assertEqual(w.library()[0].chunks, 1)
        self.assertIn("200", w.ask("出差补贴", False).text)
        w.remove("legacy")
        self.assertFalse(Workspace(AppConfig(), folder).library())
        self.assertEqual(old.count(), 1)
        path = self.root / "legacy.sqlite"
        db = sqlite3.connect(path)
        db.executescript("""
            CREATE TABLE turns(id INTEGER PRIMARY KEY, chat, question, reply, refs, generated, mode, scope, created);
            INSERT INTO turns VALUES(1,1,'问题','回答','[]',0,'本地',NULL,'2026');
        """)
        db.close()
        h = History(path)
        self.assertIsNone(h.turns(1)[0].answer.trace)
        h.db.close()

    def test_gpt_planning(self):
        from rag_studio.retrieval import plan
        with patch("langchain_openai.ChatOpenAI.invoke") as call:
            call.return_value.text = '{"query":"内测日期","variants":["内测时间","内测时间","内测安排"]}'
            queries, mode = plan(self.w, "何时？", [], Options(True, True, False), True)
            self.assertEqual(mode, self.w.config.label)
            self.assertEqual(queries, ["内测日期", "何时？", "内测时间", "内测安排"])
            call.return_value.text = "invalid"
            self.assertIn("本地规则", plan(self.w, "何时？", [], Options(), True)[1])

    def test_word(self):
        doc = Document()
        doc.add_paragraph("出差补贴")
        doc.add_table(1, 1).cell(0, 0).text = "每日 200 元"
        buf = BytesIO()
        doc.save(buf)
        self.assertIn("每日 200 元", read_pages(buf.getvalue(), ".docx")[0][1])

    def test_retrieval(self):
        other = self.root / "预算.txt"
        other.write_text("汽车维修预算三万元", encoding="utf8")
        report = self.w.import_files([SAMPLE, SAMPLE, other])
        self.assertEqual(report.duplicates, 1)
        scope = next(e.document_id for e in report.entries if e.name == other.name)
        self.assertFalse(self.w.ask("内测", False, scope=scope).sources)
        self.w.remove(scope)
        with patch("langchain_openai.ChatOpenAI.invoke") as invoke:
            invoke.return_value.text = "两周 [1]"
            result = self.w.ask("那持续多久？", True, history=(("内测什么时候开始？", "六月"),))
            self.assertTrue(result.generated)
            self.assertIn(("ai", "六月"), invoke.call_args.args[0])
            self.assertIn("两周", result.sources[0].text)

    def test_restart_mode(self):
        folder = self.root / "restart" / "index"
        cfg = AppConfig("mock-key", "qwen-plus", "dashscope", streaming=False)
        def reopen(config):
            win = StudioWindow(Workspace(config, folder))
            self.wait_idle(win)
            return win

        win = reopen(cfg)
        self.assertFalse(win.use_llm)
        with patch("rag_studio.window.ProviderDialog.exec", return_value=2):
            win.model_settings()
        win.close()
        win.history.db.close()
        with patch.object(AppConfig, "load", return_value=AppConfig("mock-key", "qwen-plus", "dashscope")):
            win = reopen(AppConfig("other"))
        self.assertTrue(win.use_llm)
        self.assertEqual(win.mode_badge.text(), "通义千问")
        with patch.object(AppConfig, "invoke", return_value="模型直接回答") as invoke:
            win.question.setPlainText("没有资料时也请回答")
            win.send()
            self.wait_idle(win)
            invoke.assert_called_once()
            self.assertIsNone(invoke.call_args.kwargs["on_chunk"])
            self.assertTrue(win.history.turns(win.chat_id)[0].answer.generated)
        self.assertFalse(win.history.restore_mode(AppConfig("", "qwen-plus", "dashscope"))[1])
        with patch("rag_studio.window.ProviderDialog.exec", return_value=1):
            win.model_settings()
        win.close()
        win.history.db.close()
        win = reopen(cfg)
        self.assertFalse(win.use_llm)
        win.close()
        win.history.db.close()

    def test_streaming_window(self):
        from rag_studio.widgets import AnswerView
        workspace = Workspace(AppConfig("test"), self.root / "stream" / "index")
        win = StudioWindow(workspace)
        win.show()
        self.wait_idle(win)
        win.use_llm = True

        def respond(messages, *, on_chunk, cancel):
            on_chunk("**第一段**")
            cancel.wait(3)
            return "不应保存"

        with patch.object(AppConfig, "invoke", side_effect=respond):
            win.question.setPlainText("测试中止")
            win.send()
            for _ in range(100):
                QTest.qWait(20)
                if any(v.isVisible() and v.toPlainText() == "第一段" for v in win.findChildren(AnswerView)):
                    break
            else:
                self.fail("未显示增量 Markdown")
            win.stop_button.click()
            self.wait_idle(win)
            self.assertIsNone(win.chat_id)
            self.assertEqual(win.question.toPlainText(), "测试中止")
            self.assertTrue(win.send_button.isVisible())

        def fail(messages, *, on_chunk, cancel):
            from rag_studio.llm import WorkspaceError
            on_chunk("中断前的片段")
            raise WorkspaceError("连接中断")

        with patch.object(AppConfig, "invoke", side_effect=fail):
            win.send()
            self.wait_idle(win)
            self.assertIsNone(win.chat_id)
            self.assertTrue(any(v.toPlainText() == "中断前的片段" for v in win.findChildren(AnswerView)))

        def complete(messages, *, on_chunk, cancel):
            on_chunk("第一段")
            on_chunk("第二段")
            return "第一段第二段"

        with patch.object(AppConfig, "invoke", side_effect=complete):
            win.send()
            self.wait_idle(win)
            turn, = win.history.turns(win.chat_id)
            self.assertEqual(turn.answer.text, "第一段第二段")
            self.assertIn("ttft_ms", turn.answer.trace)
        win.close()

    def test_model_without_chunks(self):
        question = "讲讲我的cmakelists的组成"
        workspace = Workspace(AppConfig("test"), self.root / "direct" / "index")
        win = StudioWindow(workspace)
        win.show()
        self.wait_idle(win)
        win.use_llm = True
        with patch.object(AppConfig, "invoke", return_value="通用说明") as invoke:
            win.question.setPlainText(question)
            win.send()
            self.wait_idle(win)
            self.assertEqual(invoke.call_count, 1)
            self.assertEqual(invoke.call_args.args[0][-1], ("human", question))
            turn = win.history.turns(win.chat_id)[0]
            self.assertTrue(turn.answer.generated)
            self.assertEqual(turn.mode, workspace.config.label)
            self.assertFalse(turn.answer.sources)
        win.close()
        win.history.db.close()
        workspace.import_files([SAMPLE])
        with patch("rag_studio.retrieval.rerank", side_effect=lambda q, docs: [-10] * len(docs)), patch.object(
                AppConfig, "invoke", side_effect=['{"query":"内测安排"}', "通用说明"]) as invoke:
            answer = workspace.ask(question, True)
            self.assertGreater(answer.trace["unique"], 0)
            self.assertTrue(answer.sources)
            self.assertEqual(answer.trace["ranks"][0]["score"], -10)
            self.assertTrue(answer.generated)
            prompt = invoke.call_args.args[0][-1][1]
            self.assertTrue(prompt.startswith(question))
            self.assertIn(answer.sources[0].text, prompt)
        with patch.object(AppConfig, "invoke", return_value="六月 [1]") as invoke:
            answer = workspace.ask("内测安排", True, options=Options(False, False, False))
            self.assertTrue(answer.sources)
            prompt = invoke.call_args.args[0][-1][1]
            self.assertTrue(prompt.startswith("内测安排"))
            self.assertIn(answer.sources[0].text, prompt)

    def test_legacy_query_display(self):
        from rag_studio.retrieval import display_steps
        trace = dict(question="原问题", options=dict(rewrite=True, multi=True),
                     queries=["独立问题", "原问题"], steps=[dict(title="查询规划", detail="千问", ms=125)])
        first, second = display_steps(trace)
        self.assertIn("独立问题", first["detail"])
        self.assertEqual(second["title"], "多询问生成")
        self.assertIsNone(second["ms"])
        trace["queries"] = ["原问题"]
        self.assertEqual(display_steps(trace)[0]["status"], "保留原询问")

    def test_strategies(self):
        self.w.import_files([SAMPLE])
        for flags in product((False, True), repeat=3):
            config = Options(*flags, 2)
            result = self.w.ask("请问内测什么时候开始？", False, options=config)
            self.assertIn("6 月 15 日", result.text)
            self.assertLessEqual(len(result.sources), 2)
            trace = result.trace
            self.assertEqual(trace["queries"][0].startswith("请问"), not config.rewrite)
            self.assertEqual(len(trace["queries"]) > 1, config.multi)
            self.assertEqual(trace["ranks"][0]["score"] is not None, config.rerank)
            self.assertGreater(trace["dense"], 0)
            self.assertGreater(trace["sparse"], 0)
            self.assertEqual(len(trace["steps"]), 5)
            self.assertEqual([s["title"] for s in trace["steps"][:2]], ["查询改写", "多询问生成"])
            self.assertIn("已改写" if config.rewrite else "保留原询问", trace["steps"][0]["status"])

    def wait_idle(self, window):
        QTest.qWait(60)
        for _ in range(1200):
            if not window.worker:
                QTest.qWait(120)
                return
            # Let the worker import Chroma on a cold start while Qt processes events.
            self.app.processEvents()
            time.sleep(0.03)
        self.fail("后台任务超时")

    def test_knowledge_base(self):
        from PySide6.QtCore import Qt
        from rag_studio.knowledge_dialog import KnowledgeDialog
        from rag_studio.engine import WorkspaceError

        workspace = Workspace(AppConfig(), self.root / "bases" / "index")
        with patch("rag_studio.engine.SemanticEmbeddings") as model:
            model.return_value.embed_documents.side_effect = lambda texts: [[1., 0.]] * len(texts)
            model.return_value.embed_query.return_value = [1., 0.]
            files = [self.root / f"{i}.txt" for i in range(3)]
            for i, path in enumerate(files):
                path.write_text(f"shared content {i}", encoding="utf-8")
            self.assertEqual(workspace.import_files(files).added, 3)
        win = StudioWindow(workspace)
        self.wait_idle(win)
        dialog = KnowledgeDialog(win)
        dialog.name.setText("项目资料")
        for i in range(2):
            dialog.docs.item(i).setCheckState(Qt.CheckState.Checked)
        dialog.save()
        win.refresh_library(win.entries)
        win.use_base(dialog.key)
        key = win.scope.currentData()
        self.assertTrue(key.startswith("kb:"))

        def search(method):
            return workspace.ask("shared", False, scope=key, options=Options(False, False, False, method=method))

        for method in ("dense", "bm25", "hybrid"):
            answer = search(method)
            self.assertEqual({s.name for s in answer.sources}, {"0.txt", "1.txt"})
            self.assertIn("项目资料", answer.trace["scope"])
        doc = win.entries[1].document_id
        workspace.archive.save_base("项目资料", [doc], key)
        self.assertEqual([s.name for s in search("bm25").sources], ["1.txt"])
        workspace.remove(doc)
        with self.assertRaises(WorkspaceError):
            search("hybrid")
        workspace.archive.delete_base(key)
        with self.assertRaises(WorkspaceError):
            search("dense")
        self.assertEqual(len(workspace.library()), 2)
        win.close()

    def test_base_import(self):
        folder = self.root / "batch"
        nested = folder / "sub"
        nested.mkdir(parents=True)
        first = folder / "intro.txt"
        first.write_text("shared introduction", encoding="utf-8")
        (nested / "notes.MD").write_text("shared notes", encoding="utf-8")
        (nested / "copy.txt").write_bytes(first.read_bytes())
        (nested / "ignored.bin").write_bytes(b"ignored")
        (nested / "empty.txt").touch()
        workspace = Workspace(AppConfig(), self.root / "batch-test" / "index")
        with patch("rag_studio.engine.SemanticEmbeddings") as model:
            model.return_value.embed_documents.side_effect = lambda texts: [[1., 0.]] * len(texts)
            workspace.import_files([first])
        key = workspace.archive.save_base("项目资料", [])
        win = StudioWindow(workspace)
        win.show()
        self.wait_idle(win)
        win.open_library()
        next(b for b in win.library_controls if b.text() == "查看详情").click()
        self.assertEqual(win.pages.currentWidget(), win.knowledge)
        with patch("rag_studio.window.QFileDialog.getOpenFileNames", return_value=([str(first)], "")):
            win.choose_files()
            self.wait_idle(win)
        self.assertEqual(len(win.bases[key].documents), 1)
        with patch("rag_studio.window.QFileDialog.getExistingDirectory", return_value=str(folder)), \
                patch.object(win, "show_notice") as notice:
            win.choose_folder()
            self.wait_idle(win)
            self.assertIn("empty.txt", notice.call_args.args[1])
        self.assertEqual(win.knowledge.rows.count(), 2)
        if os.getenv("SAVE_PREVIEW"):
            win.resize(1040, 710)
            QTest.qWait(100)
            win.grab().save(str(README.parent / "docs/images/knowledge.png"))
        self.assertEqual(len(win.entries), 2)
        win.knowledge.controls[1].click()
        self.assertEqual(len(win.bases[key].documents), 1)
        self.assertEqual(len(workspace.library()), 2)
        win.knowledge.ask.click()
        self.assertEqual(win.scope.currentData(), key)
        win.close()

    def test_window(self):
        workspace = Workspace(AppConfig(), self.root / "readme" / "index")
        win = StudioWindow(workspace)
        win.show()
        self.wait_idle(win)
        if os.getenv("SAVE_PREVIEW"):
            win.grab().save(str(Path(__file__).resolve().parents[1] / "docs/images/home.png"))
        settings = SettingsDialog(win, win.options)
        settings.presets["深度"].click()
        self.assertEqual(settings.options(), Options(True, True, True))
        settings.flags[0].click()
        self.assertEqual(settings.options().preset, "自定义")
        settings.presets["深度"].click()
        settings.show()
        QTest.qWait(120)
        if os.getenv("SAVE_PREVIEW"):
            settings.grab().save(str(Path(__file__).resolve().parents[1] / "docs/images/settings.png"))
        settings.close()
        win.options = Options(True, True, True, k=1) if os.getenv("SAVE_PREVIEW") else settings.options()
        win.strategy.setText(win.options.preset + "检索")
        win.history.save_options(win.options)
        self.assertFalse(win.source_rail.isVisible())
        prompts = [b.text() for b in win.prompt_buttons]
        win.prompt_buttons[0].click()
        self.wait_idle(win)
        chat = win.chat_id
        self.assertIsNotNone(chat)
        self.assertEqual(README.name, "README.md")
        self.assertIn("README.md", win.history.markdown(chat))
        self.assertTrue(win.source_rail.isVisible())
        if os.getenv("SAVE_PREVIEW"):
            images = README.parent / "docs/images"
            self.assertTrue(win.grab().save(str(images / "chat.png")))
            entry = workspace.library()[0]
            self.assertEqual(entry.name, README.name)
            report, chunks = workspace.report(entry.document_id)
            preview = ParseReport(win, entry, report, chunks)
            preview.show()
            QTest.qWait(120)
            self.assertTrue(preview.grab().save(str(images / "parsing.png")))
            preview.findChild(QTabWidget).setCurrentIndex(1)
            preview.list.setCurrentRow(next(i for i, c in enumerate(chunks) if "BM25" in c.text))
            QTest.qWait(120)
            self.assertTrue(preview.grab().save(str(images / "blocks.png")))
            preview.close()
        win.question.setPlainText("如何启用模型问答？")
        win.send()
        self.wait_idle(win)
        self.assertTrue(win.history.turns(chat)[-1].answer.sources)
        third = workspace.ask(prompts[2], False, scope=win.scope.currentData())
        self.assertTrue(any("BM25" in src.text for src in third.sources))
        win.history.edit(chat, "TraceRAG 入门", True)
        self.assertEqual(win.history.search("文件格式")[0]["total"], 2)
        win.close()
        win.history.db.close()
        workspace.remove(workspace.library()[0].document_id)
        win = StudioWindow(workspace)
        win.show()
        self.wait_idle(win)
        self.assertEqual(win.options.preset, "深度")
        win.restore_chat(win.chats.item(0))
        snapshot = win.history.turns(chat)[0].answer.trace
        self.assertEqual(snapshot["preset"], "深度")
        dlg = TraceDialog(win, snapshot)
        if os.getenv("SAVE_PREVIEW"):
            dlg.resize(630, 770)
        dlg.show()
        QTest.qWait(160)
        if os.getenv("SAVE_PREVIEW"):
            dlg.grab().save(str(Path(__file__).resolve().parents[1] / "docs/images/trace.png"))
        dlg.close()
        self.wait_idle(win)
        self.assertGreater(int(win.source_count.text()), 0)
        win.history.delete(chat)
        self.assertFalse(win.history.turns(chat))
        win.close()
        win.history.db.close()
