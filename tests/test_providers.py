from pathlib import Path
import json
import os
import unittest
from unittest.mock import patch

import httpx

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtCore import QThreadPool
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from rag_studio.llm import AppConfig, PROVIDERS, WorkspaceError
from rag_studio.provider_dialog import ProviderDialog
from rag_studio.window import Worker
from rag_studio.style import STYLESHEET


class ProviderTests(unittest.TestCase):
    def test_chat_payloads(self):
        for code, preset in PROVIDERS.items():
            with self.subTest(code=code):
                from unittest.mock import Mock
                send = Mock()
                url = preset.url.replace("{WorkspaceId}", "test") or "https://example.com/v1"
                cfg = AppConfig("fake-" + code, preset.model or "example", code, url)
                send.return_value = httpx.Response(200, request=httpx.Request("POST", url), json={
                    "id": "test", "object": "chat.completion", "created": 1, "model": cfg.model,
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": "OK"},
                                 "finish_reason": "stop"}]})
                self.assertEqual(cfg.invoke([("human", "ping")], transport=httpx.MockTransport(send)), "OK")
                request = send.call_args.args[0]
                self.assertEqual(str(request.url), url + "/chat/completions")
                self.assertEqual(request.headers["authorization"], "Bearer fake-" + code)
                self.assertEqual(json.loads(request.content)["model"], cfg.model)

    def test_dashscope_default(self):
        cfg = AppConfig("test", "qwen-plus", "dashscope")
        cfg.validate()
        self.assertEqual(cfg.url, "https://dashscope.aliyuncs.com/compatible-mode/v1")

    def test_project_dashscope_profile(self):
        with patch("rag_studio.llm.dotenv_values", return_value={"DASHSCOPE_API_KEY": "project"}), patch.dict(
                os.environ, {"DASHSCOPE_API_KEY": "system", "DASHSCOPE_BASE_URL": "https://example.com"}):
            cfg = AppConfig.load("dashscope")
            self.assertEqual(cfg.api_key, "project")
            self.assertEqual(cfg.url, "https://dashscope.aliyuncs.com/compatible-mode/v1")

    def test_validation(self):
        for url in ["http://example.com", "https://user:pw@example.com", "https://example.com/v1/chat/completions",
                    "https://example.com/?key=bad", "https://{WorkspaceId}.example.com"]:
            with self.assertRaises(WorkspaceError):
                AppConfig("secret", "test", "custom", url).validate()
        AppConfig("", "test", "ollama").validate()
        with self.assertRaises(WorkspaceError):
            AppConfig("", "test", "custom", "https://example.com").validate()

    def test_profiles(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "secret1", "DEEPSEEK_API_KEY": "secret2",
                                     "TRACERAG_PROVIDER": "deepseek", "DEEPSEEK_MODEL": "my-model"}):
            self.assertEqual(AppConfig.load().api_key, "secret2")
            self.assertEqual(AppConfig.load().model, "my-model")
            self.assertEqual(AppConfig.load("openai").api_key, "secret1")
            self.assertNotIn("secret2", repr(AppConfig.load()))

    def test_dialog(self):
        app = QApplication.instance() or QApplication([])
        app.setStyle("Fusion")
        app.setStyleSheet(STYLESHEET)
        from PySide6.QtGui import QFontDatabase
        for font in ("msyh.ttc", "msyhbd.ttc"):
            QFontDatabase.addApplicationFont("C:/Windows/Fonts/" + font)
        parent = QWidget()
        parent.pool = QThreadPool(parent)
        profiles = {"openai": AppConfig("one"), "deepseek": AppConfig("two", "deepseek-flash", "deepseek")}
        dlg = ProviderDialog(parent, profiles, "openai", Worker)
        dlg.show()
        dlg.key.setText("temporary")
        dlg.provider.setCurrentIndex(dlg.provider.findData("deepseek"))
        self.assertEqual(dlg.config().api_key, "two")
        self.assertFalse(dlg.key.text())
        QTest.qWait(90)
        if os.getenv("SAVE_PROVIDER_PREVIEW"):
            dlg.grab().save(str(Path(__file__).resolve().parents[1] / "docs/images/providers.png"))
        dlg.url.setText("https://example.com/v1")
        self.assertFalse(dlg.config().api_key)
        self.assertFalse(dlg.apply.isEnabled())
        dlg.key.setText("third")
        with patch.object(AppConfig, "invoke", return_value="OK") as call:
            dlg.test.click()
            for _ in range(100):
                QTest.qWait(15)
                if dlg.worker is None:
                    break
            self.assertIn("连接成功", dlg.status.text())
            call.assert_called_once_with([("human", "请只回复 OK")], timeout=20)
        dlg.close()
        parent.close()

