"""In-memory multi-file sessions. Uploads are never written to disk."""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone


@dataclass
class FileEntry:
    id: str
    filename: str
    format_label: str
    size: int
    uploaded_at: str
    records: list
    sheets: list[str] | None
    active_sheet: str | None
    base_note: str
    note: str
    base_warnings: list[str]
    warnings: list[str]
    raw_bytes: bytes | None = None
    analysis: dict | None = None
    has_nested_table: bool = False


@dataclass
class Session:
    id: str
    files: dict[str, FileEntry] = field(default_factory=dict)


_LOCK = threading.Lock()
_SESSIONS: dict[str, Session] = {}


def reset() -> None:
    with _LOCK:
        _SESSIONS.clear()


def create_session() -> str:
    sid = uuid.uuid4().hex
    with _LOCK:
        _SESSIONS[sid] = Session(id=sid)
    return sid


def get_session(sid: str) -> Session | None:
    with _LOCK:
        return _SESSIONS.get(sid)


def add_file(sid: str, entry: FileEntry) -> FileEntry:
    with _LOCK:
        session = _SESSIONS.get(sid)
        if session is None:
            raise KeyError(sid)
        session.files[entry.id] = entry
        return entry


def get_file(sid: str, fid: str) -> FileEntry | None:
    with _LOCK:
        session = _SESSIONS.get(sid)
        if session is None:
            return None
        return session.files.get(fid)


def delete_file(sid: str, fid: str) -> bool:
    with _LOCK:
        session = _SESSIONS.get(sid)
        if session is None or fid not in session.files:
            return False
        del session.files[fid]
        return True


def mutate_file(sid: str, fid: str, fn) -> bool:
    with _LOCK:
        session = _SESSIONS.get(sid)
        if session is None or fid not in session.files:
            return False
        fn(session.files[fid])
        return True


def list_files(sid: str) -> list[FileEntry] | None:
    with _LOCK:
        session = _SESSIONS.get(sid)
        if session is None:
            return None
        return list(session.files.values())


def new_file_id() -> str:
    return uuid.uuid4().hex[:12]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
