from __future__ import annotations

import json
import math
from dataclasses import asdict, is_dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from yaa.domain import Session
from yaa.session_writer import MarkdownSessionWriter


class JsonSessionStore:
    def __init__(self, sessions_dir: Path) -> None:
        self.sessions_dir = sessions_dir

    def write(self, session: Session) -> Path:
        self.sessions_dir.mkdir(parents=True, exist_ok=True)
        session.updated_at = datetime.now()
        path = self.sessions_dir / f"{session.id}.json"
        _atomic_write_text(path, json.dumps(_to_jsonable(session), ensure_ascii=False, indent=2) + "\n")
        return path

    def read_raw(self, session_id: str) -> dict[str, Any]:
        path = self.sessions_dir / f"{session_id}.json"
        return json.loads(path.read_text(encoding="utf-8"))


class SessionWriters:
    def __init__(self, sessions_dir: Path) -> None:
        self.json_store = JsonSessionStore(sessions_dir)
        self.markdown_writer = MarkdownSessionWriter(sessions_dir)

    def write(self, session: Session) -> tuple[Path, Path]:
        json_path = self.json_store.write(session)
        markdown_path = self.markdown_writer.write(session)
        return json_path, markdown_path


def _atomic_write_text(path: Path, content: str) -> None:
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(content, encoding="utf-8")
    tmp_path.replace(path)


def _to_jsonable(value: Any) -> Any:
    if is_dataclass(value):
        return {key: _to_jsonable(item) for key, item in asdict(value).items()}
    if isinstance(value, datetime):
        return value.isoformat(timespec="seconds")
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, list):
        return [_to_jsonable(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _to_jsonable(item) for key, item in value.items()}
    return value


def atomic_write_text(path: Path, content: str) -> None:
    _atomic_write_text(path, content)
