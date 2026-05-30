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
class LLMUsage:
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    total_duration_seconds: float | None = None


@dataclass
class SessionAnalysis:
    interpretation: str = ""
    summary: str = ""
    key_points: str = ""
    action_items: str = ""
    open_questions: str = ""
    potential_errors: str = ""
    clarifications: str = ""
    private_feedback: str = ""
    updated_at: datetime | None = None
    usage: LLMUsage | None = None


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
    analysis: SessionAnalysis = field(default_factory=SessionAnalysis)
