from __future__ import annotations

import json
import math
import unicodedata
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
from typing import Any, Literal


class TranscriptValidationError(ValueError):
    """Raised when untrusted transcript data is not safe to evaluate."""


MAX_TURNS = 100
MAX_TEXT_CHARS = 200_000
MAX_TOOL_CALLS = 100

_ALLOWED_TRANSCRIPT_KEYS = frozenset({"schema_version", "scenario", "invocation"})
_ALLOWED_SCENARIO_KEYS = frozenset({"name", "turns", "metadata"})
_ALLOWED_TURN_KEYS = frozenset({"role", "content", "tool_name", "tool_input", "tool_output", "parts"})
_ALLOWED_INVOCATION_KEYS = frozenset(
    {
        "model",
        "region",
        "provider",
        "generation",
        "tools",
        "adk_version",
        "response_text",
        "structured_output",
        "thought_text",
        "tool_calls",
        "citations",
        "grounding",
        "safety",
        "token_usage",
        "latency_ms",
        "estimated_cost_usd",
        "raw_response",
        "request_id",
        "trace_id",
        "labels",
        "timestamp",
    }
)


def _is_finite_non_negative_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


def _is_non_negative_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _canonicalize_for_hash(value: Any) -> Any:
    if isinstance(value, str):
        return unicodedata.normalize("NFC", value)
    if isinstance(value, dict):
        return {
            unicodedata.normalize("NFC", k) if isinstance(k, str) else k: _canonicalize_for_hash(v)
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_canonicalize_for_hash(item) for item in value]
    if isinstance(value, (set, frozenset)):
        normalized = [_canonicalize_for_hash(item) for item in value]
        return sorted(normalized, key=lambda item: json.dumps(item, sort_keys=True, separators=(",", ":"), default=str))
    return value


def stable_hash(value: Any) -> str:
    canonical = _canonicalize_for_hash(value)
    return sha256(json.dumps(canonical, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")).hexdigest()


@dataclass
class Turn:
    role: Literal["system", "user", "assistant", "tool"]
    content: str | None = None
    tool_name: str | None = None
    tool_input: dict[str, Any] | None = None
    tool_output: Any = None
    parts: list[dict[str, Any]] = field(default_factory=list)

    @property
    def effective_text(self) -> str:
        """Returns turn text content, resolving text parts if content is not set."""
        if self.content:
            return self.content
        if self.parts:
            return "\n".join(str(p.get("text", "")) for p in self.parts if isinstance(p, dict) and p.get("text"))
        return ""


@dataclass
class Scenario:
    name: str
    turns: list[Turn]
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def prompt_hash(self) -> str:
        return stable_hash([asdict(turn) for turn in self.turns])


@dataclass
class Invocation:
    model: str
    region: str
    provider: str = "offline"
    generation: dict[str, Any] = field(default_factory=dict)
    tools: list[dict[str, Any]] = field(default_factory=list)
    adk_version: str | None = None
    response_text: str | None = None
    structured_output: Any = None
    thought_text: str | None = None
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    citations: list[dict[str, Any]] = field(default_factory=list)
    grounding: dict[str, Any] = field(default_factory=dict)
    safety: dict[str, Any] = field(default_factory=dict)
    token_usage: dict[str, int] = field(default_factory=dict)
    latency_ms: float = 0.0
    estimated_cost_usd: float = 0.0
    raw_response: dict[str, Any] = field(default_factory=dict)
    request_id: str | None = None
    trace_id: str | None = None
    labels: dict[str, str] = field(default_factory=dict)
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


@dataclass
class Transcript:
    scenario: Scenario
    invocation: Invocation
    schema_version: str = "v1"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def evidence_id(self) -> str:
        """Stable identity for grouping equivalent captured evidence."""
        return stable_hash(
            {
                "prompt": self.scenario.prompt_hash,
                "invocation": self.invocation.model,
                "generation": self.invocation.generation,
            }
        )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Transcript:
        validate_transcript_data(data)
        scenario = Scenario(
            turns=[Turn(**turn) for turn in data["scenario"]["turns"]],
            name=data["scenario"]["name"],
            metadata=data["scenario"].get("metadata", {}),
        )
        return cls(
            scenario=scenario,
            invocation=Invocation(**data["invocation"]),
            schema_version=data.get("schema_version", "v1"),
        )


def validate_transcript_data(data: Any) -> None:
    """Bound and validate untrusted JSON before it becomes a transcript object."""
    if not isinstance(data, dict):
        raise TranscriptValidationError("transcript must be a JSON object")
    extra_top = set(data) - _ALLOWED_TRANSCRIPT_KEYS
    if extra_top:
        raise TranscriptValidationError(f"transcript contains unexpected fields: {sorted(extra_top)}")
    if "schema_version" in data and (not isinstance(data["schema_version"], str) or not data["schema_version"].strip()):
        raise TranscriptValidationError("schema_version must be a non-empty string")
    scenario, invocation = data.get("scenario"), data.get("invocation")
    if not isinstance(scenario, dict) or not isinstance(invocation, dict):
        raise TranscriptValidationError("transcript requires scenario and invocation objects")
    extra_scenario = set(scenario) - _ALLOWED_SCENARIO_KEYS
    if extra_scenario:
        raise TranscriptValidationError(f"scenario contains unexpected fields: {sorted(extra_scenario)}")
    if not isinstance(scenario.get("name"), str) or not scenario["name"].strip():
        raise TranscriptValidationError("scenario.name must be a non-empty string")
    if "metadata" in scenario and not isinstance(scenario["metadata"], dict):
        raise TranscriptValidationError("scenario.metadata must be a JSON object")
    turns = scenario.get("turns")
    if not isinstance(turns, list) or not turns or len(turns) > MAX_TURNS:
        raise TranscriptValidationError(f"scenario.turns must contain 1 to {MAX_TURNS} turns")
    for index, turn in enumerate(turns):
        if not isinstance(turn, dict):
            raise TranscriptValidationError(f"turn {index} must be a JSON object")
        extra_turn = set(turn) - _ALLOWED_TURN_KEYS
        if extra_turn:
            raise TranscriptValidationError(f"turn {index} contains unexpected fields: {sorted(extra_turn)}")
        if turn.get("role") not in {"system", "user", "assistant", "tool"}:
            raise TranscriptValidationError(f"turn {index} has an invalid role")
        if turn.get("content") is not None and (
            not isinstance(turn["content"], str) or len(turn["content"]) > MAX_TEXT_CHARS
        ):
            raise TranscriptValidationError(f"turn {index} content must be text under {MAX_TEXT_CHARS} characters")
        if turn.get("tool_name") is not None and not isinstance(turn["tool_name"], str):
            raise TranscriptValidationError(f"turn {index} tool_name must be a string or null")
        if turn.get("tool_input") is not None and not isinstance(turn["tool_input"], dict):
            raise TranscriptValidationError(f"turn {index} tool_input must be a JSON object or null")
        if "parts" in turn and (
            not isinstance(turn["parts"], list) or not all(isinstance(part, dict) for part in turn["parts"])
        ):
            raise TranscriptValidationError(f"turn {index} parts must be a list of JSON objects")

    extra_invocation = set(invocation) - _ALLOWED_INVOCATION_KEYS
    if extra_invocation:
        raise TranscriptValidationError(f"invocation contains unexpected fields: {sorted(extra_invocation)}")
    for attribute in ("model", "region"):
        if not isinstance(invocation.get(attribute), str) or not invocation[attribute].strip():
            raise TranscriptValidationError(f"invocation.{attribute} must be a non-empty string")
    if "provider" in invocation and (not isinstance(invocation["provider"], str) or not invocation["provider"].strip()):
        raise TranscriptValidationError("invocation.provider must be a non-empty string")
    for text_field in ("response_text", "thought_text"):
        text_value = invocation.get(text_field)
        if text_value is not None and (not isinstance(text_value, str) or len(text_value) > MAX_TEXT_CHARS):
            raise TranscriptValidationError(f"invocation.{text_field} must be text under {MAX_TEXT_CHARS} characters")
    for optional_str_field in ("adk_version", "request_id", "trace_id"):
        str_value = invocation.get(optional_str_field)
        if str_value is not None and not isinstance(str_value, str):
            raise TranscriptValidationError(f"invocation.{optional_str_field} must be a string or null")
    if "timestamp" in invocation and (
        not isinstance(invocation["timestamp"], str) or not invocation["timestamp"].strip()
    ):
        raise TranscriptValidationError("invocation.timestamp must be a non-empty string")
    for dict_field in ("generation", "grounding", "safety", "raw_response"):
        if dict_field in invocation and not isinstance(invocation[dict_field], dict):
            raise TranscriptValidationError(f"invocation.{dict_field} must be a JSON object")
    if "labels" in invocation:
        labels = invocation["labels"]
        if not isinstance(labels, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in labels.items()
        ):
            raise TranscriptValidationError("invocation.labels must map strings to strings")
    for list_field in ("tools", "citations"):
        if list_field in invocation:
            items = invocation[list_field]
            if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
                raise TranscriptValidationError(f"invocation.{list_field} must be a list of JSON objects")
    tool_calls = invocation.get("tool_calls", [])
    if (
        not isinstance(tool_calls, list)
        or len(tool_calls) > MAX_TOOL_CALLS
        or not all(isinstance(call, dict) for call in tool_calls)
    ):
        raise TranscriptValidationError(f"invocation.tool_calls must contain at most {MAX_TOOL_CALLS} call objects")
    if "token_usage" in invocation:
        token_usage = invocation["token_usage"]
        if not isinstance(token_usage, dict) or not all(
            isinstance(k, str) and _is_non_negative_int(v) for k, v in token_usage.items()
        ):
            raise TranscriptValidationError("invocation.token_usage must map strings to non-negative integers")
    for attribute in ("latency_ms", "estimated_cost_usd"):
        value = invocation.get(attribute, 0)
        if not _is_finite_non_negative_number(value):
            raise TranscriptValidationError(f"invocation.{attribute} must be a non-negative finite number")
