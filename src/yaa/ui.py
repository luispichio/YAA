from __future__ import annotations

import argparse
import os
import queue
import signal
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
from tkinter import BOTH, END, LEFT, RIGHT, X, Button, Frame, Label, StringVar, Text, Tk, ttk

from yaa.config import AppConfig


def run_ui(args: argparse.Namespace) -> None:
    app = YaaTkApp(args)
    app.run()


class YaaTkApp:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.config = AppConfig.from_env()
        self.sessions_dir = args.sessions_dir or self.config.sessions_dir
        self.process: subprocess.Popen[str] | None = None
        self.output_queue: queue.Queue[str] = queue.Queue()
        self.session_id: str | None = None
        self.session_path: Path | None = None
        self.last_markdown = ""

        self.root = Tk()
        self.root.title("YAA")
        self.root.geometry("1100x760")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self.status_var = StringVar(value="Idle")
        self.session_var = StringVar(value="Session: -")
        self.tokens_var = StringVar(value="Tokens: unavailable")
        self.pending_var = StringVar(value="Pending: -")

        self._build_layout()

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
        self.new_button.pack(side=LEFT, padx=(0, 12))

        Label(toolbar, textvariable=self.status_var).pack(side=LEFT, padx=(0, 12))
        Label(toolbar, textvariable=self.session_var).pack(side=LEFT, padx=(0, 12))
        Label(toolbar, textvariable=self.tokens_var).pack(side=RIGHT)

        metrics = Frame(self.root)
        metrics.pack(fill=X, padx=8, pady=(0, 8))
        Label(metrics, textvariable=self.pending_var).pack(side=LEFT)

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
        self.session_id = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.session_path = self.sessions_dir / f"{self.session_id}.md"
        self.last_markdown = ""
        self._set_text(self.transcript_text, "")
        self._set_text(self.analysis_text, "")
        self._set_text(self.markdown_text, "")
        self._set_text(self.log_text, "")

        command = self._listen_command(self.session_id)
        env = os.environ.copy()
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
        self.status_var.set("Recording")
        self.session_var.set(f"Session: {self.session_id}")
        self.start_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self._append_log(f"Started: {' '.join(command)}")

    def _stop_session(self) -> None:
        if not self.process or self.process.poll() is not None:
            self._set_stopped()
            return
        self.status_var.set("Stopping")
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
        command = [
            sys.executable,
            "-m",
            "yaa.cli",
            "listen",
            "--session-id",
            session_id,
            "--chunk-seconds",
            str(self.args.chunk_seconds),
            "--recordings-dir",
            str(self.args.recordings_dir),
            "--audio-format",
            self.args.audio_format,
            "--silence-mean-threshold-db",
            str(self.args.silence_mean_threshold_db),
            "--silence-peak-threshold-db",
            str(self.args.silence_peak_threshold_db),
            "--max-silent-chunks",
            str(self.args.max_silent_chunks),
        ]
        if self.args.sessions_dir:
            command.extend(["--sessions-dir", str(self.args.sessions_dir)])
        for source in self.args.source:
            command.extend(["--source", source])
        self._append_optional(command, "--stt-backend", self.args.stt_backend)
        self._append_optional(command, "--stt-model", self.args.stt_model)
        self._append_optional(command, "--stt-device", self.args.stt_device)
        self._append_optional(command, "--stt-compute-type", self.args.stt_compute_type)
        self._append_optional(command, "--stt-workers", self.args.stt_workers)
        self._append_optional(command, "--target-language", self.args.target_language)
        self._append_optional(command, "--ai-backend", self.args.ai_backend)
        self._append_optional(command, "--ollama-url", self.args.ollama_url)
        self._append_optional(command, "--ollama-model", self.args.ollama_model)
        self._append_optional(command, "--analysis-interval-seconds", self.args.analysis_interval_seconds)
        self._append_optional(command, "--analysis-min-new-segments", self.args.analysis_min_new_segments)
        if self.args.live_analysis:
            command.append("--live-analysis")
        return command

    def _append_optional(self, command: list[str], flag: str, value: object | None) -> None:
        if value is not None:
            command.extend([flag, str(value)])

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
            self._update_metrics_from_log(line)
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

    def _update_metrics_from_log(self, line: str) -> None:
        if "pending=" in line:
            pending = line.rsplit("pending=", 1)[-1].split(")", 1)[0]
            self.pending_var.set(f"Pending STT: {pending}")
        if "prompt_eval_count" in line or "eval_count" in line:
            self.tokens_var.set(f"Tokens: {line}")

    def _set_stopped(self) -> None:
        self.status_var.set("Idle")
        self.start_button.configure(state="normal")
        self.stop_button.configure(state="disabled")

    def _append_log(self, line: str) -> None:
        self.log_text.insert(END, line + "\n")
        self.log_text.see(END)

    def _set_text(self, widget: Text, value: str) -> None:
        widget.delete("1.0", END)
        widget.insert("1.0", value)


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
