from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path


@dataclass(frozen=True)
class AudioSource:
    name: str
    kind: str
    description: str = ""


@dataclass(frozen=True)
class TranscriptSegment:
    start_seconds: float
    end_seconds: float
    text: str
    source: str = "unknown"
    language: str | None = None


@dataclass
class Session:
    id: str
    created_at: datetime
    target_language: str
    stt_backend: str
    ai_backend: str
    sources: list[AudioSource] = field(default_factory=list)
    transcript: list[TranscriptSegment] = field(default_factory=list)
    audio_files: list[Path] = field(default_factory=list)
