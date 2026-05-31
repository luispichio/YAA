from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any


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
class LLMUsage:
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    total_duration_seconds: float | None = None


@dataclass
class SessionAnalysis:
    interpretation: str = ""
    summary: str = ""
    key_points: list[str] = field(default_factory=list)
    action_items: list[str] = field(default_factory=list)
    open_questions: list[str] = field(default_factory=list)
    potential_errors: list[str] = field(default_factory=list)
    clarifications: list[str] = field(default_factory=list)
    private_feedback: str = ""
    updated_at: datetime | None = None
    usage: LLMUsage | None = None
    raw_response: str = ""
    parse_error: str = ""
    source_segment_count: int = 0


@dataclass
class AudioChunkRecord:
    label: str
    source: str
    path: Path
    chunk_index: int
    started_at: datetime
    ended_at: datetime
    mean_volume_db: float | None = None
    max_volume_db: float | None = None
    has_audio: bool = True
    stt_status: str = "queued"
    transcript_segment_count: int = 0


@dataclass
class SessionEvent:
    type: str
    at: datetime
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class Session:
    id: str
    created_at: datetime
    target_language: str
    stt_backend: str
    ai_backend: str
    sources: list[AudioSource] = field(default_factory=list)
    chunks: list[AudioChunkRecord] = field(default_factory=list)
    transcript: list[TranscriptSegment] = field(default_factory=list)
    audio_files: list[Path] = field(default_factory=list)
    analysis: SessionAnalysis = field(default_factory=SessionAnalysis)
    events: list[SessionEvent] = field(default_factory=list)
    updated_at: datetime | None = None
