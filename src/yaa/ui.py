from __future__ import annotations

import argparse
import json
import os
import queue
import signal
import subprocess
import sys
import threading
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from tkinter import BOTH, END, LEFT, RIGHT, X, BooleanVar, StringVar, messagebox

import customtkinter as ctk

from yaa.audio_capture import PactlSource, list_pactl_sources
from yaa.config import AppConfig
from yaa.user_config import SourceSelection, UserConfig, load_user_config, save_user_config, user_config_path


def run_ui(args: argparse.Namespace) -> None:
    app = YaaTkApp(args)
    app.run()


class SourceRow:
    def __init__(self, parent: ctk.CTkFrame, source_names: list[str], selection: SourceSelection) -> None:
        self.frame = ctk.CTkFrame(parent, fg_color="transparent")
        self.frame.pack(fill=X, pady=2)
        self.enabled_var = BooleanVar(value=selection.enabled)
        self.label_var = StringVar(value=selection.label)
        self.source_var = StringVar(value=selection.name)

        ctk.CTkCheckBox(self.frame, text="", variable=self.enabled_var, width=28).pack(side=LEFT)
        ctk.CTkEntry(self.frame, textvariable=self.label_var, width=110).pack(side=LEFT, padx=(4, 8))
        self.combo = ctk.CTkComboBox(self.frame, variable=self.source_var, values=source_names, width=780)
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
        ctk.set_appearance_mode(self.user_config.appearance_mode)
        ctk.set_default_color_theme(self.user_config.color_theme)
        self.sessions_dir = Path(self.user_config.sessions_dir)
        self.process: subprocess.Popen[str] | None = None
        self.output_queue: queue.Queue[str] = queue.Queue()
        self.session_id: str | None = None
        self.session_path: Path | None = None
        self.session_json_path: Path | None = None
        self.last_markdown = ""
        self.last_json = ""
        self.last_transcript = ""
        self.last_analysis = ""
        self.available_sources: list[PactlSource] = []
        self.source_rows: list[SourceRow] = []
        self.metrics = {
            "chunks_total": 0,
            "chunks_audio": 0,
            "chunks_silent": 0,
            "stt_queued": 0,
            "stt_done": 0,
            "stt_pending": 0,
            "stt_skipped": 0,
            "analysis_queued": 0,
            "analysis_done": 0,
            "analysis_pending": 0,
            "segments": 0,
        }

        self.root = ctk.CTk()
        self.root.title("YAA")
        self.root.geometry("1180x820")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self.status_var = StringVar(value="Session: idle")
        self.session_var = StringVar(value="File: -")
        self.tokens_var = StringVar(value="Tokens: unavailable")
        self.capture_var = StringVar(value="Chunks: 0 total | 0 audio | 0 silent")
        self.stt_var = StringVar(value="STT: 0 queued | 0 done | 0 pending | 0 skipped")
        self.ai_var = StringVar(value="AI: 0 queued | 0 done | 0 pending | 0 segments")
        self.chunk_var = StringVar(value="Last chunk: -")
        self.config_var = StringVar(value=f"Config: {user_config_path()}")

        self._build_layout()
        self._refresh_sources(initial=True)

    def run(self) -> None:
        self._poll_process_output()
        self._poll_session_file()
        self.root.mainloop()

    def _build_layout(self) -> None:
        toolbar = ctk.CTkFrame(self.root, corner_radius=12)
        toolbar.pack(fill=X, padx=12, pady=12)

        self.start_button = ctk.CTkButton(toolbar, text="Start Session", command=self._start_session)
        self.start_button.pack(side=LEFT, padx=(8, 6), pady=8)
        self.stop_button = ctk.CTkButton(toolbar, text="Stop", command=self._stop_session, state="disabled")
        self.stop_button.pack(side=LEFT, padx=(0, 6), pady=8)
        self.new_button = ctk.CTkButton(toolbar, text="New Session", command=self._new_session)
        self.new_button.pack(side=LEFT, padx=(0, 6), pady=8)
        ctk.CTkButton(toolbar, text="Settings", command=self._open_settings).pack(side=LEFT, padx=(0, 6), pady=8)
        ctk.CTkButton(toolbar, text="Save Config", command=self._save_current_config).pack(side=LEFT, padx=(0, 12), pady=8)

        ctk.CTkLabel(toolbar, textvariable=self.status_var).pack(side=LEFT, padx=(0, 12))
        ctk.CTkLabel(toolbar, textvariable=self.tokens_var).pack(side=RIGHT, padx=8)

        sources_panel = ctk.CTkFrame(self.root, corner_radius=12)
        sources_panel.pack(fill=X, padx=12, pady=(0, 10))
        source_header = ctk.CTkFrame(sources_panel, fg_color="transparent")
        source_header.pack(fill=X, padx=10, pady=(10, 4))
        ctk.CTkLabel(source_header, text="Capture sources", font=ctk.CTkFont(weight="bold")).pack(side=LEFT)
        ctk.CTkButton(source_header, text="Refresh Sources", command=self._refresh_sources).pack(side=RIGHT, padx=(6, 0))
        ctk.CTkButton(source_header, text="Remove Last", command=self._remove_source_row).pack(side=RIGHT, padx=(6, 0))
        ctk.CTkButton(source_header, text="Add Source", command=self._add_empty_source_row).pack(side=RIGHT)
        self.sources_frame = ctk.CTkFrame(sources_panel, fg_color="transparent")
        self.sources_frame.pack(fill=X, padx=10, pady=(4, 10))

        metrics = ctk.CTkFrame(self.root, corner_radius=12)
        metrics.pack(fill=X, padx=12, pady=(0, 10))
        for var in (self.capture_var, self.stt_var, self.ai_var, self.chunk_var):
            ctk.CTkLabel(metrics, textvariable=var).pack(side=LEFT, padx=(12, 16), pady=8)

        paths = ctk.CTkFrame(self.root, fg_color="transparent")
        paths.pack(fill=X, padx=12, pady=(0, 8))
        ctk.CTkLabel(paths, textvariable=self.session_var).pack(side=LEFT, padx=(0, 16))
        ctk.CTkLabel(paths, textvariable=self.config_var).pack(side=LEFT)

        tabs = ctk.CTkTabview(self.root, corner_radius=12)
        tabs.pack(fill=BOTH, expand=True, padx=12, pady=(0, 12))
        transcript_frame = tabs.add("Transcript")
        analysis_frame = tabs.add("AI")
        markdown_frame = tabs.add("Markdown")
        logs_frame = tabs.add("Logs")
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
        self.session_json_path = self.sessions_dir / f"{self.session_id}.json"
        self.last_markdown = ""
        self.last_json = ""
        self.last_transcript = ""
        self.last_analysis = ""
        for key in self.metrics:
            self.metrics[key] = 0
        self._replace_text(self.transcript_text, "")
        self._replace_text(self.analysis_text, "")
        self._replace_text(self.markdown_text, "")
        self._replace_text(self.log_text, "")

        command = self._listen_command(self.session_id)
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        self.process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            env=env,
            start_new_session=True,
        )
        threading.Thread(target=self._read_process_output, daemon=True).start()
        self.status_var.set("Session: recording")
        self._refresh_metric_labels()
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
            "-u",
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
            config.llm_base_url,
            "--ollama-model",
            config.llm_model,
            "--analysis-interval-seconds",
            str(config.analysis_interval_seconds),
            "--analysis-min-new-segments",
            str(config.analysis_min_new_segments),
            "--transcript-join-gap-seconds",
            str(config.transcript_join_gap_seconds),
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
        if self.session_json_path and self.session_json_path.exists():
            json_text = self.session_json_path.read_text(encoding="utf-8")
            if json_text != self.last_json:
                self.last_json = json_text
                try:
                    session_data = json.loads(json_text)
                except json.JSONDecodeError:
                    session_data = None
                if isinstance(session_data, dict):
                    transcript = _render_transcript_from_json(session_data)
                    analysis = _render_analysis_from_json(session_data)
                    self._update_text(self.transcript_text, transcript, append_preferred=True, previous=self.last_transcript)
                    self._update_text(self.analysis_text, analysis, previous=self.last_analysis)
                    usage = _usage_from_session_json(session_data)
                    if usage:
                        self.tokens_var.set(_format_tokens_event(usage))
                    self.last_transcript = transcript
                    self.last_analysis = analysis
        if self.session_path and self.session_path.exists():
            markdown = self.session_path.read_text(encoding="utf-8")
            if markdown != self.last_markdown:
                self.last_markdown = markdown
                self._update_text(self.markdown_text, markdown)
        self.root.after(1000, self._poll_session_file)

    def _update_state_from_log(self, line: str) -> None:
        if line.startswith("EVENT "):
            self._update_state_from_event(_parse_event(line))
            return
        if line.startswith("Session started"):
            self.status_var.set("Session: recording")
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
            self.tokens_var.set(_format_usage_line(line))

    def _update_state_from_event(self, event: dict[str, str]) -> None:
        name = event.get("name", "")
        if name == "session_started":
            self.status_var.set("Session: recording")
            if event.get("path"):
                self.session_var.set(f"File: {event['path']}")
        elif name == "chunk_recorded":
            self.metrics["chunks_total"] += 1
            if event.get("has_audio") == "true":
                self.metrics["chunks_audio"] += 1
            else:
                self.metrics["chunks_silent"] += 1
            self.chunk_var.set(
                f"Last chunk: {event.get('label', '-')}-{event.get('index', '-')} "
                f"mean={event.get('mean', '?')} peak={event.get('peak', '?')}"
            )
        elif name == "stt_queued":
            self.metrics["stt_queued"] += 1
            self.metrics["stt_pending"] = _int_event(event, "pending", self.metrics["stt_pending"])
        elif name == "stt_done":
            self.metrics["stt_done"] += 1
            self.metrics["stt_pending"] = _int_event(event, "pending", self.metrics["stt_pending"])
            self.metrics["segments"] = _int_event(event, "transcript_segments", self.metrics["segments"])
        elif name == "stt_skipped_silent":
            self.metrics["stt_skipped"] += 1
        elif name == "analysis_queued":
            self.metrics["analysis_queued"] += 1
            self.metrics["analysis_pending"] = max(0, self.metrics["analysis_queued"] - self.metrics["analysis_done"])
        elif name == "analysis_done":
            self.metrics["analysis_done"] += 1
            self.metrics["analysis_pending"] = max(0, self.metrics["analysis_queued"] - self.metrics["analysis_done"])
            self.metrics["segments"] = _int_event(event, "segment_count", self.metrics["segments"])
            self.tokens_var.set(_format_tokens_event(event))
        elif name == "session_stopping":
            self.status_var.set("Session: stopping")
        self._refresh_metric_labels()

    def _refresh_metric_labels(self) -> None:
        self.capture_var.set(
            f"Chunks: {self.metrics['chunks_total']} total | "
            f"{self.metrics['chunks_audio']} audio | {self.metrics['chunks_silent']} silent"
        )
        self.stt_var.set(
            f"STT: {self.metrics['stt_queued']} queued | {self.metrics['stt_done']} done | "
            f"{self.metrics['stt_pending']} pending | {self.metrics['stt_skipped']} skipped"
        )
        self.ai_var.set(
            f"AI: {self.metrics['analysis_queued']} queued | {self.metrics['analysis_done']} done | "
            f"{self.metrics['analysis_pending']} pending | {self.metrics['segments']} segments"
        )

    def _set_stopped(self) -> None:
        self.status_var.set("Session: idle")
        self._refresh_metric_labels()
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
        ctk.set_appearance_mode(config.appearance_mode)
        self.sessions_dir = Path(config.sessions_dir)
        self._save_current_config(show_message=False)
        self.status_var.set("Session: settings saved, restart session to apply")

    def _append_log(self, line: str) -> None:
        self.log_text.insert(END, line + "\n")
        self.log_text.see(END)

    def _replace_text(self, widget: ctk.CTkTextbox, value: str) -> None:
        widget.delete("1.0", END)
        widget.insert("1.0", value)

    def _update_text(self, widget: ctk.CTkTextbox, value: str, append_preferred: bool = False, previous: str = "") -> None:
        at_bottom = widget.yview()[1] > 0.98
        top = widget.yview()[0]
        if append_preferred and previous and value.startswith(previous):
            widget.insert(END, value[len(previous):])
        else:
            widget.delete("1.0", END)
            widget.insert("1.0", value)
        if at_bottom:
            widget.see(END)
        else:
            widget.yview_moveto(top)


class SettingsDialog:
    AUDIO_FORMATS = ("mp3", "wav")
    STT_BACKENDS = ("faster-whisper", "noop")
    STT_MODELS = {
        "faster-whisper": ("tiny", "base", "small", "medium", "large-v3", "distil-large-v3"),
        "noop": ("noop",),
    }
    STT_DEVICES = ("auto", "cpu", "cuda")
    STT_COMPUTE_TYPES = ("auto", "int8", "float16", "float32")
    AI_BACKENDS = ("ollama", "openai-compatible", "openai", "noop")
    APPEARANCE_MODES = ("dark", "light", "system")
    COLOR_THEMES = ("blue", "green", "dark-blue")

    def __init__(self, root: ctk.CTk, config: UserConfig, on_save: object) -> None:
        self.config = replace(config)
        self.on_save = on_save
        self.window = ctk.CTkToplevel(root)
        self.window.title("YAA Settings")
        self.window.geometry("760x760")
        self.window.minsize(680, 620)
        self.vars: dict[str, StringVar | BooleanVar] = {}
        self._build()

    def _build(self) -> None:
        self.window.grid_rowconfigure(0, weight=1)
        self.window.grid_rowconfigure(1, weight=0)
        self.window.grid_columnconfigure(0, weight=1)

        body = ctk.CTkScrollableFrame(self.window, corner_radius=12)
        body.grid(row=0, column=0, sticky="nsew", padx=12, pady=(12, 8))
        self._add_combo(body, "appearance_mode", "Appearance mode", self.APPEARANCE_MODES)
        self._add_combo(body, "color_theme", "Color theme", self.COLOR_THEMES)
        self._add_entry(body, "target_language", "Target language")
        self._add_entry(body, "sessions_dir", "Sessions dir")
        self._add_entry(body, "recordings_dir", "Recordings dir")
        self._add_numeric(body, "chunk_seconds", "Chunk seconds")
        self._add_combo(body, "audio_format", "Audio format", self.AUDIO_FORMATS)

        self._add_combo(body, "stt_backend", "STT backend", self.STT_BACKENDS, on_change=self._on_stt_backend_changed)
        self.stt_model_combo = self._add_combo(body, "stt_model", "STT model", self._stt_model_values())
        self._add_combo(body, "stt_device", "STT device", self.STT_DEVICES)
        self._add_combo(body, "stt_compute_type", "STT compute type", self.STT_COMPUTE_TYPES)
        self._add_numeric(body, "stt_workers", "STT workers")

        self._add_combo(body, "ai_backend", "AI backend", self.AI_BACKENDS)
        self._add_entry(body, "llm_base_url", "LLM base URL")
        self._add_entry(body, "llm_model", "LLM model")
        self._add_entry(body, "llm_api_key_env", "LLM API key env")
        self._add_numeric(body, "analysis_interval_seconds", "Analysis interval seconds")
        self._add_numeric(body, "analysis_min_new_segments", "Analysis min new segments")
        self._add_numeric(body, "transcript_join_gap_seconds", "Transcript join gap seconds")
        self._add_numeric(body, "silence_mean_threshold_db", "Silence mean threshold dB")
        self._add_numeric(body, "silence_peak_threshold_db", "Silence peak threshold dB")
        self._add_numeric(body, "max_silent_chunks", "Max silent chunks")

        live_row = ctk.CTkFrame(body, fg_color="transparent")
        live_row.pack(fill=X, pady=8)
        live_var = BooleanVar(value=self.config.live_analysis)
        self.vars["live_analysis"] = live_var
        ctk.CTkCheckBox(live_row, text="Live analysis", variable=live_var).pack(side=LEFT, padx=8)

        buttons = ctk.CTkFrame(self.window, fg_color="transparent")
        buttons.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 12))
        ctk.CTkButton(buttons, text="Cancel", command=self.window.destroy).pack(side=RIGHT, padx=(6, 0))
        ctk.CTkButton(buttons, text="Save", command=self._save).pack(side=RIGHT)

    def _add_entry(self, parent: ctk.CTkFrame, key: str, label: str) -> None:
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill=X, pady=2)
        ctk.CTkLabel(row, text=label, width=210, anchor="w").pack(side=LEFT, padx=(8, 6))
        var = StringVar(value=str(getattr(self.config, key)))
        self.vars[key] = var
        ctk.CTkEntry(row, textvariable=var).pack(side=LEFT, fill=X, expand=True, padx=(0, 8))

    def _add_numeric(self, parent: ctk.CTkFrame, key: str, label: str) -> None:
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill=X, pady=2)
        ctk.CTkLabel(row, text=label, width=210, anchor="w").pack(side=LEFT, padx=(8, 6))
        var = StringVar(value=str(getattr(self.config, key)))
        self.vars[key] = var
        ctk.CTkEntry(row, textvariable=var, width=140).pack(side=LEFT)

    def _add_combo(
        self,
        parent: ctk.CTkFrame,
        key: str,
        label: str,
        values: tuple[str, ...],
        on_change: object | None = None,
    ) -> ctk.CTkComboBox:
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill=X, pady=2)
        ctk.CTkLabel(row, text=label, width=210, anchor="w").pack(side=LEFT, padx=(8, 6))
        var = StringVar(value=str(getattr(self.config, key)))
        self.vars[key] = var
        combo = ctk.CTkComboBox(row, variable=var, values=values, command=lambda _value: on_change() if on_change else None)
        combo.pack(side=LEFT, fill=X, expand=True, padx=(0, 8))
        return combo

    def _on_stt_backend_changed(self) -> None:
        values = self._stt_model_values()
        self.stt_model_combo.configure(values=values)
        current = self._value("stt_model")
        if current not in values:
            self.vars["stt_model"].set(values[0])

    def _stt_model_values(self) -> tuple[str, ...]:
        backend = self._value("stt_backend") if "stt_backend" in self.vars else self.config.stt_backend
        return self.STT_MODELS.get(backend, self.STT_MODELS["faster-whisper"])

    def _save(self) -> None:
        try:
            self.config.chunk_seconds = self._float_value("chunk_seconds", minimum=0.001)
            self.config.appearance_mode = self._choice_value("appearance_mode", self.APPEARANCE_MODES)
            self.config.color_theme = self._choice_value("color_theme", self.COLOR_THEMES)
            self.config.audio_format = self._choice_value("audio_format", self.AUDIO_FORMATS)
            self.config.sessions_dir = self._value("sessions_dir")
            self.config.recordings_dir = self._value("recordings_dir")
            self.config.stt_backend = self._choice_value("stt_backend", self.STT_BACKENDS)
            self.config.stt_model = self._choice_value("stt_model", self._stt_model_values())
            self.config.stt_device = self._choice_value("stt_device", self.STT_DEVICES)
            self.config.stt_compute_type = self._choice_value("stt_compute_type", self.STT_COMPUTE_TYPES)
            self.config.stt_workers = self._int_value("stt_workers", minimum=1)
            self.config.target_language = self._value("target_language")
            self.config.live_analysis = bool(self.vars["live_analysis"].get())
            self.config.ai_backend = self._choice_value("ai_backend", self.AI_BACKENDS)
            self.config.llm_base_url = self._value("llm_base_url")
            self.config.llm_model = self._value("llm_model")
            self.config.llm_api_key_env = self._value("llm_api_key_env")
            self.config.analysis_interval_seconds = self._float_value("analysis_interval_seconds", minimum=0.0)
            self.config.analysis_min_new_segments = self._int_value("analysis_min_new_segments", minimum=1)
            self.config.transcript_join_gap_seconds = self._float_value("transcript_join_gap_seconds", minimum=0.0)
            self.config.silence_mean_threshold_db = self._float_value("silence_mean_threshold_db")
            self.config.silence_peak_threshold_db = self._float_value("silence_peak_threshold_db")
            self.config.max_silent_chunks = self._int_value("max_silent_chunks", minimum=0)
            self._validate_required_text()
        except ValueError as exc:
            messagebox.showerror("YAA", f"Invalid settings: {exc}")
            return
        self.on_save(self.config)
        self.window.destroy()

    def _value(self, key: str) -> str:
        return str(self.vars[key].get()).strip()

    def _choice_value(self, key: str, values: tuple[str, ...]) -> str:
        value = self._value(key)
        if value not in values:
            raise ValueError(f"{key} must be one of: {', '.join(values)}")
        return value

    def _float_value(self, key: str, minimum: float | None = None) -> float:
        try:
            value = float(self._value(key))
        except ValueError as exc:
            raise ValueError(f"{key} must be a number") from exc
        if minimum is not None and value < minimum:
            raise ValueError(f"{key} must be >= {minimum}")
        return value

    def _int_value(self, key: str, minimum: int | None = None) -> int:
        try:
            value = int(self._value(key))
        except ValueError as exc:
            raise ValueError(f"{key} must be an integer") from exc
        if minimum is not None and value < minimum:
            raise ValueError(f"{key} must be >= {minimum}")
        return value

    def _validate_required_text(self) -> None:
        if not self.config.target_language:
            raise ValueError("target_language is required")
        if not self.config.sessions_dir:
            raise ValueError("sessions_dir is required")
        if not self.config.recordings_dir:
            raise ValueError("recordings_dir is required")
        if self.config.stt_backend != "noop" and not self.config.stt_model:
            raise ValueError("stt_model is required unless STT backend is noop")
        if self.config.ai_backend != "noop" and not self.config.llm_base_url:
            raise ValueError("llm_base_url is required unless AI backend is noop")
        if self.config.ai_backend != "noop" and not self.config.llm_model:
            raise ValueError("llm_model is required unless AI backend is noop")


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
    if args.ollama_url:
        config.llm_base_url = _ollama_v1_url(args.ollama_url)
    if args.ollama_model:
        config.llm_model = args.ollama_model
    _override(config, "analysis_interval_seconds", args.analysis_interval_seconds)
    _override(config, "analysis_min_new_segments", args.analysis_min_new_segments)
    _override(config, "transcript_join_gap_seconds", args.transcript_join_gap_seconds)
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


def _ollama_v1_url(url: str) -> str:
    stripped = url.rstrip("/")
    if stripped.endswith("/v1"):
        return stripped
    return f"{stripped}/v1"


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


def _text_widget(parent: ctk.CTkFrame) -> ctk.CTkTextbox:
    widget = ctk.CTkTextbox(parent, wrap="word", font=("DejaVu Sans Mono", 12), corner_radius=10)
    widget.pack(fill=BOTH, expand=True, padx=8, pady=8)
    return widget


def _render_transcript_from_json(session: dict[str, object]) -> str:
    transcript = session.get("transcript")
    if not isinstance(transcript, list) or not transcript:
        return "_No transcribed segments._"
    lines = []
    for item in transcript:
        if not isinstance(item, dict):
            continue
        start = _format_time_json(item.get("start_seconds"))
        end = _format_time_json(item.get("end_seconds"))
        source = str(item.get("source", "unknown"))
        text = str(item.get("text", "")).strip()
        language = f" lang={item['language']}" if item.get("language") else ""
        lines.append(f"- `{start}-{end}` **{source}**{language}: {text}")
    return "\n".join(lines) if lines else "_No transcribed segments._"


def _render_analysis_from_json(session: dict[str, object]) -> str:
    analysis = session.get("analysis")
    if not isinstance(analysis, dict):
        return "_No live analysis yet._"
    sections = [
        ("Interpretation", analysis.get("interpretation")),
        ("Summary", analysis.get("summary")),
        ("Key Points", analysis.get("key_points")),
        ("Action Items", analysis.get("action_items")),
        ("Open Questions", analysis.get("open_questions")),
        ("Potential Errors", analysis.get("potential_errors")),
        ("Clarifications", analysis.get("clarifications")),
        ("Private Assistant Feedback", analysis.get("private_feedback")),
    ]
    parts = []
    updated_at = analysis.get("updated_at")
    if updated_at:
        parts.append(f"_Last updated: {updated_at}_")
    for title, value in sections:
        rendered = _render_analysis_value(value)
        if rendered:
            parts.append(f"## {title}\n\n{rendered}")
    parse_error = analysis.get("parse_error")
    if parse_error:
        parts.append(f"## Parse Error\n\n{parse_error}")
    return "\n\n".join(parts) if parts else "_No live analysis yet._"


def _usage_from_session_json(session: dict[str, object]) -> dict[str, str]:
    analysis = session.get("analysis")
    if not isinstance(analysis, dict):
        return {}
    usage = analysis.get("usage")
    if not isinstance(usage, dict):
        return {}
    event = {"name": "usage"}
    if usage.get("prompt_tokens") is not None:
        event["prompt_tokens"] = str(usage["prompt_tokens"])
    if usage.get("completion_tokens") is not None:
        event["completion_tokens"] = str(usage["completion_tokens"])
    if usage.get("total_tokens") is not None:
        event["total_tokens"] = str(usage["total_tokens"])
    if usage.get("total_duration_seconds") is not None:
        event["duration_seconds"] = f"{float(usage['total_duration_seconds']):.2f}"
    return event


def _render_analysis_value(value: object) -> str:
    if isinstance(value, list):
        return "\n".join(f"- {item}" for item in value if str(item).strip())
    if isinstance(value, str):
        return value.strip()
    return ""


def _format_time_json(value: object) -> str:
    try:
        total = max(0, int(float(value)))
    except (TypeError, ValueError):
        total = 0
    minutes, secs = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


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
    start = markdown.find("## Translations / Interpretations")
    if start == -1:
        return ""
    end = markdown.find("\n## Web Context", start)
    if end == -1:
        end = len(markdown)
    return markdown[start:end].strip()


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


def _parse_event(line: str) -> dict[str, str]:
    parts = line.split()
    if len(parts) < 2:
        return {}
    event = {"name": parts[1]}
    for part in parts[2:]:
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        event[key] = value.replace("%20", " ")
    return event


def _int_event(event: dict[str, str], key: str, fallback: int) -> int:
    try:
        return int(event.get(key, ""))
    except ValueError:
        return fallback


def _format_tokens_event(event: dict[str, str]) -> str:
    prompt = event.get("prompt_tokens", "?")
    completion = event.get("completion_tokens", "?")
    total = event.get("total_tokens", "?")
    duration = event.get("duration_seconds")
    suffix = f" / {duration}s" if duration else ""
    return f"Tokens: {prompt} in / {completion} out / {total} total{suffix}"


def _format_usage_line(line: str) -> str:
    event = {"name": "usage"}
    for part in line.removeprefix("LLM usage:").strip().split():
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        if key == "prompt_eval_count":
            event["prompt_tokens"] = value
        elif key == "eval_count":
            event["completion_tokens"] = value
        elif key == "total_tokens":
            event["total_tokens"] = value
        elif key == "total_duration_seconds":
            event["duration_seconds"] = value
    return _format_tokens_event(event)
