"""HTTP API and static UI for 数据探查.

Uploaded bytes stay in the process session. Nothing is written to disk.
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.config import MAX_BYTES, MAX_FIELDS, PORT
from app.parsers import EXT_FORMAT, ParseError, parse_bytes
from app.record_format import build_skeleton, record_format
from app.schema import analyze, export_payload, record_view, to_markdown
from app.store import FileEntry, add_file, create_session, delete_file, get_file, get_session, list_files, mutate_file, new_file_id, now_iso

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
SAMPLES = ROOT / "samples"

GROUPS = [
    ("JSON", "对象或对象数组。识别 header + rows、table_array 等嵌套表。"),
    ("JSONL", "一行一条 JSON 记录（.jsonl / .ndjson）。"),
    ("CSV", "逗号分隔，首行是表头。"),
    ("TSV", "制表符分隔，首行是表头。评测导出常用。"),
    ("Excel", ".xlsx 工作簿。多个工作表时可在详情里切换。"),
]

app = FastAPI(title="数据探查", docs_url=None, redoc_url=None)


class NoCacheStatic(StaticFiles):
    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


class SheetBody(BaseModel):
    sheet: str


def format_size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / 1024 / 1024:.1f} MB"


def _finish(entry: FileEntry) -> None:
    analysis = analyze(entry.records)
    skeleton = build_skeleton(entry.records)
    analysis["format_skeleton"] = skeleton
    analysis["record_format"] = record_format(entry.records, 0, entry.format_label, analysis["fields"], skeleton)
    entry.analysis = analysis
    entry.has_nested_table = bool(analysis["has_nested_table"])
    note = entry.base_note
    nested_paths = [field["path"] for field in analysis["fields"] if field["type"] == "nested_table"]
    if nested_paths:
        note += " 检测到嵌套表：" + "、".join(nested_paths[:6]) + "。"
    elif entry.has_nested_table:
        note += " 检测到嵌套表，可在单条记录中预览。"
    entry.note = note
    warnings = list(entry.base_warnings)
    if analysis.get("field_capped"):
        warnings.append(f"字段过多，仅展示前 {MAX_FIELDS} 个路径。")
    entry.warnings = warnings


def _file_public(entry: FileEntry) -> dict:
    return {
        "id": entry.id,
        "filename": entry.filename,
        "format": entry.format_label,
        "size": entry.size,
        "size_label": format_size(entry.size),
        "row_count": len(entry.records),
        "uploaded_at": entry.uploaded_at,
        "sheets": entry.sheets,
        "sheet_count": len(entry.sheets) if entry.sheets else 0,
        "active_sheet": entry.active_sheet,
        "has_nested_table": entry.has_nested_table,
        "note": entry.note,
        "warnings": entry.warnings,
    }


def _catalog(sid: str) -> dict | None:
    files = list_files(sid)
    if files is None:
        return None
    groups = []
    for label, description in GROUPS:
        matched = [_file_public(entry) for entry in files if entry.format_label == label]
        matched.sort(key=lambda item: item["uploaded_at"], reverse=True)
        groups.append({"format": label, "description": description, "files": matched})
    return {"session_id": sid, "groups": groups, "file_count": len(files)}


def _detail(entry: FileEntry) -> dict:
    if entry.analysis is None:
        _finish(entry)
    analysis = entry.analysis or {}
    return {
        "file": _file_public(entry),
        "fields": analysis.get("fields", []),
        "type_parts": analysis.get("type_parts", []),
        "tree": analysis.get("tree", {"name": "单条记录", "type": "object", "children": []}),
        "default_cat": analysis.get("default_cat"),
        "default_num": analysis.get("default_num"),
        "record_total": len(entry.records),
        "record_labels": analysis.get("record_labels", []),
        "label_truncated": analysis.get("label_truncated", False),
        "record_format": analysis.get("record_format"),
    }


def _require_session(sid: str) -> None:
    if get_session(sid) is None:
        raise HTTPException(status_code=404, detail="会话不存在或已过期。服务重启后内存中的文件会清空，请重新上传。")


def _require_file(sid: str, fid: str) -> FileEntry:
    _require_session(sid)
    entry = get_file(sid, fid)
    if entry is None:
        raise HTTPException(status_code=404, detail="文件不在当前列表中。")
    return entry


def _ingest(sid: str, filename: str, data: bytes, sheet: str | None = None) -> FileEntry:
    _require_session(sid)
    if len(data) > MAX_BYTES:
        raise HTTPException(status_code=413, detail="文件超过 100MB 上限。")
    try:
        parsed = parse_bytes(filename, data, sheet=sheet)
    except ParseError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    entry = FileEntry(
        id=new_file_id(),
        filename=Path(filename).name or "未命名",
        format_label=parsed.format_label,
        size=len(data),
        uploaded_at=now_iso(),
        records=parsed.records,
        sheets=parsed.sheets,
        active_sheet=parsed.active_sheet,
        base_note=parsed.note,
        note=parsed.note,
        base_warnings=list(parsed.warnings),
        warnings=list(parsed.warnings),
        raw_bytes=data if parsed.format_label == "Excel" else None,
    )
    _finish(entry)
    try:
        add_file(sid, entry)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="会话不存在或已过期。服务重启后内存中的文件会清空，请重新上传。") from exc
    return entry


@app.get("/api/health")
def health():
    return {"status": "ok", "port": PORT, "llm": False, "engine": "local-rules"}


@app.post("/api/session")
def open_session():
    return {"session_id": create_session()}


@app.get("/api/session/{sid}")
def read_session(sid: str):
    catalog = _catalog(sid)
    if catalog is None:
        raise HTTPException(status_code=404, detail="会话不存在或已过期。服务重启后内存中的文件会清空，请重新上传。")
    return catalog


@app.get("/api/samples")
def list_samples():
    items = []
    if SAMPLES.is_dir():
        for path in sorted(SAMPLES.iterdir()):
            if not path.is_file():
                continue
            label = EXT_FORMAT.get(path.suffix.lower())
            if not label:
                continue
            size = path.stat().st_size
            items.append({"name": path.name, "format": label, "size": size, "size_label": format_size(size)})
    return {"samples": items}


@app.post("/api/session/{sid}/samples/{name}")
def load_sample(sid: str, name: str):
    if Path(name).name != name:
        raise HTTPException(status_code=404, detail="没有这个样例。")
    path = (SAMPLES / name).resolve()
    try:
        path.relative_to(SAMPLES.resolve())
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="没有这个样例。") from exc
    if path.suffix.lower() not in EXT_FORMAT or not path.is_file():
        raise HTTPException(status_code=404, detail="没有这个样例。")
    entry = _ingest(sid, path.name, path.read_bytes())
    return {"file": _file_public(entry), "catalog": _catalog(sid)}


@app.post("/api/session/{sid}/upload")
async def upload_file(sid: str, request: Request, file: UploadFile = File(...)):
    length = request.headers.get("content-length")
    if length:
        try:
            if int(length) > MAX_BYTES + 1024 * 1024:
                raise HTTPException(status_code=413, detail="文件超过 100MB 上限。")
        except ValueError:
            pass
    data = await file.read()
    filename = file.filename or "未命名"
    entry = _ingest(sid, filename, data)
    return {"file": _file_public(entry), "catalog": _catalog(sid)}


@app.delete("/api/session/{sid}/files/{fid}")
def remove_file(sid: str, fid: str):
    _require_session(sid)
    if not delete_file(sid, fid):
        raise HTTPException(status_code=404, detail="文件不在当前列表中。")
    return _catalog(sid)


@app.get("/api/session/{sid}/files/{fid}")
def read_file(sid: str, fid: str):
    return _detail(_require_file(sid, fid))


@app.get("/api/session/{sid}/files/{fid}/records/{index}")
def read_record(sid: str, fid: str, index: int):
    entry = _require_file(sid, fid)
    if index < 0 or index >= len(entry.records):
        raise HTTPException(status_code=404, detail="没有这条记录")
    view = record_view(entry.records[index], index, len(entry.records), entry.format_label, entry.active_sheet)
    analysis = entry.analysis or {}
    view["record_format"] = record_format(
        entry.records, index, entry.format_label, analysis.get("fields"), analysis.get("format_skeleton")
    )
    return view


@app.post("/api/session/{sid}/files/{fid}/sheet")
def switch_sheet(sid: str, fid: str, body: SheetBody):
    entry = _require_file(sid, fid)
    if entry.format_label != "Excel" or not entry.raw_bytes:
        raise HTTPException(status_code=400, detail="当前文件不能切换工作表。")

    def apply(target: FileEntry) -> None:
        try:
            parsed = parse_bytes(target.filename, target.raw_bytes or b"", sheet=body.sheet)
        except ParseError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        target.records = parsed.records
        target.sheets = parsed.sheets
        target.active_sheet = parsed.active_sheet
        target.base_note = parsed.note
        target.base_warnings = list(parsed.warnings)
        target.analysis = None
        _finish(target)

    if not mutate_file(sid, fid, apply):
        raise HTTPException(status_code=404, detail="文件不在当前列表中。")
    refreshed = _require_file(sid, fid)
    return _detail(refreshed)


@app.get("/api/session/{sid}/files/{fid}/export")
def export_file(sid: str, fid: str, fmt: str = "json"):
    entry = _require_file(sid, fid)
    if entry.analysis is None:
        _finish(entry)
    meta = {
        "filename": entry.filename,
        "format": entry.format_label,
        "row_count": len(entry.records),
        "active_sheet": entry.active_sheet,
        "note": entry.note,
    }
    stem = Path(entry.filename).stem or "schema"
    if fmt == "md":
        text = to_markdown(meta, entry.analysis or {"fields": []})
        filename = f"{stem}.schema.md"
        disposition = _disposition(filename)
        return PlainTextResponse(text, media_type="text/markdown; charset=utf-8", headers={"Content-Disposition": disposition})
    if fmt == "json":
        payload = export_payload(meta, entry.analysis or {"fields": [], "type_parts": []})
        filename = f"{stem}.schema.json"
        body = JSONResponse(payload)
        body.headers["Content-Disposition"] = _disposition(filename)
        return body
    raise HTTPException(status_code=400, detail="fmt 只能是 json 或 md。")


def _disposition(filename: str) -> str:
    ascii_name = "schema" + Path(filename).suffix
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", NoCacheStatic(directory=STATIC), name="static")
