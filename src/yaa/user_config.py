from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from yaa.config import AppConfig


@dataclass
class SourceSelection:
    label: str
    name: str
    enabled: bool = True


@dataclass
class UserConfig:
    sources: list[SourceSelection] = field(default_factory=list)
    chunk_seconds: float = 10.0
    audio_format: str = "mp3"
    sessions_dir: str = "sessions"
    recordings_dir: str = "recordings"
    stt_backend: str = "faster-whisper"
    stt_model: str = "small"
    stt_device: str = "auto"
    stt_compute_type: str = "auto"
    stt_workers: int = 1
    target_language: str = "espanol rioplatense"
    live_analysis: bool = False
    ai_backend: str = "ollama"
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "gemma4:latest"
    analysis_interval_seconds: float = 30.0
    analysis_min_new_segments: int = 3
    silence_mean_threshold_db: float = -50.0
    silence_peak_threshold_db: float = -35.0
    max_silent_chunks: int = 0

    @classmethod
    def defaults(cls) -> "UserConfig":
        app = AppConfig.from_env()
        return cls(
            sessions_dir=str(app.sessions_dir),
            stt_backend=app.stt_backend,
            stt_model=app.stt_model,
            stt_device=app.stt_device,
            stt_compute_type=app.stt_compute_type,
            stt_workers=app.stt_workers,
            target_language=app.target_language,
            ai_backend=app.ai_backend,
            ollama_url=app.ollama_url,
            ollama_model=app.ollama_model,
            analysis_interval_seconds=app.llm_interval_seconds,
            analysis_min_new_segments=app.llm_min_new_segments,
        )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "UserConfig":
        config = cls.defaults()
        for key, value in data.items():
            if key == "sources" and isinstance(value, list):
                config.sources = [
                    SourceSelection(
                        label=str(item.get("label", "source")),
                        name=str(item.get("name", "")),
                        enabled=bool(item.get("enabled", True)),
                    )
                    for item in value
                    if isinstance(item, dict)
                ]
            elif hasattr(config, key):
                setattr(config, key, value)
        return config

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def user_config_path() -> Path:
    config_home = Path(os.getenv("XDG_CONFIG_HOME", Path.home() / ".config"))
    return config_home / "yaa" / "config.json"


def load_user_config() -> UserConfig:
    path = user_config_path()
    if not path.exists():
        return UserConfig.defaults()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return UserConfig.defaults()
    if not isinstance(data, dict):
        return UserConfig.defaults()
    return UserConfig.from_dict(data)


def save_user_config(config: UserConfig) -> Path:
    path = user_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(config.to_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path
