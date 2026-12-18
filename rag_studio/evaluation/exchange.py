"""Versioned JSON and Excel exchange. Import always creates a separate dataset."""
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZipFile, BadZipFile

from .storage import QUESTION, EVIDENCE, LEGACY_QUESTION, legacy_category, CATEGORIES

HEADERS = {
    "数据集": ("version", "name"),
    "问题": QUESTION,
    "证据": ("question_id", *EVIDENCE),
}


def write_excel(path, data):
    from openpyxl import Workbook
    from openpyxl.worksheet.datavalidation import DataValidation
    from openpyxl.cell import Cell
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    book = Workbook()
    book.remove(book.active)

    def append(sheet, values):
        cells = []
        for value in values:
            cell = Cell(sheet, value=value)
            if isinstance(value, str):
                cell.data_type = "s"  # Keep leading '=' literal.
            cells.append(cell)
        sheet.append(cells)

    for name, keys in HEADERS.items():
        sheet = book.create_sheet(name)
        append(sheet, keys)
        sheet.freeze_panes = "A2"
        for i, cell in enumerate(sheet[1], 1):
            cell.fill = PatternFill("solid", fgColor="5847BD")
            cell.font = Font(bold=True, color="FFFFFF")
            sheet.column_dimensions[get_column_letter(i)].width = (
                46 if cell.value in ("question", "text") else 22)
    append(book["数据集"], (data["version"], data["name"]))
    for q in data["questions"]:
        append(book["问题"], (q[k] for k in QUESTION))
        for e in q["evidence"]:
            append(book["证据"], (q["id"], *(e[k] for k in EVIDENCE)))
    choices = DataValidation(type="list", formula1='"' + ",".join(CATEGORIES) + '"',
                             allow_blank=True, showErrorMessage=True)
    choices.error = "请从下拉列表选择问题类型。"
    book["问题"].add_data_validation(choices)
    choices.add("C2:C1048576")
    book.save(path)


def read_excel(path):
    from openpyxl import load_workbook

    with ZipFile(path) as archive:
        if sum(entry.file_size for entry in archive.infolist()) > 80 * 1024**2:
            raise ValueError("工作簿解压后超过 80 MB")
    book = load_workbook(path, read_only=True, keep_links=False)

    def rows(name, columns=None):
        columns = columns or HEADERS[name]
        sheet = book[name]
        sheet.reset_dimensions()
        iterator = sheet.iter_rows()
        if tuple(c.value for c in next(iterator, ())) != columns:
            raise ValueError(f"「{name}」表头与模板不一致")
        for i, cells in enumerate(iterator, 2):
            if all(c.value is None for c in cells):
                continue
            if len(cells) > len(columns) or any(c.data_type in ("f", "e") for c in cells):
                raise ValueError(f"「{name}」第 {i} 行含多余列、公式或错误值")
            values = {k: c.value for k, c in zip(columns, cells) if c.value is not None}
            for key in ("id", "question_id"):
                if type(values.get(key)) is int:
                    values[key] = str(values[key])
            yield values

    try:
        metadata = list(rows("数据集"))
        if len(metadata) != 1:
            raise ValueError("数据集表应有一行记录")
        questions = {}
        for q in rows("问题", LEGACY_QUESTION if metadata[0].get("version") == 1 else QUESTION):
            if not q.get("id") or q["id"] in questions:
                raise ValueError("问题 ID 缺失或重复")
            questions[q["id"]] = {**q, "evidence": []}
        for e in rows("证据"):
            qid = e.pop("question_id", None)
            if qid not in questions:
                raise ValueError("证据关联的问题 ID 不存在")
            questions[qid]["evidence"].append(e)
        return {**metadata[0], "questions": list(questions.values())}
    finally:
        book.close()


def export_dataset(store, key, path):
    write_dataset(store.snapshot(key), path)


def write_dataset(data, path):
    path = Path(path)
    with NamedTemporaryFile(dir=path.parent, delete=False, suffix=path.suffix) as tmp:
        target = Path(tmp.name)
    try:
        if path.suffix.lower() == ".json":
            target.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        elif path.suffix.lower() == ".xlsx":
            write_excel(target, data)
        else:
            raise ValueError("请选择 .json 或 .xlsx")
        target.replace(path)
    finally:
        target.unlink(missing_ok=True)


def import_dataset(store, path):
    path = Path(path)
    if path.stat().st_size > 20 * 1024**2:
        raise ValueError("导入文件超过 20 MB")
    try:
        if path.suffix.lower() == ".xlsx":
            data = read_excel(path)
        elif path.suffix.lower() == ".json":
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        else:
            raise ValueError("请选择 .json 或 .xlsx")
    except (BadZipFile, KeyError, json.JSONDecodeError, UnicodeError) as exc:
        raise ValueError("无法读取文件，请对照导出模板检查格式和工作表") from exc
    if (not isinstance(data, dict) or data.get("version") not in (1, 2)
            or not isinstance(data.get("questions"), list)):
        raise ValueError("需要版本 1 或 2 的 TraceRAG 数据集，请先导出模板")
    if data["version"] == 1:
        for q in data["questions"]:
            if isinstance(q, dict):
                for key in ("reference_answer", "difficulty", "tags"):
                    q.pop(key, None)
                q["category"] = legacy_category(q.get("category"))
    return store.create(data.get("name"), data["questions"], imported=True)
