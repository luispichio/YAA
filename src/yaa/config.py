from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AppConfig:
    target_language: str = "espanol rioplatense"
    ai_backend: str = "ollama"
    stt_backend: str = "faster-whisper"
    stt_model: str = "small"
    stt_device: str = "auto"
    stt_compute_type: str = "auto"
    stt_workers: int = 1
    sessions_dir: Path = Path("sessions")

    @classmethod
    def from_env(cls) -> "AppConfig":
        return cls(
            target_language=os.getenv("YAA_TARGET_LANGUAGE", cls.target_language),
            ai_backend=os.getenv("YAA_AI_BACKEND", cls.ai_backend),
            stt_backend=os.getenv("YAA_STT_BACKEND", cls.stt_backend),
            stt_model=os.getenv("YAA_STT_MODEL", cls.stt_model),
            stt_device=os.getenv("YAA_STT_DEVICE", cls.stt_device),
            stt_compute_type=os.getenv("YAA_STT_COMPUTE_TYPE", cls.stt_compute_type),
            stt_workers=int(os.getenv("YAA_STT_WORKERS", str(cls.stt_workers))),
            sessions_dir=Path(os.getenv("YAA_SESSIONS_DIR", str(cls.sessions_dir))),
        )
