"""Single-record format template: what ONE record looks like, as an annotated JSON object.

Fully local heuristics; no model calls.
"""

from __future__ import annotations

import json
import unicodedata

from app.schema import (
    MISSING,
    _extract,
    _guess_role,
    _header_row_keys,
    _is_table_array,
    _is_table_object,
)

SCAN_CAP = 3000
MAX_KEYS = 60
MAX_DEPTH = 7
SCALAR_LIMIT = 60
CELL_LIMIT = 26
HEADER_CELL_LIMIT = 32
TABLE_ROWS_SHOWN = 2
MATRIX_ROWS_SHOWN = 3
LIST_ITEMS_SHOWN = 4
ACCESS_CAP = 40
COMMENT_MIN_COL = 56
COMMENT_MAX_COL = 104


# ------------------------------------------------------------------ skeleton

def _new_node() -> dict:
    return {"children": {}, "item": None, "containers": 0, "present": 0, "is_root": False}


def build_skeleton(records: list) -> dict:
    """Union of keys and container kinds across records, in order of first appearance."""
    root = _new_node()
    root["is_root"] = True
    for record in records[:SCAN_CAP]:
        obj = record if isinstance(record, dict) else {"value": record}
        _scan_object(root, obj, 0)
    return root


def _scan_object(node: dict, obj: dict, depth: int) -> None:
    node["containers"] += 1
    for key, value in obj.items():
        name = key if isinstance(key, str) else str(key)
        child = node["children"].get(name)
        if child is None:
            if len(node["children"]) >= MAX_KEYS:
                continue
            child = _new_node()
            node["children"][name] = child
        child["present"] += 1
        _scan_value(child, value, depth + 1)


def _scan_value(node: dict, value, depth: int) -> None:
    if isinstance(value, dict):
        if _is_table_object(value):
            return
        if depth < MAX_DEPTH and value:
            _scan_object(node, value, depth)
        return
    if isinstance(value, list):
        sample = value[:20]
        if sample and all(isinstance(item, dict) for item in sample):
            if node["item"] is None:
                node["item"] = _new_node()
            for item in sample:
                _scan_object(node["item"], item, depth + 1)


def _presence_note(parent: dict | None, name: str, inside_list: bool) -> str:
    if parent is None:
        return ""
    child = parent["children"].get(name)
    # Only meaningful at the top level of records; nested objects / list items are not counted.
    if inside_list or not parent.get("is_root"):
        return ""
    total = parent["containers"]
    if not child or not total or child["present"] >= total:
        return ""
    pct = min(99, round(child["present"] / total * 100))
    return f"可选，{pct}% 记录有" if pct > 0 else "可选，少数记录有"


# ------------------------------------------------------------------ small helpers

def _dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def _cut(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: max(1, limit - 1)] + "…"


def _literal(value, limit: int = SCALAR_LIMIT) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return _dumps(value)
    if isinstance(value, (dict, list)):
        return _cut(_dumps(value), limit)
    text = str(value).replace("\r", " ").replace("\n", "⏎")
    return _dumps(_cut(text, limit))


def _row_literal(row: list, limit: int = CELL_LIMIT, max_cells: int = 12) -> str:
    if len(row) > 6:
        limit = min(limit, 16)
        max_cells = min(max_cells, 8)
    cells = [_literal(cell, limit) for cell in row[:max_cells]]
    if len(row) > max_cells:
        cells.append(f"/* … 共 {len(row)} 列 */")
    return "[" + ", ".join(cells) + "]"


def _kind_word(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "string"
    return "object" if isinstance(value, dict) else "array"


def _uniform(cells: list) -> str | None:
    kinds = {_kind_word(cell) for cell in cells}
    kinds.discard("null")
    if len(kinds) == 1:
        return kinds.pop()
    if kinds and kinds <= {"int", "float"}:
        return "float"
    return None


def _stored_type(value) -> str:
    if isinstance(value, list):
        sample = value[:20]
        if sample and all(isinstance(item, dict) for item in sample):
            return "object[]"
        if sample and all(isinstance(item, list) for item in sample):
            base = _uniform([cell for row in sample for cell in row])
            return f"{base}[][]" if base else "array[]"
        base = _uniform(sample)
        return f"{base}[]" if base else "array"
    return _kind_word(value)


def _is_table(value, name: str) -> bool:
    return (isinstance(value, dict) and _is_table_object(value)) or _is_table_array(value, name)


def _table_shape(value) -> tuple[list, list, str, str | None, str | None]:
    """(header, data_rows, layout, header_key, rows_key); layout: object | array | array-noheader."""
    if isinstance(value, dict):
        header_key, row_key = _header_row_keys(value)
        header = value.get(header_key) if header_key else []
        rows = value.get(row_key) if row_key else []
        header = header if isinstance(header, list) else []
        rows = [row for row in (rows if isinstance(rows, list) else []) if isinstance(row, list)]
        return header, rows, "object", header_key, row_key
    grid = value if isinstance(value, list) else []
    if len(grid) >= 2 and isinstance(grid[0], list) and grid[0] and all(isinstance(cell, str) for cell in grid[0]):
        return grid[0], [row for row in grid[1:] if isinstance(row, list)], "array", None, None
    width = max((len(row) for row in grid if isinstance(row, list)), default=0)
    return [f"列{i + 1}" for i in range(width)], [row for row in grid if isinstance(row, list)], "array-noheader", None, None


def _path_text(path: tuple[str, ...]) -> str:
    return ".".join(path)


def _join(parts) -> str:
    out = []
    for part in parts:
        if part and part not in out:
            out.append(part)
    return " · ".join(out)


def _access_expr(path: tuple[str, ...]) -> str:
    expr = "record"
    for part in path:
        expr += "[0]" if part == "[]" else f"[{_dumps(part)}]"
    return expr


def _pad(depth: int) -> str:
    return "  " * depth


def _comma(last: bool) -> str:
    return "" if last else ","


# ------------------------------------------------------------------ context

class _Ctx:
    def __init__(self, records: list, fields: list[dict] | None, skeleton: dict):
        self.records = records
        self.meta = {field["path"]: field for field in (fields or [])}
        self.skeleton = skeleton
        self.access: list[dict] = []

    def field(self, path: tuple[str, ...]) -> dict | None:
        clean = tuple(part for part in path if part != "[]")
        return self.meta.get(_path_text(clean))

    def elsewhere(self, path: tuple[str, ...]):
        clean = tuple(part for part in path if part != "[]")
        for record in self.records[:SCAN_CAP]:
            obj = record if isinstance(record, dict) else {"value": record}
            value = _extract(obj, clean)
            if value is not MISSING:
                return value
        return MISSING

    def add_access(self, path, typ, role="", note="") -> None:
        self.access.append({"expr": _access_expr(path), "type": typ, "role": role, "note": note})


def _type_role(ctx: _Ctx, path: tuple[str, ...], value) -> tuple[str, str]:
    stored = _stored_type(value)
    info = ctx.field(path)
    if value is None:
        inferred = "null"
    else:
        inferred = info["type"] if info else stored
    if inferred == stored:
        typ = stored
    elif inferred == "enum" and stored == "string":
        typ = "string · enum"
    elif stored == "null":
        typ = "null"
    else:
        typ = f"{stored}（值像 {inferred}）"
    if value is None:
        role = ""
    elif info:
        role = info["role"]
    else:
        role = _guess_role(tuple(p for p in path if p != "[]") or ("value",), stored, len(value) if isinstance(value, str) else 0)
    if role == typ:
        role = ""
    return typ, role


# ------------------------------------------------------------------ lines

# 单条数据格式里的行尾注释（`// 类型 · 角色`、`// ← 表头行`、`// 本条没有这个字段`）默认不输出：
# 这些只是本地启发式推断，可能标错，会干扰阅读。代码本身的截断标记（`/* … */`、`…`）保留。
SHOW_INLINE_COMMENTS = False


def _emit(lines: list, code: str, comment: str = "", kind: str = "code") -> None:
    lines.append({"code": code, "comment": comment, "kind": kind})


def _ordered_keys(obj: dict, parent: dict | None) -> list[tuple[str, bool]]:
    keys: list[tuple[str, bool]] = []
    seen = set()
    for key in obj.keys():
        name = key if isinstance(key, str) else str(key)
        if name not in seen:
            keys.append((name, True))
            seen.add(name)
    if parent is not None:
        for name in parent["children"].keys():
            if name not in seen:
                keys.append((name, False))
                seen.add(name)
    return keys


def _child(parent: dict | None, name: str) -> dict | None:
    if parent is None:
        return None
    return parent["children"].get(name)


def _render_object(lines, obj: dict, parent: dict | None, path, depth, last, ctx: _Ctx, head_comment: str = "", inside_list: bool = False, prefix: str | None = None) -> None:
    """Render a dict. `parent` is the skeleton node whose children are this object's keys.

    `prefix` is the `"key": ` text that precedes the opening brace for nested objects.
    """
    opener = prefix if prefix is not None else _pad(depth)
    keys = _ordered_keys(obj, parent)
    if not keys:
        _emit(lines, f"{opener}{{}}{_comma(last)}", head_comment or "object · 空对象")
        return
    _emit(lines, f"{opener}{{", head_comment)
    shown = keys[:MAX_KEYS]
    for index, (name, present) in enumerate(shown):
        is_last = index == len(shown) - 1 and len(keys) <= MAX_KEYS
        child_path = path + (name,)
        prefix = f"{_pad(depth + 1)}{_dumps(name)}: "
        presence = _presence_note(parent, name, inside_list)
        if not present:
            value = ctx.elsewhere(child_path) if "[]" not in child_path else MISSING
            unit = "元素" if inside_list else "条"
            if value is MISSING:
                _emit(lines, f"{prefix}…{_comma(is_last)}", f"本{unit}没有这个字段" + (f"；{presence}" if presence else ""), "missing")
            else:
                saved = len(lines)
                _render_value(lines, prefix, value, _child(parent, name), child_path, depth + 1, is_last, ctx, presence="", track=False)
                lines[saved]["comment"] = _join([lines[saved]["comment"], f"本{unit}没有这个字段（示例取自其他{unit}）"])
                lines[saved]["kind"] = "missing"
            continue
        _render_value(lines, prefix, obj[name], _child(parent, name), child_path, depth + 1, is_last, ctx, presence=presence)
    if len(keys) > MAX_KEYS:
        _emit(lines, f"{_pad(depth + 1)}/* … 其余 {len(keys) - MAX_KEYS} 个字段省略 */", "", "note")
    _emit(lines, f"{_pad(depth)}}}{_comma(last)}")


def _render_value(lines, prefix, value, node, path, depth, last, ctx: _Ctx, presence: str = "", track: bool = True, inside_list: bool = False) -> None:
    name = path[-1] if path else ""

    if _is_table(value, name):
        _render_table(lines, prefix, value, path, depth, last, ctx, presence, track)
        return

    if isinstance(value, dict):
        comment = _join(["object", "对象", presence])
        if depth >= MAX_DEPTH and value:
            _emit(lines, f"{prefix}{{…}}{_comma(last)}", _join([comment, "层级较深，已折叠"]))
            return
        _render_object(lines, value, node, path, depth, last, ctx, head_comment=comment, inside_list=inside_list, prefix=prefix)
        return

    if isinstance(value, list):
        sample = value[:20]
        if sample and all(isinstance(item, dict) for item in sample):
            typ, role = _type_role(ctx, path, value)
            comment = _join([typ if typ != "array" else "object[]", role if role != "数组" else "", f"{len(value)} 项", presence])
            if track:
                ctx.add_access(path, "object[]", role, f"{len(value)} 项")
            _emit(lines, f"{prefix}[", comment)
            item_node = node["item"] if node else None
            _render_object(lines, sample[0], item_node, path + ("[]",), depth + 1, len(value) <= 1, ctx, inside_list=True, prefix=_pad(depth + 1))
            if len(value) > 1:
                _emit(lines, f"{_pad(depth + 1)}/* … 其余 {len(value) - 1} 项，结构同上 */", "", "note")
            _emit(lines, f"{_pad(depth)}]{_comma(last)}")
            return
        if sample and all(isinstance(item, list) for item in sample):
            _render_matrix(lines, prefix, value, path, depth, last, ctx, presence, track)
            return
        _render_scalar_list(lines, prefix, value, path, depth, last, ctx, presence, track)
        return

    typ, role = _type_role(ctx, path, value)
    _emit(lines, f"{prefix}{_literal(value)}{_comma(last)}", _join([typ, role, presence]))
    if track:
        ctx.add_access(path, _stored_type(value), role)


def _render_scalar_list(lines, prefix, value, path, depth, last, ctx, presence, track) -> None:
    typ, role = _type_role(ctx, path, value)
    comment = _join([typ, role if role != "数组" or typ == "array" else "", f"{len(value)} 项", presence])
    if track:
        ctx.add_access(path, typ, role, f"{len(value)} 项")
    shown = value[:LIST_ITEMS_SHOWN]
    inline = "[" + ", ".join(_literal(item, 32) for item in shown) + (", …" if len(value) > len(shown) else "") + "]"
    if _width(prefix + inline) <= 92 or not value:
        _emit(lines, f"{prefix}{inline}{_comma(last)}", comment)
        return
    _emit(lines, f"{prefix}[", comment)
    for index, item in enumerate(shown):
        _emit(lines, f"{_pad(depth + 1)}{_literal(item, 60)},")
    if len(value) > len(shown):
        _emit(lines, f"{_pad(depth + 1)}/* … 其余 {len(value) - len(shown)} 项 */", "", "note")
    elif lines[-1]["code"].endswith(","):
        lines[-1]["code"] = lines[-1]["code"][:-1]
    _emit(lines, f"{_pad(depth)}]{_comma(last)}")


def _render_matrix(lines, prefix, value, path, depth, last, ctx, presence, track) -> None:
    cols = max((len(row) for row in value if isinstance(row, list)), default=0)
    typ, role = _type_role(ctx, path, value)
    comment = _join([typ, role if role != "数组" else "", f"{len(value)} 组 × {cols} 列", presence])
    if track:
        ctx.add_access(path, typ, role, f"{len(value)} 组")
    shown = value[:MATRIX_ROWS_SHOWN]
    inline = "[" + ", ".join(_row_literal(row, 12, 6) for row in shown) + (", …" if len(value) > len(shown) else "") + "]"
    if _width(prefix + inline) <= 92:
        _emit(lines, f"{prefix}{inline}{_comma(last)}", comment)
        return
    _emit(lines, f"{prefix}[", comment)
    for index, row in enumerate(shown):
        _emit(lines, f"{_pad(depth + 1)}{_row_literal(row)}{_comma(index == len(shown) - 1 and len(value) <= len(shown))}")
    if len(value) > len(shown):
        _emit(lines, f"{_pad(depth + 1)}/* … 其余 {len(value) - len(shown)} 组 */", "", "note")
    _emit(lines, f"{_pad(depth)}]{_comma(last)}")


def _render_table(lines, prefix, value, path, depth, last, ctx: _Ctx, presence, track) -> None:
    header, rows, layout, header_key, row_key = _table_shape(value)
    cols = max([len(header)] + [len(row) for row in rows[:50]] + [0])
    shape = f"{cols} 列 × {len(rows)} 行"
    info = ctx.field(path)
    role = info["role"] if info else "嵌套表"

    if layout == "object":
        _emit(lines, f"{prefix}{{", _join(["nested_table", role if role != "嵌套表" else "嵌套表对象", shape, presence]))
        if track:
            ctx.add_access(path, "nested_table", role, shape)
        entries = []
        for key in value.keys():
            kname = key if isinstance(key, str) else str(key)
            if key == header_key:
                entries.append(("header", kname))
            elif key == row_key:
                entries.append(("rows", kname))
            else:
                entries.append(("extra", kname))
        for index, (slot, kname) in enumerate(entries):
            is_last = index == len(entries) - 1
            child_prefix = f"{_pad(depth + 1)}{_dumps(kname)}: "
            child_path = path + (kname,)
            if slot == "header":
                htype = _stored_type(header)
                _emit(lines, f"{child_prefix}{_row_literal(header, HEADER_CELL_LIMIT)}{_comma(is_last)}", _join([htype, "表头", f"{len(header)} 列"]))
                if track:
                    ctx.add_access(child_path, htype, "表头", f"{len(header)} 列")
            elif slot == "rows":
                rtype = _stored_type(value.get(row_key))
                shown = rows[:TABLE_ROWS_SHOWN]
                _emit(lines, f"{child_prefix}[", _join([rtype, "数据行", f"{len(rows)} 行 × {cols} 列"]))
                for r_index, row in enumerate(shown):
                    _emit(lines, f"{_pad(depth + 2)}{_row_literal(row)}{_comma(r_index == len(shown) - 1 and len(rows) <= len(shown))}")
                if len(rows) > len(shown):
                    _emit(lines, f"{_pad(depth + 2)}/* … 其余 {len(rows) - len(shown)} 行 */", "", "note")
                _emit(lines, f"{_pad(depth + 1)}]{_comma(is_last)}")
                if track:
                    ctx.add_access(child_path, rtype, "数据行", f"{len(rows)} 行")
            else:
                _render_value(lines, child_prefix, value[kname], None, child_path, depth + 1, is_last, ctx, track=track)
        _emit(lines, f"{_pad(depth)}}}{_comma(last)}")
        return

    parts = ["nested_table", role, shape]
    if layout == "array":
        parts.append("第 0 行是表头")
    parts.append(presence)
    _emit(lines, f"{prefix}[", _join(parts))
    if layout == "array":
        _emit(lines, f"{_pad(depth + 1)}{_row_literal(header, HEADER_CELL_LIMIT)},", "← 表头行", "header")
    shown = rows[:TABLE_ROWS_SHOWN]
    for r_index, row in enumerate(shown):
        _emit(lines, f"{_pad(depth + 1)}{_row_literal(row)}{_comma(r_index == len(shown) - 1 and len(rows) <= len(shown))}")
    if not rows and layout != "array":
        pass
    if len(rows) > len(shown):
        _emit(lines, f"{_pad(depth + 1)}/* … 其余 {len(rows) - len(shown)} 行 */", "", "note")
    _emit(lines, f"{_pad(depth)}]{_comma(last)}")
    if track:
        ctx.add_access(path, "nested_table", role, shape)
        if layout == "array":
            ctx.access.append({"expr": _access_expr(path) + "[0]", "type": _stored_type(header), "role": "表头行", "note": f"{len(header)} 列"})
            ctx.access.append({"expr": _access_expr(path) + "[1:]", "type": _stored_type(value), "role": "数据行", "note": f"{len(rows)} 行"})


# ------------------------------------------------------------------ structured template

def _template_object(obj: dict, parent: dict | None, path, depth, ctx: _Ctx, inside_list=False) -> dict:
    out: dict = {}
    for name, present in _ordered_keys(obj, parent)[:MAX_KEYS]:
        child_path = path + (name,)
        presence = _presence_note(parent, name, inside_list)
        if not present:
            value = ctx.elsewhere(child_path) if "[]" not in child_path else MISSING
            desc = _describe(value, _child(parent, name), child_path, depth, ctx) if value is not MISSING else {"_type": "unknown"}
            desc["_missing_in_this_record"] = True
            out[name] = desc
            continue
        desc = _describe(obj[name], _child(parent, name), child_path, depth, ctx)
        if presence:
            desc["_presence"] = presence
        out[name] = desc
    return out


def _short(value, limit=CELL_LIMIT):
    if isinstance(value, str):
        return _cut(value.replace("\n", "⏎"), limit)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return _cut(str(value), limit)


def _describe(value, node, path, depth, ctx: _Ctx) -> dict:
    name = path[-1] if path else ""
    stored = _stored_type(value)
    typ, role = _type_role(ctx, path, value)
    info = ctx.field(path)
    base: dict = {"_type": stored, "_role": role or (info["role"] if info else "")}
    if info and info["type"] != stored:
        base["_inferred"] = info["type"]
    if _is_table(value, name):
        header, rows, layout, header_key, row_key = _table_shape(value)
        cols = max([len(header)] + [len(row) for row in rows[:50]] + [0])
        base["_type"] = "nested_table"
        base["_stored"] = stored
        base["_shape"] = f"{cols} 列 × {len(rows)} 行"
        if layout == "object":
            base["_layout"] = f'{{"{header_key}": [...], "{row_key}": [[...], ...]}}'
            for key, inner in value.items():
                kname = key if isinstance(key, str) else str(key)
                if key == header_key:
                    base[kname] = {"_type": _stored_type(header), "_role": "表头", "_example": [_short(c, HEADER_CELL_LIMIT) for c in header[:12]]}
                elif key == row_key:
                    base[kname] = {
                        "_type": _stored_type(inner),
                        "_role": "数据行",
                        "_example": [[_short(c) for c in row[:12]] for row in rows[:TABLE_ROWS_SHOWN]],
                        "_total_rows": len(rows),
                    }
                else:
                    base[kname] = _describe(inner, None, path + (kname,), depth + 1, ctx)
        else:
            base["_layout"] = "[[表头...], [行...], ...]" if layout == "array" else "[[行...], ...]"
            example = [[_short(c, HEADER_CELL_LIMIT) for c in header[:12]]] if layout == "array" else []
            example += [[_short(c) for c in row[:12]] for row in rows[:TABLE_ROWS_SHOWN]]
            base["_example"] = example
        return base
    if isinstance(value, dict):
        base["_type"] = "object"
        if depth < MAX_DEPTH:
            base.update(_template_object(value, node, path, depth + 1, ctx))
        return base
    if isinstance(value, list):
        sample = value[:20]
        base["_length"] = len(value)
        if sample and all(isinstance(item, dict) for item in sample):
            base["_items"] = _template_object(sample[0], node["item"] if node else None, path + ("[]",), depth + 1, ctx, inside_list=True)
            return base
        if sample and all(isinstance(item, list) for item in sample):
            base["_example"] = [[_short(c) for c in row[:8]] for row in sample[:MATRIX_ROWS_SHOWN]]
            return base
        base["_example"] = [_short(item, 32) if not isinstance(item, (dict, list)) else _cut(_dumps(item), 40) for item in sample[:LIST_ITEMS_SHOWN]]
        return base
    base["_example"] = _short(value, SCALAR_LIMIT)
    return base


# ------------------------------------------------------------------ text assembly

def lines_to_text(lines: list[dict]) -> str:
    if not SHOW_INLINE_COMMENTS:
        return "\n".join(line["code"].rstrip() for line in lines)
    widths = sorted(_width(line["code"]) for line in lines if line.get("comment"))
    col = COMMENT_MIN_COL
    if widths:
        col = max(COMMENT_MIN_COL, min(COMMENT_MAX_COL - 4, widths[int((len(widths) - 1) * 0.8)] + 2))
    out = []
    for line in lines:
        code = line["code"]
        comment = line.get("comment") or ""
        if not comment:
            out.append(code.rstrip())
            continue
        gap = max(2, col - _width(code))
        out.append(f"{code}{' ' * gap}// {comment}")
    return "\n".join(out)


def _root_label(format_label: str, total: int) -> str:
    if format_label == "JSONL":
        return "JSONL：文件里的一行 = 一条记录（一个 JSON 对象）"
    if format_label == "JSON":
        return "JSON：数组里的一个元素 = 一条记录（一个 JSON 对象）" if total != 1 else "JSON：整个对象 = 一条记录"
    if format_label == "CSV":
        return "CSV：一行数据 = 一条记录（下面按「列名 → 单元格」写成 JSON 对象）"
    if format_label == "TSV":
        return "TSV：一行数据 = 一条记录（下面按「列名 → 单元格」写成 JSON 对象）"
    if format_label == "Excel":
        return "Excel：工作表里的一行数据 = 一条记录（下面按「列名 → 单元格」写成 JSON 对象）"
    return "一条记录"


def _usage(format_label: str, ctx: _Ctx) -> list[str]:
    if format_label == "JSONL":
        load = [
            "import json",
            "with open(path, encoding='utf-8') as f:",
            "    records = [json.loads(line) for line in f if line.strip()]",
        ]
    elif format_label == "JSON":
        load = [
            "import json",
            "with open(path, encoding='utf-8') as f:",
            "    data = json.load(f)",
            "records = data if isinstance(data, list) else [data]",
        ]
    elif format_label in {"CSV", "TSV"}:
        delim = "','" if format_label == "CSV" else "'\\t'"
        load = [
            "import csv",
            "with open(path, encoding='utf-8', newline='') as f:",
            f"    records = list(csv.DictReader(f, delimiter={delim}))",
        ]
    elif format_label == "Excel":
        load = [
            "import pandas as pd",
            "records = pd.read_excel(path, sheet_name=0).to_dict('records')",
        ]
    else:
        load = ["records = [...]"]
    body = ["", "record = records[i]   # 取第 i 条（i 从 0 开始）"]
    seen = set()
    width = max((_width(item["expr"]) for item in ctx.access[:ACCESS_CAP]), default=0)
    width = min(width, 48)
    for item in ctx.access[:ACCESS_CAP]:
        expr = item["expr"]
        if expr in seen or expr == "record":
            continue
        seen.add(expr)
        tail = _join([item.get("type", ""), item.get("role", ""), item.get("note", "")])
        gap = " " * max(2, width - _width(expr) + 3)
        body.append(f"{expr}{gap}# {tail}" if tail else expr)
    return load + body


def record_format(records: list, index: int, format_label: str, fields: list[dict] | None = None, skeleton: dict | None = None) -> dict:
    total = len(records)
    if total == 0:
        return {
            "index": 0,
            "total": 0,
            "root_label": _root_label(format_label, 0),
            "format_text": "{}",
            "format_lines": [],
            "format_template": {},
            "access": [],
            "usage": [],
            "note": "这个文件没有数据行。",
        }
    index = max(0, min(index, total - 1))
    record = records[index]
    skeleton = skeleton if skeleton is not None else build_skeleton(records)
    ctx = _Ctx(records, fields, skeleton)
    obj = record if isinstance(record, dict) else {"value": record}
    lines: list[dict] = []
    _render_object(lines, obj, skeleton, (), 0, True, ctx)
    template = _template_object(obj, skeleton, (), 0, ctx)
    if total == 1:
        note = "文件只有 1 条记录，下面就是这一条的完整格式。"
    else:
        note = f"下面按第 {index + 1} 条（共 {total} 条）填入示例值；各条记录共用这个结构，切换记录只更新示例值。"
    extra = [k for k in skeleton["children"].keys() if k not in obj]
    if extra:
        note += " 其他记录还有字段：" + "、".join(extra[:8]) + "。"
    return {
        "index": index,
        "total": total,
        "root_label": _root_label(format_label, total),
        "format_text": lines_to_text(lines),
        "format_lines": [{"code": line["code"], "comment": (line.get("comment", "") if SHOW_INLINE_COMMENTS else ""), "kind": line.get("kind", "code")} for line in lines],
        "format_template": template,
        "access": ctx.access[:ACCESS_CAP],
        "usage": _usage(format_label, ctx),
        "note": note,
    }
