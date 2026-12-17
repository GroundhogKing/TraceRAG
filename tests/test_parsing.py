import os
import time
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
import pymupdf
from docx import Document
from openpyxl import Workbook
from pptx import Presentation
from pptx.util import Inches
from PIL import Image, ImageDraw, ImageFont
from PySide6.QtWidgets import QApplication, QTabWidget, QWidget
from PySide6.QtTest import QTest
from PySide6.QtGui import QFontDatabase
from rag_studio.parsing import parse
from rag_studio.engine import Workspace, AppConfig, WorkspaceError
from rag_studio.retrieval import Options
from rag_studio.report_dialog import ParseReport
from rag_studio.style import STYLESHEET


class ParsingTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = TemporaryDirectory(ignore_cleanup_errors=True)
        cls.base = Path(cls.tmp.name)
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")
        cls.app.setStyleSheet(STYLESHEET)
        for name in ["msyh.ttc", "msyhbd.ttc"]:
            QFontDatabase.addApplicationFont("C:/Windows/Fonts/" + name)
        cls.image = cls.base / "计划.png"
        pic = Image.new("RGB", (1000, 240), "white")
        font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 50)
        ImageDraw.Draw(pic).text((40, 65), "项目验收日期：六月十五日", "black", font=font)
        pic.save(cls.image)

    def test_documents(self):
        book = Workbook()
        sheet = book.active
        sheet.title = "年度预算"
        sheet.append(["项目","成本"])
        sheet.append(["培训", 5600])
        buf = BytesIO()
        book.save(buf)
        x = parse(buf.getvalue(), ".xlsx")
        self.assertIn("年度预算", x.blocks[0].position)
        self.assertIn("5600", x.blocks[0].text)
        self.assertEqual(parse(b"a,b\nx,1", ".csv").tables, 1)
        html = parse(b"<p>review</p><script>alert(1)</script>", ".html")
        self.assertEqual(html.blocks[0].text, "review")
        doc = Document()
        doc.add_paragraph("会议纪要")
        doc.add_picture(str(self.image))
        buf = BytesIO()
        doc.save(buf)
        self.assertEqual(parse(buf.getvalue(), ".docx").blocks[-1].method, "OCR")
        slides = Presentation()
        slide = slides.slides.add_slide(slides.slide_layouts[5])
        slide.shapes.title.text = "验收安排"
        slide.shapes.add_picture(str(self.image), Inches(1), Inches(2), width=Inches(6))
        buf = BytesIO()
        slides.save(buf)
        deck = parse(buf.getvalue(), ".pptx")
        self.assertEqual(deck.blocks[0].page, 1)
        self.assertTrue(any(b.asset for b in deck.blocks))

    def test_image_import_in_window(self):
        from rag_studio.window import StudioWindow
        from PySide6.QtWidgets import QPushButton
        from PySide6.QtCore import QTimer
        win = StudioWindow(Workspace(AppConfig(), self.base / "gui" / "index"))
        win.show()
        def wait():
            QTest.qWait(80)
            for _ in range(1200):
                if not win.worker:
                    return
                self.app.processEvents()
                time.sleep(0.025)
            self.fail("等待解析超时")
        wait()
        win.open_library()
        win.import_files([self.image])
        wait()
        self.assertEqual(len(win.entries), 1)
        report = next(b for b in win.findChildren(QPushButton) if b.text() == "解析报告")
        visited = []
        def visit():
            dlg = self.app.activeModalWidget()
            if isinstance(dlg, ParseReport):
                visited.append(dlg.info["images"])
                dlg.accept()
            elif dlg is not None:
                dlg.reject()
            else:
                QTimer.singleShot(50, visit)
        QTimer.singleShot(50, visit)
        report.click()
        wait()
        self.assertEqual(visited, [1])
        win.close()
        win.history.db.close()

    def test_vision(self):
        model = Mock()
        model.invoke.return_value = "架构图显示两个服务"
        result = parse(self.image.read_bytes(), ".png", model)
        self.assertEqual([b.method for b in result.blocks], ["OCR", "视觉描述"])
        self.assertTrue(model.invoke.call_args.args[0][0][1][1]["image_url"]["url"].startswith("data:image/jpeg;base64,"))
        self.assertIn("验收", result.blocks[0].text)

    def test_pdf_report(self):
        path = self.base / "山岚计划 · 项目验收资料.pdf"
        with pymupdf.open() as doc:
            page = doc.new_page()
            page.insert_text((45, 70), "Release review / Project checklist")
            page.draw_rect((45,100,405,200))
            page.draw_line((45,150),(405,150))
            page.draw_line((220,100),(220,200))
            page.insert_text((60,130), "Milestone")
            page.insert_text((240,130), "Owner")
            page.insert_text((60,180), "Release")
            page.insert_text((240,180), "Product")
            page = doc.new_page(width=1000,height=240)
            page.insert_image(page.rect, filename=str(self.image))
            doc.save(path)
        w = Workspace(AppConfig(), self.base / "index")
        entries = w.import_files([path])
        self.assertFalse(entries.errors, entries.errors)
        entry = entries.entries[0]
        doc = entry.document_id
        w = Workspace(AppConfig(), self.base / "index")
        report, chunks = w.report(doc)
        self.assertEqual(report["pages"], 2)
        self.assertEqual(report["tables"], 1)
        self.assertTrue(any(c.method == "OCR" and c.page == 2 for c in chunks))
        self.assertTrue(w.archive.asset(doc, 1))
        answer = w.ask("验收日期", False, options=Options(False, False, False))
        self.assertTrue(any(s.page == 2 and s.asset for s in answer.sources))
        parent = QWidget()
        parent.workspace = w
        dlg = ParseReport(parent, entry, report, chunks)
        dlg.show()
        QTest.qWait(150)
        dlg.findChild(QTabWidget).setCurrentIndex(1)
        dlg.filter("OCR")
        QTest.qWait(120)
        self.assertIn("验收", dlg.body.toPlainText())
        dlg.close()
        parent.close()
        w.reparse(doc)
        with patch.object(w.archive, "save", side_effect=OSError):
            with self.assertRaises(WorkspaceError):
                w.reparse(doc)
        self.assertEqual(w.report(doc)[1], chunks)
        w.remove(doc)
        self.assertIsNone(w.archive.get(doc))
        self.assertIsNone(w.archive.asset(doc, 1))

