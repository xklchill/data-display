"""Deterministic local parsers for JSON, JSONL, CSV, TSV, and Excel.

No network access and no language models.
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from datetime import date, datetime
from io import BytesIO, StringIO
from pathlib import Path

from openpyxl import load_workbook

from app.config import MAX_ROWS


class ParseError(ValueError):
    """User-facing parse failure. Message is Simplified Chinese."""


@dataclass
class Parsed:
    format_label: str
    records: list[dict]
    sheets: list[str] | None
    active_sheet: str | None
    note: str
    warnings: list[str] = field(default_factory=list)


EXT_FORMAT = {
    ".json": "JSON",
    ".jsonl": "JSONL",
    ".ndjson": "JSONL",
    ".csv": "CSV",
    ".tsv": "TSV",
    ".xlsx": "Excel",
}


def parse_bytes(filename: str, data: bytes, sheet: str | None = None) -> Parsed:
    if not data:
        raise ParseError("文件是空的")
    fmt = detect_format(filename, data)
    if fmt == "JSON":
        records, note, warnings = parse_json(decode_text(data))
        return Parsed(fmt, records, None, None, note, warnings)
    if fmt == "JSONL":
        records, note, warnings = parse_jsonl(decode_text(data))
        return Parsed(fmt, records, None, None, note, warnings)
    if fmt == "CSV":
        records, note, warnings = parse_delimited(decode_text(data), ",")
        return Parsed(fmt, records, None, None, note, warnings)
    if fmt == "TSV":
        records, note, warnings = parse_delimited(decode_text(data), "\t")
        return Parsed(fmt, records, None, None, note, warnings)
    records, sheets, active, note, warnings = parse_xlsx(data, sheet)
    return Parsed("Excel", records, sheets, active, note, warnings)


def detect_format(filename: str, data: bytes) -> str:
    ext = Path(filename or "").suffix.lower()
    if ext == ".xls":
        raise ParseError("暂不支持旧版 .xls，请在 Excel 中另存为 .xlsx。")
    if ext in EXT_FORMAT:
        return EXT_FORMAT[ext]
    if data[:2] == b"PK":
        return "Excel"
    text = decode_text(data[:8192] if len(data) > 8192 else data)
    lines = [ln for ln in text.splitlines() if ln.strip()]
    sample = text.lstrip()
    if len(lines) >= 2 and lines[0].lstrip()[:1] == "{":
        try:
            json.loads(lines[0])
            return "JSONL"
        except json.JSONDecodeError:
            pass
    if sample[:1] in "{[":
        return "JSON"
    if lines and "\t" in lines[0]:
        return "TSV"
    if lines and "," in lines[0]:
        return "CSV"
    raise ParseError("无法识别文件格式。请使用 .json / .jsonl / .ndjson / .csv / .tsv / .xlsx。")


def decode_text(data: bytes) -> str:
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError as exc:
            raise ParseError("无法识别编码，请另存为 UTF-8 或 GB18030。") from exc
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ParseError("无法识别编码，请另存为 UTF-8 或 GB18030。")


def parse_json(text: str) -> tuple[list[dict], str, list[str]]:
    if not text.strip():
        raise ParseError("文件是空的")
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as exc:
        if "Extra data" in (exc.msg or ""):
            raise ParseError("这个 .json 文件里有多段 JSON。若是一行一条，请改为 .jsonl 后再上传。") from exc
        raise ParseError(f"JSON 解析失败：{exc.msg}（第 {exc.lineno} 行）") from exc
    warnings: list[str] = []
    if isinstance(obj, list):
        if not obj:
            raise ParseError("JSON 数组是空的")
        if all(isinstance(item, dict) for item in obj):
            records = obj
            note = "识别为对象数组，每条对象是一条记录。"
        elif all(_is_scalar_row(item) for item in obj):
            records = matrix_to_records(obj)
            note = "识别为二维数组，已用首行作为表头。"
        else:
            records = [coerce_record(item) for item in obj]
            note = "识别为数组，非对象元素已放入 value 字段。"
    elif isinstance(obj, dict):
        records = [obj]
        note = "识别为单条 JSON 对象。"
    else:
        records = [{"value": obj}]
        note = "识别为单个值。"
    records, extra = _cap_rows(records)
    warnings.extend(extra)
    return records, note, warnings


def parse_jsonl(text: str) -> tuple[list[dict], str, list[str]]:
    if not text.strip():
        raise ParseError("文件是空的")
    records: list[dict] = []
    warnings: list[str] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ParseError(f"第 {lineno} 行不是合法 JSON：{exc.msg}") from exc
        records.append(coerce_record(obj))
        if len(records) >= MAX_ROWS:
            warnings.append(f"仅分析前 {MAX_ROWS} 行，其余已跳过。")
            break
    if not records:
        raise ParseError("没有解析到任何记录")
    return records, "按行解析，一行一条记录。", warnings


def parse_delimited(text: str, delimiter: str) -> tuple[list[dict], str, list[str]]:
    if not text.strip():
        raise ParseError("文件是空的")
    reader = csv.reader(StringIO(text), delimiter=delimiter)
    try:
        rows = list(reader)
    except csv.Error as exc:
        raise ParseError(f"表格解析失败：{exc}") from exc
    while rows and not any(cell.strip() for cell in rows[-1]):
        rows.pop()
    if not rows:
        raise ParseError("文件是空的")
    header = _dedupe_headers(rows[0])
    records: list[dict] = []
    for line in rows[1:]:
        if not any(cell.strip() for cell in line):
            continue
        record = {}
        for index, name in enumerate(header):
            record[name] = line[index] if index < len(line) else ""
        records.append(record)
    records, warnings = _cap_rows(records)
    if delimiter == ",":
        note = "首行作为表头，逗号分隔。"
    else:
        note = "首行作为表头，制表符分隔。"
    if not records:
        note += " 没有数据行。"
    return records, note, warnings


def parse_xlsx(data: bytes, sheet: str | None) -> tuple[list[dict], list[str], str, str, list[str]]:
    try:
        workbook = load_workbook(BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:  # openpyxl raises several zip/XML errors
        raise ParseError("无法读取 Excel 文件。请确认它是 .xlsx，而不是加密或损坏的文件。") from exc
    try:
        sheets = list(workbook.sheetnames)
        if not sheets:
            raise ParseError("工作簿里没有工作表")
        if sheet is None:
            active = sheets[0]
        elif sheet in sheets:
            active = sheet
        else:
            names = "、".join(sheets)
            raise ParseError(f"没有名为「{sheet}」的工作表。可选：{names}")
        worksheet = workbook[active]
        grid = []
        for row in worksheet.iter_rows(values_only=True):
            grid.append([_excel_cell(value) for value in row])
    finally:
        workbook.close()
    while grid and not any(cell != "" and cell is not None for cell in grid[-1]):
        grid.pop()
    if not grid:
        raise ParseError(f"工作表「{active}」是空的")
    header = _dedupe_headers(["" if cell is None else str(cell) for cell in grid[0]])
    records: list[dict] = []
    for line in grid[1:]:
        if not any(cell != "" and cell is not None for cell in line):
            continue
        record = {}
        for index, name in enumerate(header):
            record[name] = line[index] if index < len(line) else ""
        records.append(record)
    records, warnings = _cap_rows(records)
    if len(sheets) > 1:
        note = f"当前工作表「{active}」。该文件有 {len(sheets)} 个工作表，可在详情中切换。"
    else:
        note = f"当前工作表「{active}」。"
    if not records:
        note += " 没有数据行。"
    return records, sheets, active, note, warnings


def matrix_to_records(rows: list) -> list[dict]:
    if len(rows) >= 2 and all(isinstance(cell, str) for cell in rows[0]):
        header = _dedupe_headers([str(cell).strip() for cell in rows[0]])
        body = rows[1:]
    else:
        width = max((len(row) for row in rows), default=0)
        header = [f"列{i + 1}" for i in range(width)]
        body = rows
    records = []
    for row in body:
        record = {}
        for index, name in enumerate(header):
            record[name] = row[index] if index < len(row) else None
        records.append(record)
    return records


def coerce_record(obj) -> dict:
    if isinstance(obj, dict):
        return obj
    return {"value": obj}


def _cap_rows(records: list[dict]) -> tuple[list[dict], list[str]]:
    if len(records) > MAX_ROWS:
        return records[:MAX_ROWS], [f"仅分析前 {MAX_ROWS} 行，其余已跳过。"]
    return records, []


def _dedupe_headers(header: list) -> list[str]:
    seen: dict[str, int] = {}
    names: list[str] = []
    for index, raw in enumerate(header):
        name = str(raw).strip() if raw is not None else ""
        if not name:
            name = f"列{index + 1}"
        count = seen.get(name, 0) + 1
        seen[name] = count
        names.append(name if count == 1 else f"{name}_{count}")
    if not names:
        raise ParseError("缺少表头")
    return names


def _is_scalar_row(value) -> bool:
    return isinstance(value, list) and all(_is_scalar(cell) for cell in value)


def _is_scalar(value) -> bool:
    return value is None or isinstance(value, (str, int, float, bool))


def _excel_cell(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return value
    if isinstance(value, datetime):
        return value.isoformat(sep=" ", timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer() and abs(value) < 10**15:
        return int(value)
    if isinstance(value, str):
        return value
    return value
