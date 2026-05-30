from __future__ import annotations

import argparse
import os
import queue
import signal
import subprocess
import sys
import threading
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from tkinter import (
    BOTH,
    END,
    LEFT,
    RIGHT,
    TOP,
    X,
    BooleanVar,
    Button,
    Checkbutton,
    Entry,
    Frame,
    Label,
    StringVar,
    Text,
    Tk,
    Toplevel,
    messagebox,
    ttk,
)

from yaa.audio_capture import PactlSource, list_pactl_sources
from yaa.config import AppConfig
from yaa.user_config import SourceSelection, UserConfig, load_user_config, save_user_config, user_config_path


def run_ui(args: argparse.Namespace) -> None:
    app = YaaTkApp(args)
    app.run()


class SourceRow:
    def __init__(self, parent: Frame, source_names: list[str], selection: SourceSelection) -> None:
        self.frame = Frame(parent)
        self.frame.pack(fill=X, pady=2)
        self.enabled_var = BooleanVar(value=selection.enabled)
        self.label_var = StringVar(value=selection.label)
        self.source_var = StringVar(value=selection.name)

        Checkbutton(self.frame, variable=self.enabled_var).pack(side=LEFT)
        Entry(self.frame, textvariable=self.label_var, width=10).pack(side=LEFT, padx=(4, 6))
        self.combo = ttk.Combobox(self.frame, textvariable=self.source_var, values=source_names, width=88)
        self.combo.pack(side=LEFT, fill=X, expand=True)

    def destroy(self) -> None:
        self.frame.destroy()

    def update_sources(self, source_names: list[str]) -> None:
        self.combo.configure(values=source_names)

    def to_selection(self) -> SourceSelection:
        return SourceSelection(
            label=self.label_var.get().strip(),
            name=self.source_var.get().strip(),
            enabled=self.enabled_var.get(),
        )


class YaaTkApp:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.env_config = AppConfig.from_env()
        self.user_config = _config_from_args(load_user_config(), args)
        self.sessions_dir = Path(self.user_config.sessions_dir)
        self.process: subprocess.Popen[str] | None = None
        self.output_queue: queue.Queue[str] = queue.Queue()
        self.session_id: str | None = None
        self.session_path: Path | None = None
        self.last_markdown = ""
        self.available_sources: list[PactlSource] = []
        self.source_rows: list[SourceRow] = []

        self.root = Tk()
        self.root.title("YAA")
        self.root.geometry("1180x820")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self.status_var = StringVar(value="Session: idle")
        self.session_var = StringVar(value="File: -")
        self.tokens_var = StringVar(value="Tokens: unavailable")
        self.capture_var = StringVar(value="Capture: idle")
        self.stt_var = StringVar(value="STT: idle")
        self.ai_var = StringVar(value="AI: idle")
        self.chunk_var = StringVar(value="Last chunk: -")
        self.config_var = StringVar(value=f"Config: {user_config_path()}")

        self._build_layout()
        self._refresh_sources(initial=True)

    def run(self) -> None:
        self._poll_process_output()
        self._poll_session_file()
        self.root.mainloop()

    def _build_layout(self) -> None:
        toolbar = Frame(self.root)
        toolbar.pack(fill=X, padx=8, pady=8)

        self.start_button = Button(toolbar, text="Start Session", command=self._start_session)
        self.start_button.pack(side=LEFT, padx=(0, 6))
        self.stop_button = Button(toolbar, text="Stop", command=self._stop_session, state="disabled")
        self.stop_button.pack(side=LEFT, padx=(0, 6))
        self.new_button = Button(toolbar, text="New Session", command=self._new_session)
        self.new_button.pack(side=LEFT, padx=(0, 6))
        Button(toolbar, text="Settings", command=self._open_settings).pack(side=LEFT, padx=(0, 6))
        Button(toolbar, text="Save Config", command=self._save_current_config).pack(side=LEFT, padx=(0, 12))

        Label(toolbar, textvariable=self.status_var).pack(side=LEFT, padx=(0, 12))
        Label(toolbar, textvariable=self.tokens_var).pack(side=RIGHT)

        sources_panel = Frame(self.root)
        sources_panel.pack(fill=X, padx=8, pady=(0, 8))
        source_header = Frame(sources_panel)
        source_header.pack(fill=X)
        Label(source_header, text="Capture sources").pack(side=LEFT)
        Button(source_header, text="Refresh Sources", command=self._refresh_sources).pack(side=RIGHT, padx=(6, 0))
        Button(source_header, text="Remove Last", command=self._remove_source_row).pack(side=RIGHT, padx=(6, 0))
        Button(source_header, text="Add Source", command=self._add_empty_source_row).pack(side=RIGHT)
        self.sources_frame = Frame(sources_panel)
        self.sources_frame.pack(fill=X, pady=(4, 0))

        metrics = Frame(self.root)
        metrics.pack(fill=X, padx=8, pady=(0, 8))
        Label(metrics, textvariable=self.capture_var).pack(side=LEFT, padx=(0, 16))
        Label(metrics, textvariable=self.stt_var).pack(side=LEFT, padx=(0, 16))
        Label(metrics, textvariable=self.ai_var).pack(side=LEFT, padx=(0, 16))
        Label(metrics, textvariable=self.chunk_var).pack(side=LEFT, padx=(0, 16))

        paths = Frame(self.root)
        paths.pack(fill=X, padx=8, pady=(0, 8))
        Label(paths, textvariable=self.session_var).pack(side=LEFT, padx=(0, 16))
        Label(paths, textvariable=self.config_var).pack(side=LEFT)

        notebook = ttk.Notebook(self.root)
        notebook.pack(fill=BOTH, expand=True, padx=8, pady=(0, 8))
        transcript_frame = Frame(notebook)
        analysis_frame = Frame(notebook)
        markdown_frame = Frame(notebook)
        logs_frame = Frame(notebook)
        notebook.add(transcript_frame, text="Transcript")
        notebook.add(analysis_frame, text="AI")
        notebook.add(markdown_frame, text="Markdown")
        notebook.add(logs_frame, text="Logs")
        self.transcript_text = _text_widget(transcript_frame)
        self.analysis_text = _text_widget(analysis_frame)
        self.markdown_text = _text_widget(markdown_frame)
        self.log_text = _text_widget(logs_frame)

    def _start_session(self) -> None:
        if self.process and self.process.poll() is None:
            return
        self._apply_sources_to_config()
        sources = [source for source in self.user_config.sources if source.enabled and source.label and source.name]
        if not sources:
            messagebox.showerror("YAA", "Select at least one enabled capture source.")
            return
        self.sessions_dir = Path(self.user_config.sessions_dir)
        self._save_current_config(show_message=False)

        self.session_id = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.session_path = self.sessions_dir / f"{self.session_id}.md"
        self.last_markdown = ""
        self._set_text(self.transcript_text, "")
        self._set_text(self.analysis_text, "")
        self._set_text(self.markdown_text, "")
        self._set_text(self.log_text, "")

        command = self._listen_command(self.session_id)
        self.process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            env=os.environ.copy(),
            start_new_session=True,
        )
        threading.Thread(target=self._read_process_output, daemon=True).start()
        self.status_var.set("Session: recording")
        self.capture_var.set("Capture: starting")
        self.stt_var.set("STT: idle")
        self.ai_var.set("AI: waiting")
        self.session_var.set(f"File: {self.session_path}")
        self.start_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self._append_log(f"Started: {' '.join(command)}")

    def _stop_session(self) -> None:
        if not self.process or self.process.poll() is not None:
            self._set_stopped()
            return
        self.status_var.set("Session: stopping")
        self.capture_var.set("Capture: stopping")
        try:
            os.killpg(self.process.pid, signal.SIGINT)
        except ProcessLookupError:
            self._set_stopped()

    def _new_session(self) -> None:
        if self.process and self.process.poll() is None:
            self._stop_session()
            self.root.after(1000, self._start_session)
            return
        self._start_session()

    def _on_close(self) -> None:
        if self.process and self.process.poll() is None:
            self._stop_session()
            self.root.after(500, self.root.destroy)
            return
        self.root.destroy()

    def _listen_command(self, session_id: str) -> list[str]:
        config = self.user_config
        command = [
            sys.executable,
            "-m",
            "yaa.cli",
            "listen",
            "--session-id",
            session_id,
            "--chunk-seconds",
            str(config.chunk_seconds),
            "--recordings-dir",
            config.recordings_dir,
            "--audio-format",
            config.audio_format,
            "--sessions-dir",
            config.sessions_dir,
            "--silence-mean-threshold-db",
            str(config.silence_mean_threshold_db),
            "--silence-peak-threshold-db",
            str(config.silence_peak_threshold_db),
            "--max-silent-chunks",
            str(config.max_silent_chunks),
            "--stt-backend",
            config.stt_backend,
            "--stt-model",
            config.stt_model,
            "--stt-device",
            config.stt_device,
            "--stt-compute-type",
            config.stt_compute_type,
            "--stt-workers",
            str(config.stt_workers),
            "--target-language",
            config.target_language,
            "--ai-backend",
            config.ai_backend,
            "--ollama-url",
            config.ollama_url,
            "--ollama-model",
            config.ollama_model,
            "--analysis-interval-seconds",
            str(config.analysis_interval_seconds),
            "--analysis-min-new-segments",
            str(config.analysis_min_new_segments),
        ]
        for source in config.sources:
            if source.enabled and source.label and source.name:
                command.extend(["--source", f"{source.label}={source.name}"])
        if config.live_analysis:
            command.append("--live-analysis")
        return command

    def _read_process_output(self) -> None:
        if not self.process or not self.process.stdout:
            return
        for line in self.process.stdout:
            self.output_queue.put(line.rstrip())
        return_code = self.process.wait()
        self.output_queue.put(f"Process exited with code {return_code}")

    def _poll_process_output(self) -> None:
        while True:
            try:
                line = self.output_queue.get_nowait()
            except queue.Empty:
                break
            self._append_log(line)
            self._update_state_from_log(line)
            if line.startswith("Process exited"):
                self._set_stopped()
        self.root.after(200, self._poll_process_output)

    def _poll_session_file(self) -> None:
        if self.session_path and self.session_path.exists():
            markdown = self.session_path.read_text(encoding="utf-8")
            if markdown != self.last_markdown:
                self.last_markdown = markdown
                self._set_text(self.markdown_text, markdown)
                self._set_text(self.transcript_text, _extract_section(markdown, "Transcript"))
                self._set_text(self.analysis_text, _extract_analysis(markdown))
        self.root.after(1000, self._poll_session_file)

    def _update_state_from_log(self, line: str) -> None:
        if line.startswith("Session started"):
            self.capture_var.set("Capture: recording chunks")
        elif line.startswith("Queued ") and "for transcription" in line:
            self.capture_var.set("Capture: audio detected")
            self.stt_var.set(_pending_label("STT: queued", line))
            self.chunk_var.set(f"Last chunk: {_chunk_name(line)}")
        elif line.startswith("Skipped silent chunk"):
            self.capture_var.set("Capture: silence")
            self.stt_var.set("STT: skipped silent chunk")
            self.chunk_var.set(f"Last chunk: {_chunk_name(line)}")
        elif line.startswith("Transcribed "):
            self.stt_var.set(_pending_label("STT: transcribed", line))
            self.chunk_var.set(f"Last chunk: {_chunk_name(line)}")
        elif line.startswith("Queued live analysis"):
            self.ai_var.set("AI: queued analysis")
        elif line.startswith("Updated live analysis"):
            self.ai_var.set("AI: updated")
        elif line.startswith("Live analysis failed"):
            self.ai_var.set("AI: failed")
        elif line.startswith("Stopping"):
            self.status_var.set("Session: stopping")
        elif line.startswith("Process exited"):
            self.status_var.set("Session: idle")
        if line.startswith("LLM usage:"):
            self.tokens_var.set(f"Tokens: {line.removeprefix('LLM usage:').strip()}")

    def _set_stopped(self) -> None:
        self.status_var.set("Session: idle")
        self.capture_var.set("Capture: idle")
        self.stt_var.set("STT: idle")
        self.ai_var.set("AI: idle")
        self.start_button.configure(state="normal")
        self.stop_button.configure(state="disabled")

    def _refresh_sources(self, initial: bool = False) -> None:
        try:
            self.available_sources = list_pactl_sources()
        except Exception as exc:
            self._append_log(f"Could not refresh sources: {exc}") if hasattr(self, "log_text") else None
            self.available_sources = []
        source_names = self._source_names()
        if initial:
            initial_sources = self.user_config.sources or _default_source_rows(self.available_sources)
            for source in initial_sources:
                self._add_source_row(source)
        else:
            for row in self.source_rows:
                row.update_sources(source_names)
            self._append_log("Sources refreshed")

    def _source_names(self) -> list[str]:
        return [source.name for source in self.available_sources]

    def _add_empty_source_row(self) -> None:
        self._add_source_row(SourceSelection(label=f"source{len(self.source_rows) + 1}", name="", enabled=True))

    def _add_source_row(self, selection: SourceSelection) -> None:
        row = SourceRow(self.sources_frame, self._source_names(), selection)
        self.source_rows.append(row)

    def _remove_source_row(self) -> None:
        if not self.source_rows:
            return
        row = self.source_rows.pop()
        row.destroy()

    def _apply_sources_to_config(self) -> None:
        self.user_config.sources = [row.to_selection() for row in self.source_rows]

    def _save_current_config(self, show_message: bool = True) -> None:
        self._apply_sources_to_config()
        path = save_user_config(self.user_config)
        self.config_var.set(f"Config: {path}")
        if show_message:
            self.status_var.set("Session: config saved")

    def _open_settings(self) -> None:
        SettingsDialog(self.root, self.user_config, self._on_settings_saved)

    def _on_settings_saved(self, config: UserConfig) -> None:
        self.user_config = config
        self.sessions_dir = Path(config.sessions_dir)
        self._save_current_config(show_message=False)
        self.status_var.set("Session: settings saved, restart session to apply")

    def _append_log(self, line: str) -> None:
        self.log_text.insert(END, line + "\n")
        self.log_text.see(END)

    def _set_text(self, widget: Text, value: str) -> None:
        widget.delete("1.0", END)
        widget.insert("1.0", value)


class SettingsDialog:
    def __init__(self, root: Tk, config: UserConfig, on_save: object) -> None:
        self.config = replace(config)
        self.on_save = on_save
        self.window = Toplevel(root)
        self.window.title("YAA Settings")
        self.window.geometry("620x620")
        self.vars: dict[str, StringVar | BooleanVar] = {}
        self._build()

    def _build(self) -> None:
        body = Frame(self.window)
        body.pack(fill=BOTH, expand=True, padx=12, pady=12)
        fields = [
            ("target_language", "Target language"),
            ("chunk_seconds", "Chunk seconds"),
            ("audio_format", "Audio format"),
            ("sessions_dir", "Sessions dir"),
            ("recordings_dir", "Recordings dir"),
            ("stt_backend", "STT backend"),
            ("stt_model", "STT model"),
            ("stt_device", "STT device"),
            ("stt_compute_type", "STT compute type"),
            ("stt_workers", "STT workers"),
            ("ai_backend", "AI backend"),
            ("ollama_url", "Ollama URL"),
            ("ollama_model", "Ollama model"),
            ("analysis_interval_seconds", "Analysis interval seconds"),
            ("analysis_min_new_segments", "Analysis min new segments"),
            ("silence_mean_threshold_db", "Silence mean threshold dB"),
            ("silence_peak_threshold_db", "Silence peak threshold dB"),
            ("max_silent_chunks", "Max silent chunks"),
        ]
        for key, label in fields:
            row = Frame(body)
            row.pack(fill=X, pady=3)
            Label(row, text=label, width=28, anchor="w").pack(side=LEFT)
            var = StringVar(value=str(getattr(self.config, key)))
            self.vars[key] = var
            Entry(row, textvariable=var).pack(side=LEFT, fill=X, expand=True)

        live_row = Frame(body)
        live_row.pack(fill=X, pady=8)
        live_var = BooleanVar(value=self.config.live_analysis)
        self.vars["live_analysis"] = live_var
        Checkbutton(live_row, text="Live analysis", variable=live_var).pack(side=LEFT)

        buttons = Frame(self.window)
        buttons.pack(fill=X, padx=12, pady=(0, 12))
        Button(buttons, text="Cancel", command=self.window.destroy).pack(side=RIGHT, padx=(6, 0))
        Button(buttons, text="Save", command=self._save).pack(side=RIGHT)

    def _save(self) -> None:
        try:
            self.config.chunk_seconds = float(self._value("chunk_seconds"))
            self.config.audio_format = self._value("audio_format")
            self.config.sessions_dir = self._value("sessions_dir")
            self.config.recordings_dir = self._value("recordings_dir")
            self.config.stt_backend = self._value("stt_backend")
            self.config.stt_model = self._value("stt_model")
            self.config.stt_device = self._value("stt_device")
            self.config.stt_compute_type = self._value("stt_compute_type")
            self.config.stt_workers = int(self._value("stt_workers"))
            self.config.target_language = self._value("target_language")
            self.config.live_analysis = bool(self.vars["live_analysis"].get())
            self.config.ai_backend = self._value("ai_backend")
            self.config.ollama_url = self._value("ollama_url")
            self.config.ollama_model = self._value("ollama_model")
            self.config.analysis_interval_seconds = float(self._value("analysis_interval_seconds"))
            self.config.analysis_min_new_segments = int(self._value("analysis_min_new_segments"))
            self.config.silence_mean_threshold_db = float(self._value("silence_mean_threshold_db"))
            self.config.silence_peak_threshold_db = float(self._value("silence_peak_threshold_db"))
            self.config.max_silent_chunks = int(self._value("max_silent_chunks"))
        except ValueError as exc:
            messagebox.showerror("YAA", f"Invalid settings: {exc}")
            return
        self.on_save(self.config)
        self.window.destroy()

    def _value(self, key: str) -> str:
        return str(self.vars[key].get()).strip()


def _config_from_args(config: UserConfig, args: argparse.Namespace) -> UserConfig:
    if args.source:
        config.sources = [_parse_source_mapping(value) for value in args.source]
    _override(config, "chunk_seconds", args.chunk_seconds)
    _override(config, "recordings_dir", args.recordings_dir)
    _override(config, "audio_format", args.audio_format)
    _override(config, "sessions_dir", args.sessions_dir)
    _override(config, "stt_backend", args.stt_backend)
    _override(config, "stt_model", args.stt_model)
    _override(config, "stt_device", args.stt_device)
    _override(config, "stt_compute_type", args.stt_compute_type)
    _override(config, "stt_workers", args.stt_workers)
    _override(config, "target_language", args.target_language)
    _override(config, "ai_backend", args.ai_backend)
    _override(config, "ollama_url", args.ollama_url)
    _override(config, "ollama_model", args.ollama_model)
    _override(config, "analysis_interval_seconds", args.analysis_interval_seconds)
    _override(config, "analysis_min_new_segments", args.analysis_min_new_segments)
    _override(config, "silence_mean_threshold_db", args.silence_mean_threshold_db)
    _override(config, "silence_peak_threshold_db", args.silence_peak_threshold_db)
    _override(config, "max_silent_chunks", args.max_silent_chunks)
    if args.live_analysis:
        config.live_analysis = True
    return config


def _override(config: UserConfig, name: str, value: object | None) -> None:
    if value is not None:
        setattr(config, name, str(value) if isinstance(value, Path) else value)


def _parse_source_mapping(value: str) -> SourceSelection:
    if "=" not in value:
        return SourceSelection(label="source", name=value, enabled=True)
    label, name = value.split("=", 1)
    return SourceSelection(label=label.strip(), name=name.strip(), enabled=True)


def _default_source_rows(sources: list[PactlSource]) -> list[SourceSelection]:
    monitor = next((source.name for source in sources if source.name.endswith(".monitor")), "")
    mic = next((source.name for source in sources if not source.name.endswith(".monitor")), "")
    rows = []
    if mic:
        rows.append(SourceSelection(label="mic", name=mic, enabled=True))
    if monitor:
        rows.append(SourceSelection(label="system", name=monitor, enabled=True))
    if not rows:
        rows.append(SourceSelection(label="source1", name="", enabled=True))
    return rows


def _text_widget(parent: Frame) -> Text:
    widget = Text(parent, wrap="word", font=("DejaVu Sans Mono", 10))
    widget.pack(fill=BOTH, expand=True)
    return widget


def _extract_section(markdown: str, title: str) -> str:
    marker = f"## {title}"
    start = markdown.find(marker)
    if start == -1:
        return ""
    start += len(marker)
    next_section = markdown.find("\n## ", start)
    if next_section == -1:
        next_section = len(markdown)
    return markdown[start:next_section].strip()


def _extract_analysis(markdown: str) -> str:
    sections = [
        "Translations / Interpretations",
        "Summaries",
        "Key Points",
        "Action Items",
        "Open Questions",
        "Potential Errors / Clarifications",
        "Private Assistant Feedback",
    ]
    parts = []
    for section in sections:
        value = _extract_section(markdown, section)
        if value:
            parts.append(f"## {section}\n\n{value}")
    return "\n\n".join(parts)


def _pending_label(prefix: str, line: str) -> str:
    if "pending=" not in line:
        return prefix
    pending = line.rsplit("pending=", 1)[-1].split(")", 1)[0]
    return f"{prefix} pending={pending}"


def _chunk_name(line: str) -> str:
    parts = line.split()
    if len(parts) >= 4 and parts[0] == "Skipped":
        return parts[3]
    if len(parts) >= 2:
        return parts[1]
    return "-"
