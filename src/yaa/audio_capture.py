from __future__ import annotations

import shutil
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


@dataclass(frozen=True)
class PactlSource:
    id: str
    name: str
    driver: str
    sample_spec: str
    state: str | None = None


@dataclass(frozen=True)
class CapturedChunk:
    label: str
    source: str
    path: Path
    chunk_index: int
    started_at: datetime
    ended_at: datetime


def describe_phase_1_capture_limit() -> str:
    return (
        "YAA can capture PipeWire/PulseAudio sources through parec in chunked mode. "
        "Use 'yaa sources' to list available sources and 'yaa listen' for "
        "near-real-time multi-source capture and transcription."
    )


def list_pactl_sources() -> list[PactlSource]:
    _require_command("pactl")
    result = subprocess.run(
        ["pactl", "list", "short", "sources"],
        check=True,
        capture_output=True,
        text=True,
    )
    sources: list[PactlSource] = []
    for line in result.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 4:
            continue
        state = parts[4] if len(parts) > 4 else None
        sources.append(
            PactlSource(
                id=parts[0],
                name=parts[1],
                driver=parts[2],
                sample_spec=parts[3],
                state=state,
            )
        )
    return sources


class PipeWireRecorder:
    def __init__(self, recordings_dir: Path, audio_format: str = "mp3") -> None:
        _require_command("parec")
        if audio_format not in {"mp3", "wav"}:
            raise ValueError(f"Unsupported audio format: {audio_format}")
        if audio_format == "mp3":
            _require_command("ffmpeg")
        self.recordings_dir = recordings_dir
        self.audio_format = audio_format

    def record_chunk(
        self,
        *,
        label: str,
        source: str,
        chunk_index: int,
        duration_seconds: float,
        session_id: str,
    ) -> CapturedChunk:
        self.recordings_dir.mkdir(parents=True, exist_ok=True)
        safe_label = _safe_filename(label)
        wav_path = self.recordings_dir / f"{session_id}-{safe_label}-{chunk_index:04d}.wav"
        output_path = wav_path.with_suffix(f".{self.audio_format}")
        started_at = datetime.now()
        process = subprocess.Popen(
            [
                "parec",
                "--record",
                f"--device={source}",
                "--file-format=wav",
                str(wav_path),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            time.sleep(duration_seconds)
            _terminate_process(process)
        except BaseException:
            _terminate_process(process)
            raise
        ended_at = datetime.now()

        if process.returncode not in (0, -15) and not _has_recorded_audio(wav_path):
            stderr = process.stderr.read() if process.stderr else ""
            raise RuntimeError(f"parec failed for source '{source}': {stderr.strip()}")

        if self.audio_format == "mp3":
            _compress_wav_to_mp3(wav_path, output_path)
            wav_path.unlink(missing_ok=True)
        else:
            output_path = wav_path

        return CapturedChunk(
            label=label,
            source=source,
            path=output_path,
            chunk_index=chunk_index,
            started_at=started_at,
            ended_at=ended_at,
        )


def _terminate_process(process: subprocess.Popen[str]) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def _require_command(command: str) -> None:
    if shutil.which(command) is None:
        raise RuntimeError(f"Required command not found: {command}")


def _has_recorded_audio(path: Path) -> bool:
    return path.exists() and path.stat().st_size > 44


def _compress_wav_to_mp3(wav_path: Path, mp3_path: Path) -> None:
    result = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(wav_path),
            "-codec:a",
            "libmp3lame",
            "-q:a",
            "4",
            str(mp3_path),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg failed to compress {wav_path}: {result.stderr.strip()}")


def _safe_filename(value: str) -> str:
    return "".join(char if char.isalnum() or char in ("-", "_") else "_" for char in value)
