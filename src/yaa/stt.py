from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

from yaa.domain import TranscriptSegment


class STTProvider(Protocol):
    name: str

    def transcribe_file(self, audio_path: Path, source: str) -> list[TranscriptSegment]:
        pass


class FasterWhisperProvider:
    name = "faster-whisper"

    def __init__(self, model_name: str, device: str, compute_type: str) -> None:
        self.model_name = model_name
        self.device = device
        self.compute_type = compute_type
        self._model: Any | None = None

    def transcribe_file(self, audio_path: Path, source: str) -> list[TranscriptSegment]:
        model = self._get_model()
        segments, info = model.transcribe(str(audio_path), vad_filter=True)
        language = getattr(info, "language", None)
        return [
            TranscriptSegment(
                start_seconds=float(segment.start),
                end_seconds=float(segment.end),
                text=segment.text.strip(),
                source=source,
                language=language,
            )
            for segment in segments
            if segment.text.strip()
        ]

    def _get_model(self) -> Any:
        if self._model is None:
            try:
                from faster_whisper import WhisperModel
            except ImportError as exc:
                raise RuntimeError(
                    "faster-whisper is not installed. Run: "
                    "source .venv/bin/activate && pip install -e '.[stt]'"
                ) from exc
            self._model = WhisperModel(self.model_name, device=self.device, compute_type=self.compute_type)
        return self._model


class NoopSTTProvider:
    name = "noop"

    def transcribe_file(self, audio_path: Path, source: str) -> list[TranscriptSegment]:
        return [
            TranscriptSegment(
                start_seconds=0,
                end_seconds=0,
                text=f"Simulated transcription for {audio_path.name}",
                source=source,
            )
        ]


def build_stt_provider(backend: str, model_name: str, device: str = "auto", compute_type: str = "auto") -> STTProvider:
    if backend == "faster-whisper":
        return FasterWhisperProvider(model_name, device, compute_type)
    if backend == "noop":
        return NoopSTTProvider()
    raise ValueError(f"Unsupported STT backend: {backend}")
