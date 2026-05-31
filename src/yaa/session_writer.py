from __future__ import annotations

from pathlib import Path

from yaa.domain import Session


class MarkdownSessionWriter:
    def __init__(self, sessions_dir: Path) -> None:
        self.sessions_dir = sessions_dir

    def write(self, session: Session) -> Path:
        self.sessions_dir.mkdir(parents=True, exist_ok=True)
        path = self.sessions_dir / f"{session.id}.md"
        _atomic_write_text(path, self._render(session))
        return path

    def _render(self, session: Session) -> str:
        lines: list[str] = [
            f"# Session {session.id}",
            "",
            "## Metadata",
            "",
            f"- Created at: {session.created_at.isoformat(timespec='seconds')}",
            f"- Target language: {session.target_language}",
            f"- STT: {session.stt_backend}",
            f"- AI backend: {session.ai_backend}",
        ]
        if session.analysis.usage:
            lines.extend(_usage_lines(session.analysis.usage))
        lines.extend(["", "## Sources", ""])

        if session.sources:
            for source in session.sources:
                description = f" - {source.description}" if source.description else ""
                lines.append(f"- {source.name} ({source.kind}){description}")
        else:
            lines.append("- Not declared")

        lines.extend(["", "## Transcript", ""])
        if session.transcript:
            for segment in session.transcript:
                timestamp = f"{_format_time(segment.start_seconds)}-{_format_time(segment.end_seconds)}"
                language = f" lang={segment.language}" if segment.language else ""
                lines.append(f"- `{timestamp}` **{segment.source}**{language}: {segment.text}")
        else:
            lines.append("_No transcribed segments._")

        lines.extend(
            [
                "",
                "## Translations / Interpretations",
                "",
                _section_text(session.analysis.interpretation, "_No interpretation yet._"),
                "",
                "## Summaries",
                "",
                _analysis_timestamp(session),
                _section_text(session.analysis.summary, "_No summary yet._"),
                "",
                "## Key Points",
                "",
                _section_text(session.analysis.key_points, "_No key points yet._"),
                "",
                "## Action Items",
                "",
                _section_text(session.analysis.action_items, "_No action items yet._"),
                "",
                "## Open Questions",
                "",
                _section_text(session.analysis.open_questions, "_No open questions yet._"),
                "",
                "## Potential Errors / Clarifications",
                "",
                "### Potential Errors",
                "",
                _section_text(session.analysis.potential_errors, "_No potential errors detected yet._"),
                "",
                "### Clarifications",
                "",
                _section_text(session.analysis.clarifications, "_No clarifications yet._"),
                "",
                "## Private Assistant Feedback",
                "",
                _section_text(session.analysis.private_feedback, "_No private feedback yet._"),
                "",
                "## Web Context",
                "",
                "_Pending for MVP 5._",
                "",
            ]
        )
        return "\n".join(lines)


def _format_time(seconds: float) -> str:
    total = max(0, int(seconds))
    minutes, secs = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _section_text(value: str, fallback: str) -> str:
    if isinstance(value, list):
        return "\n".join(f"- {item}" for item in value if str(item).strip()) or fallback
    return str(value).strip() or fallback


def _analysis_timestamp(session: Session) -> str:
    if not session.analysis.updated_at:
        return "_No live analysis yet._"
    return f"_Last updated: {session.analysis.updated_at.isoformat(timespec='seconds')}_\n"


def _usage_lines(usage: object) -> list[str]:
    lines = []
    prompt_tokens = getattr(usage, "prompt_tokens", None)
    completion_tokens = getattr(usage, "completion_tokens", None)
    total_tokens = getattr(usage, "total_tokens", None)
    duration = getattr(usage, "total_duration_seconds", None)
    if prompt_tokens is not None:
        lines.append(f"- LLM prompt tokens: {prompt_tokens}")
    if completion_tokens is not None:
        lines.append(f"- LLM completion tokens: {completion_tokens}")
    if total_tokens is not None:
        lines.append(f"- LLM total tokens: {total_tokens}")
    if duration is not None:
        lines.append(f"- LLM total duration seconds: {duration:.2f}")
    return lines


def _atomic_write_text(path: Path, content: str) -> None:
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(content, encoding="utf-8")
    tmp_path.replace(path)
