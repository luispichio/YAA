from __future__ import annotations

import json
from datetime import datetime
from typing import Protocol
from urllib import error, request

from yaa.domain import LLMUsage, SessionAnalysis, TranscriptSegment


class LLMProvider(Protocol):
    def analyze_transcript(
        self,
        transcript: list[TranscriptSegment],
        target_language: str,
        previous_summary: str = "",
    ) -> SessionAnalysis:
        pass


class NoopLLMProvider:
    def analyze_transcript(
        self,
        transcript: list[TranscriptSegment],
        target_language: str,
        previous_summary: str = "",
    ) -> SessionAnalysis:
        return SessionAnalysis(
            summary=f"Noop analysis received {len(transcript)} transcript segments.",
            updated_at=datetime.now(),
        )


class OllamaProvider:
    def __init__(self, base_url: str, model: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model

    def analyze_transcript(
        self,
        transcript: list[TranscriptSegment],
        target_language: str,
        previous_summary: str = "",
    ) -> SessionAnalysis:
        prompt = _build_live_analysis_prompt(transcript, target_language, previous_summary)
        response, usage = self._generate(prompt)
        analysis = _parse_analysis_sections(response)
        analysis.usage = usage
        return analysis

    def _generate(self, prompt: str) -> tuple[str, LLMUsage]:
        payload = {
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            "options": {
                "temperature": 0.2,
            },
        }
        data = json.dumps(payload).encode("utf-8")
        req = request.Request(
            f"{self.base_url}/api/generate",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with request.urlopen(req, timeout=120) as response:
                body = json.loads(response.read().decode("utf-8"))
        except error.URLError as exc:
            raise RuntimeError(f"Ollama request failed: {exc}") from exc
        usage = LLMUsage(
            prompt_tokens=_int_or_none(body.get("prompt_eval_count")),
            completion_tokens=_int_or_none(body.get("eval_count")),
            total_tokens=_sum_optional(body.get("prompt_eval_count"), body.get("eval_count")),
            total_duration_seconds=_duration_seconds(body.get("total_duration")),
        )
        return str(body.get("response", "")).strip(), usage


def build_llm_provider(provider_name: str, ollama_url: str, ollama_model: str) -> LLMProvider:
    if provider_name == "noop":
        return NoopLLMProvider()
    if provider_name == "ollama":
        return OllamaProvider(ollama_url, ollama_model)
    raise ValueError(f"Unsupported AI backend: {provider_name}")


def _build_live_analysis_prompt(
    transcript: list[TranscriptSegment],
    target_language: str,
    previous_summary: str,
) -> str:
    transcript_text = "\n".join(_format_segment(segment) for segment in transcript)
    previous_summary_section = previous_summary.strip() or "No previous summary."
    return f"""Analyze this observed conversation transcript.

Output language: {target_language}.

Rules:
- Do not invent information.
- Separate observed facts from inferences.
- If something is unclear, state the uncertainty briefly.
- Do not answer on behalf of the user.
- Private feedback is only for the user, not for other participants.
- Keep proper names, commands, numbers, and technical terms intact.
- Write concise notes suitable for Markdown.
- Treat possible errors as hypotheses, not facts.

Previous live summary:
{previous_summary_section}

Transcript:
{transcript_text}

Return exactly these Markdown sections and no extra preamble:
## Interpretation
## Live Summary
## Key Points
## Action Items
## Open Questions
## Potential Errors
## Clarifications
## Private Assistant Feedback
"""


def _format_segment(segment: TranscriptSegment) -> str:
    return f"[{segment.start_seconds:.1f}-{segment.end_seconds:.1f}] {segment.source}: {segment.text}"


def _parse_analysis_sections(text: str) -> SessionAnalysis:
    sections = {
        "Interpretation": "",
        "Live Summary": "",
        "Key Points": "",
        "Action Items": "",
        "Open Questions": "",
        "Potential Errors": "",
        "Clarifications": "",
        "Private Assistant Feedback": "",
    }
    current: str | None = None
    buffers: dict[str, list[str]] = {key: [] for key in sections}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if line.startswith("## "):
            title = line[3:].strip()
            current = title if title in sections else None
            continue
        if current:
            buffers[current].append(raw_line)

    values = {key: "\n".join(value).strip() for key, value in buffers.items()}
    if not any(values.values()) and text.strip():
        values["Live Summary"] = text.strip()

    return SessionAnalysis(
        interpretation=values["Interpretation"],
        summary=values["Live Summary"],
        key_points=values["Key Points"],
        action_items=values["Action Items"],
        open_questions=values["Open Questions"],
        potential_errors=values["Potential Errors"],
        clarifications=values["Clarifications"],
        private_feedback=values["Private Assistant Feedback"],
        updated_at=datetime.now(),
    )


def _int_or_none(value: object) -> int | None:
    if isinstance(value, int):
        return value
    return None


def _sum_optional(left: object, right: object) -> int | None:
    left_int = _int_or_none(left)
    right_int = _int_or_none(right)
    if left_int is None and right_int is None:
        return None
    return (left_int or 0) + (right_int or 0)


def _duration_seconds(value: object) -> float | None:
    if not isinstance(value, int):
        return None
    return value / 1_000_000_000
