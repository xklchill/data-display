"""Heuristic schema, roles, and distributions. Fully local; no model calls."""

from __future__ import annotations

import csv
import json
import math
import re
from collections import Counter
from io import StringIO

from app.config import LABEL_CAP, MAX_FIELDS, PREVIEW_COLS, PREVIEW_ROWS


class _Missing:
    def __repr__(self) -> str:
        return "MISSING"


MISSING = _Missing()

HEADER_KEYS = ("header", "headers", "columns", "cols", "column_names")
ROW_KEYS = ("rows", "data", "records", "cells", "values")
TABLE_EXTRA = {
    "caption",
    "name",
    "title",
    "id",
    "page_title",
    "section_title",
    "table_name",
    "uid",
    "page",
    "section",
    "types",
    "name",
}
DATE_RE = re.compile(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}(?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?$")
INT_RE = re.compile(r"-?\d+$")
FLOAT_RE = re.compile(r"-?(?:\d+\.\d+|\d+\.|\.\d+)(?:[eE][+-]?\d+)?$")
THOUSANDS_RE = re.compile(r"-?\d{1,3}(?:,\d{3})+(?:\.\d+)?$")
ID_RE = re.compile(r"(^id$|_id$|^uuid$|^qid$|^pk$)", re.I)
BOOL_TRUE = {"true", "yes", "y", "是"}
BOOL_FALSE = {"false", "no", "n", "否"}


def analyze(records: list[dict]) -> dict:
    if not records:
        return {
            "fields": [],
            "type_parts": [],
            "tree": {"name": "单条记录", "type": "object", "children": []},
            "default_cat": None,
            "default_num": None,
            "record_labels": [],
            "label_truncated": False,
            "has_nested_table": False,
            "field_capped": False,
        }
    paths, table_paths, capped = _discover(records)
    columns = {path: [_extract(record if isinstance(record, dict) else {"value": record}, path) for record in records] for path in paths}
    fields = []
    for path in paths:
        fields.append(_summarize(path, columns[path], path in table_paths, len(records)))
    labels = []
    for index, record in enumerate(records[:LABEL_CAP]):
        labels.append({"index": index, "label": _record_label(record if isinstance(record, dict) else {"value": record}, index)})
    has_nested = any(field["type"] == "nested_table" for field in fields)
    if not has_nested:
        for record in records[:40]:
            if isinstance(record, dict) and _extract_tables(record):
                has_nested = True
                break
    return {
        "fields": fields,
        "type_parts": _type_parts(fields),
        "tree": _build_tree(fields),
        "default_cat": _pick_default(fields, "categorical", ("enum", "bool", "string", "date")),
        "default_num": _pick_default(fields, "numeric", ("float", "int", "nested_table")),
        "record_labels": labels,
        "label_truncated": len(records) > LABEL_CAP,
        "has_nested_table": has_nested,
        "field_capped": capped,
    }


def record_view(record: dict, index: int, total: int, format_label: str, active_sheet: str | None) -> dict:
    if not isinstance(record, dict):
        record = {"value": record}
    props = []
    items = list(record.items())
    shown = items[:40]
    for key, value in shown:
        props.append({"label": str(key), "value": _preview_value(value, str(key))})
    if len(items) > len(shown):
        props.append({"label": "…", "value": f"其余 {len(items) - len(shown)} 个字段见下方原始片段"})
    raw, truncated = _raw_snippet(record, format_label, active_sheet)
    return {
        "index": index,
        "total": total,
        "position_label": f"第 {index + 1} 条 / 共 {total} 条",
        "label": _record_label(record, index),
        "props": props,
        "raw": raw,
        "raw_truncated": truncated,
        "nested_tables": _extract_tables(record),
    }


def _export_format(analysis: dict) -> dict | None:
    fmt = analysis.get("record_format")
    if not fmt:
        return None
    return {
        "root_label": fmt.get("root_label"),
        "note": fmt.get("note"),
        "format_text": fmt.get("format_text"),
        "format_template": fmt.get("format_template"),
        "usage": fmt.get("usage"),
    }


def export_payload(file_meta: dict, analysis: dict) -> dict:
    return {
        "product": "数据探查",
        "engine": "local-rules",
        "llm": False,
        "note": "本地自动解析，不调用大模型。",
        "file": file_meta,
        "fields": [
            {
                "path": field["path"],
                "type": field["type"],
                "role": field["role"],
                "null_rate": field["null_rate"],
                "null_rate_label": field["null_rate_label"],
                "unique": field["unique"],
                "unique_label": field["unique_label"],
                "example": field["example"],
                "distribution": {
                    "kind": field["dist_kind"],
                    "title": field["dist_title"],
                    "bars": field["bars"],
                },
            }
            for field in analysis["fields"]
        ],
        "type_parts": analysis["type_parts"],
        "record_format": _export_format(analysis),
    }


def to_markdown(file_meta: dict, analysis: dict) -> str:
    lines = [
        "# 数据探查 · Schema 摘要",
        "",
        "- 说明：本地自动解析，不调用大模型。",
        f"- 文件：{_md(file_meta.get('filename', ''))}",
        f"- 格式：{_md(file_meta.get('format', ''))}",
        f"- 样本量：{file_meta.get('row_count', 0)} 条",
    ]
    if file_meta.get("active_sheet"):
        lines.append(f"- 工作表：{_md(file_meta['active_sheet'])}")
    if file_meta.get("note"):
        lines.append(f"- 解析说明：{_md(file_meta['note'])}")
    fmt = analysis.get("record_format")
    if fmt and fmt.get("format_text"):
        lines.extend(["", "## 单条数据格式", "", fmt.get("root_label", ""), "", "```json", fmt["format_text"], "```"])
        if fmt.get("usage"):
            lines.extend(["", "读取方式（Python）：", "", "```python", *fmt["usage"], "```"])
    lines.extend(["", "## 字段", "", "| 路径 | 类型 | 角色 | 缺失率 | 唯一值 | 示例 |", "| --- | --- | --- | --- | --- | --- |"])
    for field in analysis["fields"]:
        lines.append(
            "| {path} | {typ} | {role} | {nulls} | {uniq} | {example} |".format(
                path=_md(field["path"]),
                typ=_md(field["type"]),
                role=_md(field["role"]),
                nulls=_md(field["null_rate_label"]),
                uniq=_md(field["unique_label"]),
                example=_md(field["example"]),
            )
        )
    interesting = [
        field
        for field in analysis["fields"]
        if field["bars"] and field["type"] in {"enum", "bool", "int", "float", "nested_table", "date", "string"}
    ]
    if interesting:
        lines.extend(["", "## 分布"])
        for field in interesting:
            if field["type"] == "string" and field["dist_kind"] != "categorical":
                continue
            lines.extend(["", f"### {_md(field['dist_title'])}"])
            for bar in field["bars"][:8]:
                lines.append(f"- {_md(bar['label'])}：{bar['display']}")
    lines.append("")
    return "\n".join(lines)


def _discover(records: list[dict]) -> tuple[list[tuple[str, ...]], set[tuple[str, ...]], bool]:
    paths: list[tuple[str, ...]] = []
    seen: set[tuple[str, ...]] = set()
    table_paths: set[tuple[str, ...]] = set()
    capped = False

    def add(path: tuple[str, ...]) -> None:
        nonlocal capped
        if path in seen:
            return
        if len(paths) >= MAX_FIELDS:
            capped = True
            return
        seen.add(path)
        paths.append(path)

    def walk(obj, prefix: tuple[str, ...], depth: int) -> None:
        if not isinstance(obj, dict):
            add(prefix or ("value",))
            return
        if prefix and _is_table_object(obj):
            add(prefix)
            table_paths.add(prefix)
            header_key, row_key = _header_row_keys(obj)
            if header_key:
                add(prefix + (header_key,))
            if row_key:
                add(prefix + (row_key,))
            return
        if prefix and (depth > 6 or (len(obj) > 50 and prefix)):
            add(prefix)
            return
        if not obj and prefix:
            add(prefix)
            return
        for key, value in obj.items():
            name = key if isinstance(key, str) else str(key)
            path = prefix + (name,)
            if _is_table_object(value):
                add(path)
                table_paths.add(path)
                header_key, row_key = _header_row_keys(value)
                if header_key:
                    add(path + (header_key,))
                if row_key:
                    add(path + (row_key,))
            elif _is_table_array(value, name):
                add(path)
                table_paths.add(path)
            elif isinstance(value, dict):
                walk(value, path, depth + 1)
            else:
                add(path)

    for record in records:
        walk(record if isinstance(record, dict) else {"value": record}, (), 0)
        if capped:
            break
    return paths, table_paths, capped


def _summarize(path: tuple[str, ...], values: list, is_table: bool, total: int) -> dict:
    missing = sum(1 for value in values if _is_missing(value))
    present = [value for value in values if not _is_missing(value)]
    if is_table:
        kind = "nested_table"
    else:
        typed = [value for value in present if not (isinstance(value, (list, dict)) and len(value) == 0)]
        kinds = [_value_kind(value) for value in (typed or present)]
        kind = _refine_type(path, typed or present, _majority(kinds))
    unique = None
    if kind not in {"nested_table", "object"} and "[]" not in kind and kind != "array":
        unique = len({_norm_key(value) for value in present})
    example = "—"
    for value in present:
        example = _format_example(kind, value, path[-1] if path else "")
        break
    avg_len = 0.0
    text_values = [value.strip() for value in present if isinstance(value, str)]
    if text_values:
        avg_len = sum(len(value) for value in text_values) / len(text_values)
    role = _guess_role(path, kind, avg_len)
    dist_kind, dist_title, bars = _distribution(path, kind, values, missing)
    shown = ".".join(part.replace("\n", " ").replace("\r", "") for part in path) or "value"
    return {
        "path": shown,
        "type": kind,
        "role": role,
        "null_rate": round(missing / total, 4) if total else 0,
        "null_rate_label": _format_pct(missing / total if total else 0),
        "unique": unique,
        "unique_label": _unique_label(unique, total, kind),
        "example": example,
        "dist_kind": dist_kind,
        "dist_title": dist_title,
        "bars": bars,
    }


def _distribution(path, kind: str, values: list, missing: int) -> tuple[str, str, list[dict]]:
    shown = ".".join(path) if path else "value"
    leaf = path[-1].lower() if path else ""
    if kind == "nested_table":
        counts = [_row_count(value, leaf) for value in values if not _is_missing(value)]
        bars = _bars(_row_count_bins(counts), missing)
        return "numeric", f"{shown} 行数分布", bars
    if ID_RE.search(leaf) and kind in {"string", "int"}:
        return "empty", f"{shown} 分布", []
    if kind in {"int", "float"}:
        nums = []
        for value in values:
            if _is_missing(value):
                continue
            try:
                nums.append(float(str(value).replace(",", "")))
            except ValueError:
                continue
        distinct = {_norm_key(value) for value in values if not _is_missing(value)}
        if len(distinct) <= 6:
            keys = [_norm_key(value) for value in values if not _is_missing(value)]
            bars = _bars(_sorted_counts(keys), missing, numeric_order=True)
            return "categorical", f"{shown} 分布", bars
        bars = _bars(_numeric_bins(nums), missing)
        return "numeric", f"{shown} 分布", bars
    if kind in {"enum", "bool", "string", "date", "mixed"}:
        keys = [_norm_key(value) for value in values if not _is_missing(value)]
        if kind == "string" and (not keys or len(set(keys)) > 16):
            top = Counter(keys).most_common(8)
            if not top:
                return "empty", f"{shown} 分布", _bars([], missing)
            bars = _bars(top, missing)
            return "categorical", f"{shown} 高频取值", bars
        bars = _bars(_sorted_counts(keys), missing, numeric_order=False)
        return "categorical", f"{shown} 分布", bars
    return "empty", f"{shown} 分布", []


def _sorted_counts(keys: list[str]) -> list[tuple[str, int]]:
    counts = Counter(keys)
    return sorted(counts.items(), key=lambda item: (-item[1], str(item[0])))


def _bars(pairs: list[tuple[str, int]], missing: int, numeric_order: bool = False) -> list[dict]:
    items = list(pairs)
    if numeric_order:
        def sort_key(item):
            try:
                return (0, float(item[0]))
            except ValueError:
                return (1, item[0])
        items = sorted(items, key=sort_key)
    bars_in = items
    if not numeric_order and len(items) > 8:
        head = items[:7]
        rest = sum(count for _, count in items[7:])
        bars_in = head + [("（其他）", rest)]
    result = [{"label": label, "value": count, "display": str(count)} for label, count in bars_in if count or numeric_order]
    if missing:
        result.append({"label": "（缺失）", "value": missing, "display": str(missing)})
    return result


def _numeric_bins(nums: list[float]) -> list[tuple[str, int]]:
    if not nums:
        return []
    lo, hi = min(nums), max(nums)
    if lo == hi:
        return [(_format_num(lo), len(nums))]
    formatted = {_format_num(number) for number in nums}
    if len(formatted) <= 8:
        counts = Counter(_format_num(number) for number in nums)
        keys = sorted(counts, key=lambda item: float(item))
        return [(key, counts[key]) for key in keys]
    bins = 4
    step = (hi - lo) / bins
    counts = [0] * bins
    edges = []
    for index in range(bins):
        start = lo + index * step
        end = hi if index == bins - 1 else lo + (index + 1) * step
        edges.append((start, end))
    for number in nums:
        slot = bins - 1 if number >= hi else min(bins - 1, int((number - lo) / step))
        counts[slot] += 1
    return [(f"{_format_num(start)}–{_format_num(end)}", count) for (start, end), count in zip(edges, counts)]


def _row_count_bins(counts: list[int]) -> list[tuple[str, int]]:
    if not counts:
        return []
    if max(counts) >= 16 and len(set(counts)) > 6:
        specs = [(0, 0, "0"), (1, 3, "1–3"), (4, 8, "4–8"), (9, 15, "9–15"), (16, 10**9, "16+")]
        bars = []
        for start, end, label in specs:
            value = sum(1 for count in counts if start <= count <= end)
            if value:
                bars.append((label, value))
        return bars
    counter = Counter(str(count) for count in counts)
    keys = sorted(counter, key=lambda item: int(item))
    return [(key, counter[key]) for key in keys]


def _guess_role(path: tuple[str, ...], kind: str, avg_len: float) -> str:
    leaf = path[-1].lower() if path else ""
    if kind == "nested_table":
        if "array" in leaf or leaf in {"grid", "matrix"}:
            return "二维表"
        return "嵌套表"
    if leaf in {"header", "headers", "columns", "cols", "column_names"}:
        return "表头"
    if leaf in {"rows", "cells"} or (leaf in {"data", "values"} and "[]" in kind):
        return "单元格"
    if ID_RE.search(leaf):
        return "主键"
    if re.search(r"question|query|prompt|statement|问题|问句", leaf):
        return "问题"
    if re.search(r"^gold$|gold_answer|标准答案|参考答案", leaf):
        return "标准答案"
    if re.search(r"pred|prediction|模型输出", leaf):
        return "模型输出"
    if re.search(r"answers?$|答案", leaf):
        return "长答案" if avg_len > 40 else "答案"
    if re.search(r"difficulty|难度", leaf):
        return "难度"
    if re.search(r"domain|领域", leaf):
        return "领域"
    if re.search(r"highlight|evidence|证据", leaf):
        return "证据格"
    if re.search(r"(^em$|^f1$|score|metric|accuracy|bleu|rouge|指标)", leaf):
        return "指标"
    if leaf == "has_table":
        return "是否带表"
    if re.search(r"n_col|列数", leaf):
        return "表列数"
    if re.search(r"region|category|类别|地区", leaf) and kind in {"enum", "string", "bool"}:
        return "分类"
    if kind == "bool":
        return "标志"
    if kind in {"int", "float"}:
        return "数值"
    if kind == "date":
        return "日期"
    if kind == "enum":
        return "分类"
    if kind == "object":
        return "对象"
    if "[]" in kind or kind in {"array", "mixed"}:
        return "数组"
    return "文本"


def _refine_type(path: tuple[str, ...], present: list, base: str) -> str:
    leaf = path[-1].lower() if path else ""
    if base == "int":
        nums = []
        for value in present:
            try:
                nums.append(int(float(str(value).replace(",", ""))))
            except ValueError:
                return base
        if nums and set(nums) <= {0, 1} and re.search(r"^(is_|has_|flag)|(^em$)|bool", leaf):
            return "bool"
    if base == "string":
        texts = [value.strip() for value in present if isinstance(value, str)]
        return _maybe_enum(texts)
    return base


def _maybe_enum(texts: list[str]) -> str:
    if len(texts) < 4:
        return "string"
    unique = set(texts)
    if len(unique) > 16:
        return "string"
    average = sum(len(text) for text in texts) / len(texts)
    if average > 32:
        return "string"
    if len(unique) / len(texts) > 0.5 and len(unique) > 8:
        return "string"
    if len(unique) <= 12 or len(unique) / len(texts) <= 0.2:
        return "enum"
    return "string"


def _majority(kinds: list[str]) -> str:
    if not kinds:
        return "string"
    if set(kinds) <= {"int", "float"}:
        return "float" if "float" in kinds else "int"
    top, count = Counter(kinds).most_common(1)[0]
    if count / len(kinds) >= 0.8:
        return top
    return "mixed"


def _value_kind(value) -> str:
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int) and not isinstance(value, bool):
        return "int"
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return "null"
        return "int" if value.is_integer() else "float"
    if isinstance(value, str):
        text = value.strip()
        lowered = text.lower()
        if lowered in BOOL_TRUE or lowered in BOOL_FALSE:
            return "bool"
        if INT_RE.fullmatch(text) or (THOUSANDS_RE.fullmatch(text) and "." not in text):
            return "int"
        if FLOAT_RE.fullmatch(text) or (THOUSANDS_RE.fullmatch(text) and "." in text):
            return "float"
        if DATE_RE.fullmatch(text):
            return "date"
        return "string"
    if isinstance(value, list):
        return _array_type_name(value)
    if isinstance(value, dict):
        return "object"
    return "string"


def _array_type_name(value: list) -> str:
    if not value:
        return "array"
    if all(isinstance(item, dict) for item in value if item is not None):
        return "object[]"
    if all(isinstance(item, list) for item in value):
        cells = [cell for row in value if isinstance(row, list) for cell in row if not _is_missing(cell)]
        return _with_dims(_storage_base(cells), "[][]")
    cells = [item for item in value if not _is_missing(item)]
    return _with_dims(_storage_base(cells), "[]")


def _storage_base(cells: list) -> str:
    """Prefer the stored JSON type so numeric-looking strings stay strings."""
    if not cells:
        return "string"
    if all(isinstance(cell, str) for cell in cells):
        return "string"
    if all(isinstance(cell, bool) for cell in cells):
        return "bool"
    if all(isinstance(cell, int) and not isinstance(cell, bool) for cell in cells):
        return "int"
    if all(isinstance(cell, (int, float)) and not isinstance(cell, bool) for cell in cells):
        return "float"
    return _majority([_value_kind(cell) for cell in cells])


def _with_dims(base: str, suffix: str) -> str:
    names = {"string": "string", "int": "int", "float": "float", "bool": "bool", "date": "date"}
    if base in names:
        return names[base] + suffix
    return "array[]" if suffix == "[][]" else "array"


def _format_example(kind: str, value, key: str) -> str:
    if kind == "nested_table":
        cols, rows = _shape(value, key)
        return f"{cols} 列 × {rows} 行"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return _format_num(value)
    if isinstance(value, list) and value and all(isinstance(row, list) for row in value[:5]):
        cols = max((len(row) for row in value[:5] if isinstance(row, list)), default=0)
        return f"{len(value)}×{cols}"
    if isinstance(value, (list, dict)):
        text = json.dumps(value, ensure_ascii=False, default=str)
    else:
        text = str(value).replace("\n", " ")
    text = text.strip()
    if len(text) > 28:
        return text[:27] + "…"
    return text or "—"


def _unique_label(unique: int | None, total: int, kind: str) -> str:
    if unique is None or kind in {"nested_table", "object"} or "[]" in kind:
        return "—"
    if unique > 20:
        return f"{unique}/{total}"
    return str(unique)


def _format_pct(rate: float) -> str:
    pct = rate * 100
    if pct <= 0:
        return "0%"
    if pct < 1:
        return "<1%"
    if abs(pct - round(pct)) < 0.05:
        return f"{round(pct)}%"
    return f"{pct:.1f}%"


def _type_parts(fields: list[dict]) -> list[dict]:
    labels = []
    for field in fields:
        kind = field["type"]
        if kind == "nested_table":
            labels.append("嵌套表")
        elif kind == "date":
            labels.append("日期")
        elif kind == "object":
            labels.append("对象")
        elif "[]" in kind or kind in {"array", "mixed"}:
            labels.append("数组")
        else:
            labels.append(kind)
    return [{"label": label, "value": count, "display": str(count)} for label, count in Counter(labels).most_common()]


def _build_tree(fields: list[dict]) -> dict:
    root = {"name": "单条记录", "type": "object", "children": []}
    index = {(): root}
    for field in fields:
        parts = tuple(field["path"].split(".")) if field["path"] != "value" else ("value",)
        # Paths were joined with "."; split is only for the tree view.
        node = root
        walked: tuple[str, ...] = ()
        for depth, part in enumerate(parts):
            walked = walked + (part,)
            if walked not in index:
                child = {
                    "name": part,
                    "type": field["type"] if depth == len(parts) - 1 else "object",
                    "children": [],
                }
                node["children"].append(child)
                index[walked] = child
            elif depth == len(parts) - 1:
                index[walked]["type"] = field["type"]
            node = index[walked]
    return root


def _pick_default(fields: list[dict], dist_kind: str, prefer: tuple[str, ...]) -> str | None:
    candidates = [field for field in fields if field["dist_kind"] == dist_kind and not ID_RE.search(field["path"].split(".")[-1])]
    for kind in prefer:
        for field in candidates:
            if field["type"] == kind:
                return field["path"]
    if candidates:
        return candidates[0]["path"]
    return None


def _extract_tables(record: dict) -> list[dict]:
    found: list[dict] = []

    def walk(obj, prefix: str) -> None:
        if not isinstance(obj, dict):
            return
        header_key, row_key = _header_row_keys(obj)
        if header_key and row_key and _valid_header(obj.get(header_key)) and _valid_rows(obj.get(row_key)):
            path = prefix or "table"
            if _is_table_object(obj):
                found.append(_preview_parts(path, obj.get(header_key), obj.get(row_key)))
                if prefix:
                    return
            else:
                found.append(_preview_parts(f"{prefix}.rows" if prefix else "rows", obj.get(header_key), obj.get(row_key)))
        for key, value in obj.items():
            name = key if isinstance(key, str) else str(key)
            path = f"{prefix}.{name}" if prefix else name
            if isinstance(value, dict) and _is_table_object(value):
                header_key, row_key = _header_row_keys(value)
                found.append(_preview_parts(path, value.get(header_key), value.get(row_key)))
                continue
            if _is_table_array(value, name):
                found.append(_preview_array(path, value))
                continue
            if isinstance(value, dict):
                walk(value, path)

    walk(record, "")
    # A pure table object is previewed once; sibling header+rows also once.
    deduped = []
    seen = set()
    for table in found:
        marker = (table["path"], tuple(table["columns"]), table["total_rows"])
        if marker in seen:
            continue
        seen.add(marker)
        deduped.append(table)
    return deduped


def _preview_array(path: str, grid: list) -> dict:
    if grid and isinstance(grid[0], list) and grid[0] and all(isinstance(cell, str) for cell in grid[0]) and len(grid) >= 2:
        return _preview_parts(path, grid[0], grid[1:])
    width = max((len(row) for row in grid if isinstance(row, list)), default=0)
    header = [f"列{i + 1}" for i in range(width)]
    return _preview_parts(path, header, [row for row in grid if isinstance(row, list)])


def _preview_parts(path: str, header, rows) -> dict:
    header = header if isinstance(header, list) else []
    rows = rows if isinstance(rows, list) else []
    columns = [_cell_str(cell) or f"列{i + 1}" for i, cell in enumerate(header)]
    data_rows = [row for row in rows if isinstance(row, list)]
    width = max([len(columns)] + [len(row) for row in data_rows[:80]] + [0])
    while len(columns) < width:
        columns.append(f"列{len(columns) + 1}")
    shown_cols = columns[:PREVIEW_COLS]
    body = []
    for row in data_rows[:PREVIEW_ROWS]:
        body.append([_cell_str(row[i]) if i < len(row) else "" for i in range(len(shown_cols))])
    return {
        "path": path,
        "columns": shown_cols,
        "rows": body,
        "total_rows": len(data_rows),
        "total_cols": width,
        "truncated": len(data_rows) > PREVIEW_ROWS or width > PREVIEW_COLS,
    }


def _preview_value(value, key: str) -> str:
    if _is_table_object(value) or _is_table_array(value, key):
        cols, rows = _shape(value, key)
        return f"{cols} 列 × {rows} 行"
    if isinstance(value, dict):
        parts = []
        for inner in value.values():
            if _is_scalar(inner) and not _is_missing(inner):
                parts.append(str(inner))
            if len(parts) >= 4:
                break
        return " / ".join(parts) if parts else "{…}"
    if isinstance(value, list):
        text = json.dumps(value, ensure_ascii=False, default=str)
        return text if len(text) <= 80 else text[:79] + "…"
    if _is_missing(value):
        return "（空）"
    if isinstance(value, bool):
        return "true" if value else "false"
    text = str(value)
    return text if len(text) <= 180 else text[:179] + "…"


def _raw_snippet(record: dict, format_label: str, active_sheet: str | None) -> tuple[str, bool]:
    if format_label in {"JSON", "JSONL"}:
        text = json.dumps(record, ensure_ascii=False, indent=2, default=str)
    elif format_label == "CSV":
        text = _delimited_block(record, ",")
    elif format_label == "TSV":
        text = _delimited_block(record, "\t")
    else:
        keys = list(record.keys())
        head = " | ".join(keys)
        vals = " | ".join("" if record[key] is None else str(record[key]) for key in keys)
        text = f"[Sheet: {active_sheet or 'Sheet'}]\n{head}\n{vals}"
    if len(text) > 8000:
        return text[:8000] + "\n…", True
    return text, False


def _delimited_block(record: dict, delimiter: str) -> str:
    header = StringIO()
    body = StringIO()
    csv.writer(header, delimiter=delimiter, lineterminator="").writerow(list(record.keys()))
    csv.writer(body, delimiter=delimiter, lineterminator="").writerow(["" if value is None else value for value in record.values()])
    return header.getvalue() + "\n" + body.getvalue()


def _record_label(record: dict, index: int) -> str:
    for key, value in record.items():
        if ID_RE.search(str(key)) and _is_scalar(value) and not _is_missing(value):
            text = str(value)
            if len(text) > 40:
                text = text[:39] + "…"
            return f"#{index} · {text}"
    return f"#{index}"


def _shape(value, key: str) -> tuple[int, int]:
    if _is_table_object(value):
        header_key, row_key = _header_row_keys(value)
        cols = len(value.get(header_key) or [])
        rows = len(value.get(row_key) or [])
        return cols, rows
    if isinstance(value, list) and value and isinstance(value[0], list):
        if len(value) >= 2 and all(isinstance(cell, str) for cell in value[0]):
            return len(value[0]), len(value) - 1
        return len(value[0]), len(value)
    return 0, 0


def _row_count(value, key: str) -> int:
    _, rows = _shape(value, key)
    return rows


def _is_table_object(value) -> bool:
    if not isinstance(value, dict):
        return False
    header_key, row_key = _header_row_keys(value)
    if not header_key or not row_key:
        return False
    if not _valid_header(value.get(header_key)) or not _valid_rows(value.get(row_key)):
        return False
    for key, inner in value.items():
        if key in {header_key, row_key}:
            continue
        if str(key).lower() not in TABLE_EXTRA:
            return False
        if isinstance(inner, dict):
            return False
        if isinstance(inner, list) and any(isinstance(item, (dict, list)) for item in inner[:20]):
            return False
    return True


def _is_table_array(value, key: str) -> bool:
    leaf = str(key).lower()
    if leaf not in {"table_array", "table", "grid", "matrix"} and "table" not in leaf:
        return False
    if not isinstance(value, list) or not value:
        return False
    sample = value[:40]
    if not all(isinstance(row, list) for row in sample):
        return False
    if not all(all(_is_scalar(cell) for cell in row) for row in sample):
        return False
    widths = [len(row) for row in sample]
    return max(widths or [0]) >= 1


def _header_row_keys(obj: dict) -> tuple[str | None, str | None]:
    lowered = {}
    for key in obj:
        lowered.setdefault(str(key).lower(), key)
    header_key = next((lowered[key] for key in HEADER_KEYS if key in lowered), None)
    row_key = next((lowered[key] for key in ROW_KEYS if key in lowered), None)
    return header_key, row_key


def _valid_header(value) -> bool:
    return isinstance(value, list) and len(value) >= 1 and all(_is_scalar(cell) for cell in value)


def _valid_rows(value) -> bool:
    if not isinstance(value, list):
        return False
    if not value:
        return True
    sample = value[:40]
    good = sum(1 for row in sample if isinstance(row, list))
    return good >= max(1, int(len(sample) * 0.8))


def _extract(obj, path: tuple[str, ...]):
    current = obj
    for key in path:
        if isinstance(current, dict) and key in current:
            current = current[key]
        else:
            return MISSING
    return current


def _is_missing(value) -> bool:
    if value is MISSING or value is None:
        return True
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return True
    if isinstance(value, str) and value.strip() == "":
        return True
    return False


def _is_scalar(value) -> bool:
    return value is None or isinstance(value, (str, int, float, bool))


def _norm_key(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return _format_num(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return value.strip()
    return str(value)


def _format_num(value: float) -> str:
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    number = float(value)
    if math.isnan(number) or math.isinf(number):
        return str(number)
    if abs(number - round(number)) < 1e-9 and abs(number) < 10**15:
        return str(int(round(number)))
    return f"{number:.4g}"


def _cell_str(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    text = str(value)
    return text if len(text) <= 80 else text[:79] + "…"


def _md(value) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")
