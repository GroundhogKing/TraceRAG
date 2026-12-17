import os
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtWidgets import QApplication, QMessageBox
from PySide6.QtGui import QFontDatabase
from PySide6.QtTest import QTest
from rag_studio.engine import AppConfig, Workspace
from rag_studio.prompts import Template, PromptLibrary
from rag_studio.prompt_dialog import PromptDialog
from rag_studio.inspector import TraceDialog
from rag_studio.history import History
from rag_studio.style import STYLESHEET


class PromptTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.history = History(self.path / "history.sqlite3")
        self.addCleanup(self.history.db.close)
        self.library = PromptLibrary(self.history.db)
        self.app = QApplication.instance() or QApplication([])
        self.app.setStyle("Fusion")
        self.app.setStyleSheet(STYLESHEET)

    def test_manager(self):
        for name in ["msyh.ttc", "msyhbd.ttc"]:
            QFontDatabase.addApplicationFont("C:/Windows/Fonts/" + name)
        d = PromptDialog(None, self.library)
        d.show()
        self.assertIsNone(self.library.current)
        self.assertEqual(d.listing.count(), 0)
        QTest.qWait(80)
        if os.getenv("SAVE_PREVIEW"):
            d.grab().save(str(Path(__file__).resolve().parents[1] / "docs/images/prompts.png"))
        d.name.setText("测试模板")
        d.body.setPlainText("使用 JSON {x} 格式")
        d.buttons["strict"].click()
        d.commit()
        saved = PromptLibrary(self.history.db)
        self.assertEqual(saved.current, Template("测试模板", "使用 JSON {x} 格式", "strict"))
        d = PromptDialog(None, saved)
        d.create(True)
        d.commit(False)
        saved = PromptLibrary(self.history.db)
        self.assertIsNone(saved.current)
        self.assertEqual(len(saved.items), 2)
        d = PromptDialog(None, saved)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            d.delete_template()
            d.delete_template()
        d.commit()
        self.assertEqual(PromptLibrary(self.history.db).items, {})
        d = PromptDialog(None, saved)
        d.create(False)
        d.reject()
        self.assertEqual(saved.items, {})
        with self.assertRaises(ValueError):
            saved.save(dict(a=Template("重复", "一"), bad=Template("重复", "二")), "bad")

    def test_legacy_edit(self):
        self.library.save({"general": Template("我的模板", "分点回答")}, "general")
        saved = PromptLibrary(self.history.db)
        self.assertEqual(list(saved.items), ["general"])
        self.assertEqual(saved.current.body, "分点回答")

    def test_without_template(self):
        w = Workspace(AppConfig("test"), self.path / "idx")
        with patch("rag_studio.engine.retrieve", return_value=([], {"steps":[]}, 0, 0)), patch.object(
                AppConfig, "invoke", return_value="好的") as invoke:
            answer = w.ask("问题", True)
            self.assertEqual(answer.trace["prompt"]["name"], "未使用模板")
            self.assertEqual(invoke.call_args.args[0][-1], ("human", "问题"))
            self.assertIn("根据自身知识直接回答", invoke.call_args.args[0][0][1])

    def test_free_no_retrieval_and_snapshot(self):
        w = Workspace(AppConfig("test"), self.path / "idx")
        template = Template("短回答", "不超过三句", "free")
        with patch("rag_studio.engine.retrieve", side_effect=AssertionError), patch.object(
                AppConfig, "invoke", return_value="好的") as invoke:
            answer = w.ask("问题", True, template=template)
            self.assertIn("不超过三句", invoke.call_args.args[0][0][1])
            self.assertEqual(invoke.call_args.args[0][-1], ("human", "问题"))
            self.assertEqual(invoke.call_count, 1)
        chat = self.history.append(None, "问题", answer, "test", None)
        snapshot = self.history.turns(chat)[0].answer.trace
        self.assertEqual(snapshot["prompt"]["system"], template.system(False))
        dlg = TraceDialog(None, snapshot)
        dlg.close()

    def test_strict_without_context(self):
        w = Workspace(AppConfig("test"), self.path / "idx")
        with patch("rag_studio.engine.retrieve", return_value=([], {"steps":[]}, 0, 0)), patch.object(
                AppConfig, "invoke", return_value="缺少材料") as invoke:
            answer = w.ask("问题", True, template=Template("测试", "简短回答", "strict"))
            self.assertTrue(answer.generated)
            self.assertIn("证据不足", invoke.call_args.args[0][0][1])

