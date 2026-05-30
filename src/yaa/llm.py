from __future__ import annotations

import json
import os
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


class OpenAICompatibleProvider:
    def __init__(self, base_url: str, model: str, api_key_env: str = "YAA_LLM_API_KEY") -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key_env = api_key_env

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
            "messages": [
                {"role": "system", "content": "You analyze observed conversations for private user notes."},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.2,
        }
        data = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        api_key = os.getenv(self.api_key_env, "") if self.api_key_env else ""
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        req = request.Request(
            f"{self.base_url}/chat/completions",
            data=data,
            headers=headers,
            method="POST",
        )
        try:
            with request.urlopen(req, timeout=120) as response:
                body = json.loads(response.read().decode("utf-8"))
        except error.URLError as exc:
            raise RuntimeError(f"LLM request failed: {exc}") from exc
        content = _chat_completion_content(body)
        usage_body = body.get("usage") if isinstance(body, dict) else None
        usage_body = usage_body if isinstance(usage_body, dict) else {}
        usage = LLMUsage(
            prompt_tokens=_int_or_none(usage_body.get("prompt_tokens")),
            completion_tokens=_int_or_none(usage_body.get("completion_tokens")),
            total_tokens=_int_or_none(usage_body.get("total_tokens")),
        )
        if usage.total_tokens is None:
            usage.total_tokens = _sum_optional(usage.prompt_tokens, usage.completion_tokens)
        return content.strip(), usage


def build_llm_provider(
    provider_name: str,
    base_url: str,
    model: str,
    api_key_env: str = "YAA_LLM_API_KEY",
) -> LLMProvider:
    if provider_name == "noop":
        return NoopLLMProvider()
    if provider_name in {"ollama", "openai-compatible", "openai"}:
        return OpenAICompatibleProvider(base_url, model, api_key_env)
    raise ValueError(f"Unsupported AI backend: {provider_name}")


def _chat_completion_content(body: object) -> str:
    if not isinstance(body, dict):
        return ""
    choices = body.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    first = choices[0]
    if not isinstance(first, dict):
        return ""
    message = first.get("message")
    if isinstance(message, dict):
        return str(message.get("content", ""))
    return str(first.get("text", ""))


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
