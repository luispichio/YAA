from __future__ import annotations

import re
import shutil
import subprocess
import time
import wave
from array import array
from dataclasses import dataclass
from datetime import datetime
from math import inf, log10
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
    mean_volume_db: float | None = None
    max_volume_db: float | None = None
    has_audio: bool = True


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
        silence_mean_threshold_db: float = -50.0,
        silence_peak_threshold_db: float = -35.0,
    ) -> CapturedChunk:
        self.recordings_dir.mkdir(parents=True, exist_ok=True)
        safe_label = _safe_filename(label)
        raw_path = self.recordings_dir / f"{session_id}-{safe_label}-{chunk_index:04d}.raw"
        wav_path = self.recordings_dir / f"{session_id}-{safe_label}-{chunk_index:04d}.wav"
        output_path = wav_path.with_suffix(f".{self.audio_format}")
        started_at = datetime.now()
        with raw_path.open("wb") as raw_file:
            process = subprocess.Popen(
                [
                    "parec",
                    "--record",
                    f"--device={source}",
                    "--format=s16le",
                    "--rate=48000",
                    "--channels=2",
                ],
                stdout=raw_file,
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

        has_recorded_audio = _has_recorded_audio(raw_path)
        if process.returncode not in (0, -15) and not has_recorded_audio:
            stderr = process.stderr.read() if process.stderr else ""
            raise RuntimeError(f"parec failed for source '{source}': {stderr.strip()}")

        if has_recorded_audio:
            _raw_to_wav(raw_path, wav_path)
        else:
            _create_silent_wav(wav_path, duration_seconds)
        raw_path.unlink(missing_ok=True)

        level = _detect_volume(wav_path)
        has_audio = _has_audio_signal(
            level,
            silence_mean_threshold_db=silence_mean_threshold_db,
            silence_peak_threshold_db=silence_peak_threshold_db,
        )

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
            mean_volume_db=level.mean_volume_db,
            max_volume_db=level.max_volume_db,
            has_audio=has_audio,
        )


@dataclass(frozen=True)
class AudioLevel:
    mean_volume_db: float | None
    max_volume_db: float | None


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


def _raw_to_wav(raw_path: Path, wav_path: Path) -> None:
    result = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "s16le",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-i",
            str(raw_path),
            str(wav_path),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg failed to build WAV {wav_path}: {result.stderr.strip()}")


def _create_silent_wav(wav_path: Path, duration_seconds: float) -> None:
    result = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=48000:cl=stereo",
            "-t",
            str(duration_seconds),
            str(wav_path),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg failed to build silent WAV {wav_path}: {result.stderr.strip()}")


def _detect_volume(wav_path: Path) -> AudioLevel:
    wave_level = _detect_wave_volume(wav_path)
    if wave_level.mean_volume_db is not None or wave_level.max_volume_db is not None:
        return wave_level

    result = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-nostats",
            "-i",
            str(wav_path),
            "-af",
            "volumedetect",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg failed to inspect {wav_path}: {result.stderr.strip()}")
    return AudioLevel(
        mean_volume_db=_parse_volume_db(result.stderr, "mean_volume"),
        max_volume_db=_parse_volume_db(result.stderr, "max_volume"),
    )


def _detect_wave_volume(wav_path: Path) -> AudioLevel:
    try:
        with wave.open(str(wav_path), "rb") as wav:
            sample_width = wav.getsampwidth()
            frame_count = wav.getnframes()
            frames = wav.readframes(frame_count)
    except (EOFError, wave.Error):
        return AudioLevel(mean_volume_db=None, max_volume_db=None)

    if sample_width != 2 or not frames:
        return AudioLevel(mean_volume_db=None, max_volume_db=None)

    samples = array("h")
    samples.frombytes(frames)
    if not samples:
        return AudioLevel(mean_volume_db=-inf, max_volume_db=-inf)

    peak = max(abs(sample) for sample in samples)
    square_sum = sum(sample * sample for sample in samples)
    rms = (square_sum / len(samples)) ** 0.5
    return AudioLevel(
        mean_volume_db=_amplitude_to_db(rms),
        max_volume_db=_amplitude_to_db(float(peak)),
    )


def _amplitude_to_db(value: float) -> float:
    if value <= 0:
        return -inf
    return 20.0 * log10(value / 32768.0)


def _parse_volume_db(output: str, name: str) -> float | None:
    match = re.search(rf"{name}:\s+(-inf|-?\d+(?:\.\d+)?)\s+dB", output)
    if not match:
        return None
    value = match.group(1)
    if value == "-inf":
        return -inf
    return float(value)


def _has_audio_signal(
    level: AudioLevel,
    *,
    silence_mean_threshold_db: float,
    silence_peak_threshold_db: float,
) -> bool:
    if level.mean_volume_db is None and level.max_volume_db is None:
        return True
    return bool(
        (level.mean_volume_db is not None and level.mean_volume_db >= silence_mean_threshold_db)
        or (level.max_volume_db is not None and level.max_volume_db >= silence_peak_threshold_db)
    )


def _safe_filename(value: str) -> str:
    return "".join(char if char.isalnum() or char in ("-", "_") else "_" for char in value)
