from __future__ import annotations

import argparse
import queue
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor, wait, FIRST_COMPLETED
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from yaa.audio_capture import (
    CapturedChunk,
    PipeWireRecorder,
    describe_phase_1_capture_limit,
    list_pactl_sources,
)
from yaa.config import AppConfig
from yaa.domain import AudioChunkRecord, AudioSource, Session, SessionAnalysis, SessionEvent, TranscriptSegment
from yaa.llm import build_llm_provider, merge_analysis
from yaa.session_store import SessionWriters
from yaa.session_writer import MarkdownSessionWriter
from yaa.stt import build_stt_provider


def main() -> None:
    parser = argparse.ArgumentParser(prog="yaa")
    subparsers = parser.add_subparsers(dest="command", required=True)

    transcribe = subparsers.add_parser("transcribe", help="Transcribe an audio file to Markdown")
    transcribe.add_argument("audio", type=Path, help="Audio file to transcribe")
    transcribe.add_argument("--source", default="system", help="Source label: mic, system, or any custom value")
    transcribe.add_argument("--session-id", help="Session ID. Default: local timestamp")
    transcribe.add_argument("--stt-backend", help="STT backend. Default: YAA_STT_BACKEND or faster-whisper")
    transcribe.add_argument("--stt-model", help="STT model. Default: YAA_STT_MODEL or small")
    transcribe.add_argument("--stt-device", help="STT device. Default: YAA_STT_DEVICE or auto")
    transcribe.add_argument("--stt-compute-type", help="STT compute type. Default: YAA_STT_COMPUTE_TYPE or auto")
    transcribe.add_argument("--target-language", help="Target language. Default: YAA_TARGET_LANGUAGE")
    transcribe.add_argument("--sessions-dir", type=Path, help="Markdown sessions directory")

    subparsers.add_parser("capture-info", help="Show current capture capabilities")
    subparsers.add_parser("sources", help="List PipeWire/PulseAudio sources using pactl")

    ui = subparsers.add_parser("ui", help="Open the minimal desktop UI")
    ui.add_argument(
        "--source",
        action="append",
        help="Source mapping as label=pactl_source. Repeat for multiple sources.",
    )
    ui.add_argument("--chunk-seconds", type=float, help="Chunk size in seconds")
    ui.add_argument("--recordings-dir", type=Path, help="Recorded chunks directory")
    ui.add_argument("--audio-format", choices=("mp3", "wav"), help="Stored chunk audio format")
    ui.add_argument("--sessions-dir", type=Path, help="Markdown sessions directory")
    ui.add_argument("--stt-backend", help="STT backend. Default: YAA_STT_BACKEND or faster-whisper")
    ui.add_argument("--stt-model", help="STT model. Default: YAA_STT_MODEL or small")
    ui.add_argument("--stt-device", help="STT device. Default: YAA_STT_DEVICE or auto")
    ui.add_argument("--stt-compute-type", help="STT compute type. Default: YAA_STT_COMPUTE_TYPE or auto")
    ui.add_argument("--stt-workers", type=int, help="Concurrent STT workers. Default: YAA_STT_WORKERS or 1")
    ui.add_argument("--target-language", help="Target language. Default: YAA_TARGET_LANGUAGE")
    ui.add_argument("--live-analysis", action="store_true", help="Analyze the live transcript with the configured AI backend")
    ui.add_argument("--ai-backend", help="AI backend. Default: YAA_AI_BACKEND or ollama")
    ui.add_argument("--ollama-url", help="Ollama base URL. Default: YAA_OLLAMA_URL or http://localhost:11434")
    ui.add_argument("--ollama-model", help="Ollama model. Default: YAA_OLLAMA_MODEL or gemma4:latest")
    ui.add_argument("--analysis-interval-seconds", type=float, help="Minimum seconds between live analyses")
    ui.add_argument("--analysis-min-new-segments", type=int, help="Minimum new transcript segments before live analysis")
    ui.add_argument("--transcript-join-gap-seconds", type=float, help="Maximum gap for joining transcript segments")
    ui.add_argument("--silence-mean-threshold-db", type=float, help="Mean volume threshold below which chunks are considered silent")
    ui.add_argument("--silence-peak-threshold-db", type=float, help="Peak volume threshold below which chunks are considered silent")
    ui.add_argument("--max-silent-chunks", type=int, help="Stop after all sources have this many consecutive silent chunks. 0 disables auto-stop")

    record = subparsers.add_parser("record", help="Record one pactl source to an audio file")
    record.add_argument("--source", required=True, help="PulseAudio-compatible source name from 'yaa sources'")
    record.add_argument("--output", type=Path, required=True, help="Output audio file")
    record.add_argument("--duration", type=float, default=10, help="Recording duration in seconds")
    record.add_argument("--label", default="source", help="Human-readable source label")
    record.add_argument("--audio-format", choices=("mp3", "wav"), default="mp3", help="Stored audio format")

    listen = subparsers.add_parser("listen", help="Capture and transcribe multiple sources in near real time")
    listen.add_argument(
        "--source",
        action="append",
        required=True,
        help="Source mapping as label=pactl_source. Repeat for multiple sources.",
    )
    listen.add_argument("--chunk-seconds", type=float, default=10, help="Chunk size in seconds")
    listen.add_argument("--max-chunks", type=int, help="Maximum chunks per source. Omit to run until Ctrl+C")
    listen.add_argument("--session-id", help="Session ID. Default: local timestamp")
    listen.add_argument("--recordings-dir", type=Path, default=Path("recordings"), help="Recorded chunks directory")
    listen.add_argument("--audio-format", choices=("mp3", "wav"), default="mp3", help="Stored chunk audio format")
    listen.add_argument("--silence-mean-threshold-db", type=float, default=-50.0, help="Mean volume threshold below which chunks are considered silent")
    listen.add_argument("--silence-peak-threshold-db", type=float, default=-35.0, help="Peak volume threshold below which chunks are considered silent")
    listen.add_argument("--max-silent-chunks", type=int, default=0, help="Stop after all sources have this many consecutive silent chunks. 0 disables auto-stop")
    listen.add_argument("--sessions-dir", type=Path, help="Markdown sessions directory")
    listen.add_argument("--stt-backend", help="STT backend. Default: YAA_STT_BACKEND or faster-whisper")
    listen.add_argument("--stt-model", help="STT model. Default: YAA_STT_MODEL or small")
    listen.add_argument("--stt-device", help="STT device. Default: YAA_STT_DEVICE or auto")
    listen.add_argument("--stt-compute-type", help="STT compute type. Default: YAA_STT_COMPUTE_TYPE or auto")
    listen.add_argument("--stt-workers", type=int, help="Concurrent STT workers. Default: YAA_STT_WORKERS or 1")
    listen.add_argument("--target-language", help="Target language. Default: YAA_TARGET_LANGUAGE")
    listen.add_argument("--live-analysis", action="store_true", help="Analyze the live transcript with the configured AI backend")
    listen.add_argument("--ai-backend", help="AI backend. Default: YAA_AI_BACKEND or ollama")
    listen.add_argument("--ollama-url", help="Ollama base URL. Default: YAA_OLLAMA_URL or http://localhost:11434")
    listen.add_argument("--ollama-model", help="Ollama model. Default: YAA_OLLAMA_MODEL or gemma4:latest")
    listen.add_argument(
        "--analysis-interval-seconds",
        type=float,
        help="Minimum seconds between live analyses. Default: YAA_LLM_INTERVAL_SECONDS or 30",
    )
    listen.add_argument(
        "--analysis-min-new-segments",
        type=int,
        help="Minimum new transcript segments before live analysis. Default: YAA_LLM_MIN_NEW_SEGMENTS or 3",
    )
    listen.add_argument(
        "--transcript-join-gap-seconds",
        type=float,
        help="Maximum gap for joining transcript segments. Default: YAA_TRANSCRIPT_JOIN_GAP_SECONDS or 5",
    )

    args = parser.parse_args()
    if args.command == "capture-info":
        print(describe_phase_1_capture_limit())
        return
    if args.command == "sources":
        _run_sources()
        return
    if args.command == "record":
        _run_record(args)
        return
    if args.command == "ui":
        from yaa.ui import run_ui

        run_ui(args)
        return

    if args.command == "transcribe":
        _run_transcribe(args)
        return
    if args.command == "listen":
        _run_listen(args)
        return


def _run_transcribe(args: argparse.Namespace) -> None:
    config = AppConfig.from_env()
    stt_backend = args.stt_backend or config.stt_backend
    stt_model = args.stt_model or config.stt_model
    stt_device = args.stt_device or config.stt_device
    stt_compute_type = args.stt_compute_type or config.stt_compute_type
    target_language = args.target_language or config.target_language
    sessions_dir = args.sessions_dir or config.sessions_dir

    audio_path = args.audio.expanduser().resolve()
    if not audio_path.exists():
        raise SystemExit(f"Audio file does not exist: {audio_path}")

    session_id = args.session_id or datetime.now().strftime("%Y%m%d-%H%M%S")
    provider = build_stt_provider(stt_backend, stt_model, stt_device, stt_compute_type)
    transcript = provider.transcribe_file(audio_path, source=args.source)

    session = Session(
        id=session_id,
        created_at=datetime.now(),
        target_language=target_language,
        stt_backend=_format_stt_backend(stt_backend, stt_model, stt_device, stt_compute_type),
        ai_backend=config.ai_backend,
        sources=[AudioSource(name=args.source, kind=args.source, description="Source declared by CLI")],
        transcript=transcript,
        audio_files=[audio_path],
    )

    output_path = MarkdownSessionWriter(sessions_dir).write(session)
    print(f"Session written to {output_path}")


def _run_sources() -> None:
    sources = list_pactl_sources()
    if not sources:
        print("No sources found.")
        return
    for source in sources:
        state = f" state={source.state}" if source.state else ""
        print(f"{source.id}\t{source.name}\t{source.sample_spec}{state}")


def _run_record(args: argparse.Namespace) -> None:
    output = args.output.expanduser().resolve().with_suffix(f".{args.audio_format}")
    recorder = PipeWireRecorder(output.parent, audio_format=args.audio_format)
    chunk = recorder.record_chunk(
        label=args.label,
        source=args.source,
        chunk_index=1,
        duration_seconds=args.duration,
        session_id=output.stem,
    )
    if chunk.path != output:
        chunk.path.replace(output)
    print(f"Recording written to {output}")


def _run_listen(args: argparse.Namespace) -> None:
    config = AppConfig.from_env()
    mappings = _parse_source_mappings(args.source)
    stt_backend = args.stt_backend or config.stt_backend
    stt_model = args.stt_model or config.stt_model
    stt_device = args.stt_device or config.stt_device
    stt_compute_type = args.stt_compute_type or config.stt_compute_type
    stt_workers = args.stt_workers or config.stt_workers
    if stt_workers < 1:
        raise SystemExit("--stt-workers must be >= 1")
    if args.max_silent_chunks < 0:
        raise SystemExit("--max-silent-chunks must be >= 0")
    ai_backend = args.ai_backend or config.ai_backend
    llm_base_url = _llm_base_url(args, config)
    llm_model = args.ollama_model or config.llm_model
    llm_api_key_env = config.llm_api_key_env
    analysis_interval_seconds = (
        args.analysis_interval_seconds
        if args.analysis_interval_seconds is not None
        else config.llm_interval_seconds
    )
    analysis_min_new_segments = (
        args.analysis_min_new_segments
        if args.analysis_min_new_segments is not None
        else config.llm_min_new_segments
    )
    if analysis_interval_seconds < 0:
        raise SystemExit("--analysis-interval-seconds must be >= 0")
    if analysis_min_new_segments < 1:
        raise SystemExit("--analysis-min-new-segments must be >= 1")
    transcript_join_gap_seconds = (
        args.transcript_join_gap_seconds
        if args.transcript_join_gap_seconds is not None
        else config.transcript_join_gap_seconds
    )
    if transcript_join_gap_seconds < 0:
        raise SystemExit("--transcript-join-gap-seconds must be >= 0")
    target_language = args.target_language or config.target_language
    sessions_dir = args.sessions_dir or config.sessions_dir
    session_id = args.session_id or datetime.now().strftime("%Y%m%d-%H%M%S")
    recordings_dir = args.recordings_dir / session_id
    session_started_at = datetime.now()

    writer = SessionWriters(sessions_dir)
    session = Session(
        id=session_id,
        created_at=session_started_at,
        target_language=target_language,
        stt_backend=_format_stt_backend(stt_backend, stt_model, stt_device, stt_compute_type),
        ai_backend=_format_ai_backend(ai_backend, llm_model, llm_base_url),
        sources=[
            AudioSource(name=label, kind=label, description=source)
            for label, source in mappings.items()
        ],
    )
    _add_session_event(session, "session_started", sources=len(mappings))
    _, output_path = writer.write(session)
    print(f"Session started: {output_path}")
    _print_event("session_started", path=str(output_path), sources=len(mappings))
    print("Press Ctrl+C to stop.")

    stop_event = threading.Event()
    chunk_queue: queue.Queue[CapturedChunk | Exception | object] = queue.Queue()
    pending_transcriptions: set[Future[TranscriptionResult]] = set()
    pending_analysis: Future[AnalysisResult] | None = None
    analyzed_segment_count = 0
    last_analysis_started_at = 0.0
    silent_counts = {label: 0 for label in mappings}

    with ThreadPoolExecutor(max_workers=len(mappings)) as capture_executor, ThreadPoolExecutor(
        max_workers=stt_workers
    ) as stt_executor, ThreadPoolExecutor(max_workers=1) as analysis_executor:
        for label, source in mappings.items():
            capture_executor.submit(
                _capture_worker,
                label,
                source,
                session_id,
                recordings_dir,
                args.chunk_seconds,
                args.max_chunks,
                args.audio_format,
                args.silence_mean_threshold_db,
                args.silence_peak_threshold_db,
                stop_event,
                chunk_queue,
            )
        try:
            active_workers = len(mappings)
            while active_workers or pending_transcriptions or pending_analysis:
                try:
                    item = chunk_queue.get(timeout=0.2)
                except queue.Empty:
                    item = None

                if item is _WORKER_DONE:
                    active_workers -= 1
                elif isinstance(item, Exception):
                    stop_event.set()
                    raise item
                elif isinstance(item, CapturedChunk):
                    session.audio_files.append(item.path)
                    session.chunks.append(_chunk_record(item, "queued" if item.has_audio else "skipped_silent"))
                    _add_session_event(
                        session,
                        "chunk_recorded",
                        label=item.label,
                        index=item.chunk_index,
                        has_audio=item.has_audio,
                        mean_volume_db=item.mean_volume_db,
                        max_volume_db=item.max_volume_db,
                    )
                    if item.has_audio:
                        silent_counts[item.label] = 0
                        future = stt_executor.submit(
                            _transcribe_chunk,
                            item,
                            stt_backend,
                            stt_model,
                            stt_device,
                            stt_compute_type,
                        )
                        pending_transcriptions.add(future)
                        _add_session_event(session, "stt_queued", pending=len(pending_transcriptions))
                        _print_event(
                            "chunk_recorded",
                            label=item.label,
                            index=item.chunk_index,
                            has_audio="true",
                            mean=_format_db(item.mean_volume_db),
                            peak=_format_db(item.max_volume_db),
                            total_audio=sum(1 for path in session.audio_files if path),
                        )
                        _print_event("stt_queued", pending=len(pending_transcriptions))
                        print(
                            f"Queued {item.path.name} for transcription "
                            f"({_format_volume(item)}, pending={len(pending_transcriptions)})"
                        )
                    else:
                        silent_counts[item.label] += 1
                        _add_session_event(session, "stt_skipped_silent", label=item.label, silent=silent_counts[item.label])
                        _print_event(
                            "chunk_recorded",
                            label=item.label,
                            index=item.chunk_index,
                            has_audio="false",
                            mean=_format_db(item.mean_volume_db),
                            peak=_format_db(item.max_volume_db),
                        )
                        _print_event("stt_skipped_silent", label=item.label, silent=silent_counts[item.label])
                        print(
                            f"Skipped silent chunk {item.path.name} "
                            f"({_format_volume(item)}, silent={silent_counts[item.label]})"
                        )
                        if _should_stop_for_silence(silent_counts, args.max_silent_chunks):
                            if not stop_event.is_set():
                                print(f"Stopping after {args.max_silent_chunks} consecutive silent chunks on all sources")
                                _add_session_event(session, "session_stopping", reason="max_silent_chunks")
                                stop_event.set()
                    writer.write(session)

                _drain_completed_transcriptions(
                    pending_transcriptions,
                    session,
                    session_started_at,
                    writer,
                    transcript_join_gap_seconds,
                )
                pending_analysis = _drain_completed_analysis(pending_analysis, session, writer)
                if args.live_analysis:
                    pending_analysis, analyzed_segment_count, last_analysis_started_at = _maybe_queue_live_analysis(
                        pending_analysis,
                        analysis_executor,
                        session,
                        ai_backend,
                        llm_base_url,
                        llm_model,
                        llm_api_key_env,
                        analysis_interval_seconds,
                        analysis_min_new_segments,
                        analyzed_segment_count,
                        last_analysis_started_at,
                    )
        except KeyboardInterrupt:
            print("Stopping capture...")
            _add_session_event(session, "session_stopping", reason="keyboard_interrupt")
            _print_event("session_stopping")
            stop_event.set()
            _drain_remaining_transcriptions(
                pending_transcriptions,
                session,
                session_started_at,
                writer,
                transcript_join_gap_seconds,
            )
            _drain_remaining_analysis(pending_analysis, session, writer)


_WORKER_DONE = object()
_STT_WORKER_LOCAL = threading.local()


@dataclass(frozen=True)
class TranscriptionResult:
    chunk: CapturedChunk
    segments: list[TranscriptSegment]


@dataclass(frozen=True)
class AnalysisResult:
    analysis: SessionAnalysis
    segment_count: int


def _capture_worker(
    label: str,
    source: str,
    session_id: str,
    recordings_dir: Path,
    chunk_seconds: float,
    max_chunks: int | None,
    audio_format: str,
    silence_mean_threshold_db: float,
    silence_peak_threshold_db: float,
    stop_event: threading.Event,
    output: queue.Queue[CapturedChunk | Exception | object],
) -> None:
    try:
        recorder = PipeWireRecorder(recordings_dir, audio_format=audio_format)
        chunk_index = 1
        while not stop_event.is_set() and (max_chunks is None or chunk_index <= max_chunks):
            chunk = recorder.record_chunk(
                label=label,
                source=source,
                chunk_index=chunk_index,
                duration_seconds=chunk_seconds,
                session_id=session_id,
                silence_mean_threshold_db=silence_mean_threshold_db,
                silence_peak_threshold_db=silence_peak_threshold_db,
            )
            output.put(chunk)
            chunk_index += 1
    except Exception as exc:
        output.put(exc)
    finally:
        output.put(_WORKER_DONE)


def _transcribe_chunk(
    chunk: CapturedChunk,
    stt_backend: str,
    stt_model: str,
    stt_device: str,
    stt_compute_type: str,
) -> TranscriptionResult:
    provider_key = (stt_backend, stt_model, stt_device, stt_compute_type)
    if getattr(_STT_WORKER_LOCAL, "provider_key", None) != provider_key:
        _STT_WORKER_LOCAL.provider_key = provider_key
        _STT_WORKER_LOCAL.provider = build_stt_provider(stt_backend, stt_model, stt_device, stt_compute_type)
    provider = _STT_WORKER_LOCAL.provider
    return TranscriptionResult(chunk=chunk, segments=provider.transcribe_file(chunk.path, source=chunk.label))


def _drain_completed_transcriptions(
    pending: set[Future[TranscriptionResult]],
    session: Session,
    session_started_at: datetime,
    writer: SessionWriters,
    transcript_join_gap_seconds: float,
) -> None:
    done = {future for future in pending if future.done()}
    for future in done:
        pending.remove(future)
        _apply_transcription_result(future.result(), session, session_started_at, writer, len(pending), transcript_join_gap_seconds)


def _drain_remaining_transcriptions(
    pending: set[Future[TranscriptionResult]],
    session: Session,
    session_started_at: datetime,
    writer: SessionWriters,
    transcript_join_gap_seconds: float,
) -> None:
    while pending:
        done, pending_waiting = wait(pending, return_when=FIRST_COMPLETED)
        pending.clear()
        pending.update(pending_waiting)
        for future in done:
            _apply_transcription_result(
                future.result(),
                session,
                session_started_at,
                writer,
                len(pending),
                transcript_join_gap_seconds,
            )


def _maybe_queue_live_analysis(
    pending: Future[AnalysisResult] | None,
    executor: ThreadPoolExecutor,
    session: Session,
    ai_backend: str,
    llm_base_url: str,
    llm_model: str,
    llm_api_key_env: str,
    interval_seconds: float,
    min_new_segments: int,
    analyzed_segment_count: int,
    last_started_at: float,
) -> tuple[Future[AnalysisResult] | None, int, float]:
    if pending is not None:
        return pending, analyzed_segment_count, last_started_at
    current_count = len(session.transcript)
    if current_count - analyzed_segment_count < min_new_segments:
        return pending, analyzed_segment_count, last_started_at
    now = time.monotonic()
    if last_started_at and now - last_started_at < interval_seconds:
        return pending, analyzed_segment_count, last_started_at

    transcript_snapshot = list(session.transcript)
    previous_summary = session.analysis.summary
    future = executor.submit(
        _analyze_transcript,
        transcript_snapshot,
        session.target_language,
        previous_summary,
        ai_backend,
        llm_base_url,
        llm_model,
        llm_api_key_env,
    )
    print(f"Queued live analysis for {current_count} transcript segments")
    _add_session_event(session, "analysis_queued", segment_count=current_count)
    _print_event("analysis_queued", segment_count=current_count)
    return future, current_count, now


def _drain_completed_analysis(
    pending: Future[AnalysisResult] | None,
    session: Session,
    writer: SessionWriters,
) -> Future[AnalysisResult] | None:
    if pending is None or not pending.done():
        return pending
    try:
        result = pending.result()
    except Exception as exc:
        print(f"Live analysis failed: {exc}")
        return None
    session.analysis = merge_analysis(session.analysis, result.analysis)
    _add_session_event(session, "analysis_done", segment_count=result.segment_count)
    _, output_path = writer.write(session)
    print(f"Updated live analysis for {result.segment_count} segments -> {output_path}")
    _print_usage(session.analysis)
    _print_event("analysis_done", segment_count=result.segment_count, **_usage_event_values(session.analysis))
    return None


def _drain_remaining_analysis(
    pending: Future[AnalysisResult] | None,
    session: Session,
    writer: SessionWriters,
) -> None:
    if pending is None:
        return
    try:
        result = pending.result()
    except Exception as exc:
        print(f"Live analysis failed: {exc}")
        return
    session.analysis = merge_analysis(session.analysis, result.analysis)
    _add_session_event(session, "analysis_done", segment_count=result.segment_count)
    _, output_path = writer.write(session)
    print(f"Updated live analysis for {result.segment_count} segments -> {output_path}")
    _print_usage(session.analysis)
    _print_event("analysis_done", segment_count=result.segment_count, **_usage_event_values(session.analysis))


def _analyze_transcript(
    transcript: list[TranscriptSegment],
    target_language: str,
    previous_summary: str,
    ai_backend: str,
    llm_base_url: str,
    llm_model: str,
    llm_api_key_env: str,
) -> AnalysisResult:
    provider = build_llm_provider(ai_backend, llm_base_url, llm_model, llm_api_key_env)
    analysis = provider.analyze_transcript(transcript, target_language, previous_summary)
    return AnalysisResult(analysis=analysis, segment_count=len(transcript))


def _apply_transcription_result(
    result: TranscriptionResult,
    session: Session,
    session_started_at: datetime,
    writer: SessionWriters,
    pending_count: int,
    transcript_join_gap_seconds: float,
) -> None:
    session.transcript.extend(_offset_segments(result.segments, result.chunk, session_started_at))
    session.transcript.sort(key=lambda segment: (segment.start_seconds, segment.source))
    session.transcript = _join_transcript_segments(session.transcript, transcript_join_gap_seconds)
    _update_chunk_status(session, result.chunk, "done", len(result.segments))
    _add_session_event(
        session,
        "stt_done",
        pending=pending_count,
        segments=len(result.segments),
        transcript_segments=len(session.transcript),
    )
    _, output_path = writer.write(session)
    _print_event("stt_done", pending=pending_count, segments=len(result.segments), transcript_segments=len(session.transcript))
    print(f"Transcribed {result.chunk.path.name} -> {output_path} (pending={pending_count})")


def _parse_source_mappings(values: list[str]) -> dict[str, str]:
    mappings: dict[str, str] = {}
    for value in values:
        if "=" not in value:
            raise SystemExit(f"Invalid source mapping '{value}'. Expected label=pactl_source.")
        label, source = value.split("=", 1)
        label = label.strip()
        source = source.strip()
        if not label or not source:
            raise SystemExit(f"Invalid source mapping '{value}'. Expected label=pactl_source.")
        if label in mappings:
            raise SystemExit(f"Duplicate source label: {label}")
        mappings[label] = source
    return mappings


def _offset_segments(
    segments: list[TranscriptSegment],
    chunk: CapturedChunk,
    session_started_at: datetime,
) -> list[TranscriptSegment]:
    offset = (chunk.started_at - session_started_at).total_seconds()
    return [
        TranscriptSegment(
            start_seconds=segment.start_seconds + offset,
            end_seconds=segment.end_seconds + offset,
            text=segment.text,
            source=segment.source,
            language=segment.language,
        )
        for segment in segments
    ]


def _join_transcript_segments(segments: list[TranscriptSegment], max_gap_seconds: float) -> list[TranscriptSegment]:
    joined: list[TranscriptSegment] = []
    for segment in segments:
        text = segment.text.strip()
        if not text:
            continue
        clean_segment = TranscriptSegment(
            start_seconds=segment.start_seconds,
            end_seconds=segment.end_seconds,
            text=text,
            source=segment.source,
            language=segment.language,
        )
        if not joined or not _can_join_transcript_segments(joined[-1], clean_segment, max_gap_seconds):
            joined.append(clean_segment)
            continue
        previous = joined[-1]
        joined[-1] = TranscriptSegment(
            start_seconds=previous.start_seconds,
            end_seconds=max(previous.end_seconds, clean_segment.end_seconds),
            text=f"{previous.text.rstrip()} {clean_segment.text}",
            source=previous.source,
            language=previous.language,
        )
    return joined


def _can_join_transcript_segments(previous: TranscriptSegment, current: TranscriptSegment, max_gap_seconds: float) -> bool:
    if previous.source != current.source:
        return False
    if previous.language != current.language:
        return False
    if previous.text.rstrip().endswith("."):
        return False
    return current.start_seconds - previous.end_seconds <= max_gap_seconds


def _chunk_record(chunk: CapturedChunk, stt_status: str) -> AudioChunkRecord:
    return AudioChunkRecord(
        label=chunk.label,
        source=chunk.source,
        path=chunk.path,
        chunk_index=chunk.chunk_index,
        started_at=chunk.started_at,
        ended_at=chunk.ended_at,
        mean_volume_db=chunk.mean_volume_db,
        max_volume_db=chunk.max_volume_db,
        has_audio=chunk.has_audio,
        stt_status=stt_status,
    )


def _update_chunk_status(
    session: Session,
    chunk: CapturedChunk,
    stt_status: str,
    transcript_segment_count: int,
) -> None:
    for record in session.chunks:
        if record.label == chunk.label and record.chunk_index == chunk.chunk_index:
            record.stt_status = stt_status
            record.transcript_segment_count = transcript_segment_count
            return


def _add_session_event(session: Session, event_type: str, **data: object) -> None:
    session.events.append(SessionEvent(type=event_type, at=datetime.now(), data=dict(data)))


def _format_stt_backend(provider_name: str, model: str, device: str, compute_type: str) -> str:
    if provider_name == "noop":
        return provider_name
    return f"{provider_name}:{model} device={device} compute={compute_type}"


def _format_ai_backend(provider_name: str, model: str, base_url: str) -> str:
    if provider_name in {"ollama", "openai-compatible", "openai"}:
        return f"{provider_name}:{model} base={base_url}"
    return provider_name


def _llm_base_url(args: argparse.Namespace, config: AppConfig) -> str:
    if args.ollama_url:
        return _ollama_v1_url(args.ollama_url)
    return config.llm_base_url


def _ollama_v1_url(url: str) -> str:
    stripped = url.rstrip("/")
    if stripped.endswith("/v1"):
        return stripped
    return f"{stripped}/v1"


def _format_volume(chunk: CapturedChunk) -> str:
    mean = _format_db(chunk.mean_volume_db)
    peak = _format_db(chunk.max_volume_db)
    return f"mean={mean} peak={peak}"


def _format_db(value: float | None) -> str:
    if value is None:
        return "unknown"
    return f"{value:.1f}dB"


def _should_stop_for_silence(silent_counts: dict[str, int], max_silent_chunks: int) -> bool:
    if max_silent_chunks <= 0:
        return False
    return all(count >= max_silent_chunks for count in silent_counts.values())


def _print_usage(analysis: SessionAnalysis) -> None:
    usage = analysis.usage
    if not usage:
        return
    parts = []
    if usage.prompt_tokens is not None:
        parts.append(f"prompt_eval_count={usage.prompt_tokens}")
    if usage.completion_tokens is not None:
        parts.append(f"eval_count={usage.completion_tokens}")
    if usage.total_tokens is not None:
        parts.append(f"total_tokens={usage.total_tokens}")
    if usage.total_duration_seconds is not None:
        parts.append(f"total_duration_seconds={usage.total_duration_seconds:.2f}")
    if parts:
        print("LLM usage: " + " ".join(parts), flush=True)


def _usage_event_values(analysis: SessionAnalysis) -> dict[str, object]:
    usage = analysis.usage
    if not usage:
        return {}
    values: dict[str, object] = {}
    if usage.prompt_tokens is not None:
        values["prompt_tokens"] = usage.prompt_tokens
    if usage.completion_tokens is not None:
        values["completion_tokens"] = usage.completion_tokens
    if usage.total_tokens is not None:
        values["total_tokens"] = usage.total_tokens
    if usage.total_duration_seconds is not None:
        values["duration_seconds"] = f"{usage.total_duration_seconds:.2f}"
    return values


def _print_event(name: str, **fields: object) -> None:
    parts = ["EVENT", name]
    for key, value in fields.items():
        parts.append(f"{key}={_event_value(value)}")
    print(" ".join(parts), flush=True)


def _event_value(value: object) -> str:
    text = str(value)
    return text.replace(" ", "%20")


if __name__ == "__main__":
    main()
