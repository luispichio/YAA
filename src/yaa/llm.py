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
        analysis = _parse_analysis_json(response)
        analysis.usage = usage
        analysis.raw_response = response
        analysis.source_segment_count = len(transcript)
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
- Write every JSON string value in {target_language}. Do not switch to English unless preserving a quoted command, name, or technical term.
- Return only one valid JSON object. Do not wrap it in Markdown fences. Do not add prose before or after it.
- Do not invent information.
- Separate observed facts from inferences.
- If something is unclear, state the uncertainty briefly.
- Do not answer on behalf of the user.
- Private feedback is only for the user, not for other participants.
- Keep proper names, commands, numbers, and technical terms intact.
- Write concise notes suitable for Markdown.
- Treat possible errors as hypotheses, not facts.
- Audio source labels such as mic or system are capture channels, not speaker names. Do not infer speakers from source labels.
- The transcript is captured in fixed-time chunks, so sentences may be cut at chunk boundaries.
- Do not focus on pronunciation, transcription quality, cut phrases, partial words, or chunking artifacts unless they materially change the meaning.
- Only mention uncertainty when it affects the substantive meaning of the conversation.

Previous live summary:
{previous_summary_section}

Transcript:
{transcript_text}

Return exactly this JSON shape:
{{
  "interpretation": "string",
  "summary": "string",
  "key_points": ["string"],
  "action_items": ["string"],
  "open_questions": ["string"],
  "potential_errors": ["string"],
  "clarifications": ["string"],
  "private_feedback": "string"
}}
"""


def _format_segment(segment: TranscriptSegment) -> str:
    return f"[{segment.start_seconds:.1f}-{segment.end_seconds:.1f}] {segment.text}"


def _parse_analysis_json(text: str) -> SessionAnalysis:
    try:
        data = json.loads(_extract_json_object(text))
        if not isinstance(data, dict):
            raise ValueError("analysis JSON must be an object")
        return SessionAnalysis(
            interpretation=_string_value(data, "interpretation"),
            summary=_string_value(data, "summary"),
            key_points=_list_value(data, "key_points"),
            action_items=_list_value(data, "action_items"),
            open_questions=_list_value(data, "open_questions"),
            potential_errors=_list_value(data, "potential_errors"),
            clarifications=_list_value(data, "clarifications"),
            private_feedback=_string_value(data, "private_feedback"),
            updated_at=datetime.now(),
        )
    except Exception as exc:
        return SessionAnalysis(raw_response=text, parse_error=str(exc), updated_at=datetime.now())


def merge_analysis(previous: SessionAnalysis, incoming: SessionAnalysis) -> SessionAnalysis:
    changed = False
    merged = SessionAnalysis(
        interpretation=previous.interpretation,
        summary=previous.summary,
        key_points=list(previous.key_points),
        action_items=list(previous.action_items),
        open_questions=list(previous.open_questions),
        potential_errors=list(previous.potential_errors),
        clarifications=list(previous.clarifications),
        private_feedback=previous.private_feedback,
        updated_at=previous.updated_at,
        usage=_merge_usage(previous.usage, incoming.usage),
        raw_response=incoming.raw_response or previous.raw_response,
        parse_error=incoming.parse_error,
        source_segment_count=incoming.source_segment_count or previous.source_segment_count,
    )
    for field_name in ("interpretation", "summary", "private_feedback"):
        value = getattr(incoming, field_name).strip()
        if value:
            setattr(merged, field_name, value)
            changed = True
    for field_name in ("key_points", "action_items", "open_questions", "potential_errors", "clarifications"):
        value = [item for item in getattr(incoming, field_name) if str(item).strip()]
        if value:
            setattr(merged, field_name, value)
            changed = True
    if changed:
        merged.updated_at = incoming.updated_at or datetime.now()
    return merged


def _merge_usage(previous: LLMUsage | None, incoming: LLMUsage | None) -> LLMUsage | None:
    if previous is None:
        return incoming
    if incoming is None:
        return previous
    return LLMUsage(
        prompt_tokens=_sum_optional(previous.prompt_tokens, incoming.prompt_tokens),
        completion_tokens=_sum_optional(previous.completion_tokens, incoming.completion_tokens),
        total_tokens=_sum_optional(previous.total_tokens, incoming.total_tokens),
        total_duration_seconds=_sum_optional(previous.total_duration_seconds, incoming.total_duration_seconds),
    )


def _extract_json_object(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        stripped = "\n".join(lines).strip()
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start == -1 or end == -1 or end < start:
        raise ValueError("no JSON object found")
    return stripped[start : end + 1]


def _string_value(data: dict[str, object], key: str) -> str:
    value = data.get(key, "")
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        return "\n".join(str(item).strip() for item in value if str(item).strip())
    return str(value).strip() if value is not None else ""


def _list_value(data: dict[str, object], key: str) -> list[str]:
    value = data.get(key, [])
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def _int_or_none(value: object) -> int | None:
    if isinstance(value, int):
        return value
    return None


def _sum_optional(left: object, right: object) -> object | None:
    if left is None and right is None:
        return None
    return (left or 0) + (right or 0)


def _duration_seconds(value: object) -> float | None:
    if not isinstance(value, int):
        return None
    return value / 1_000_000_000
