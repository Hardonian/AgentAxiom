"""Deterministic cross-model/version regression comparison."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

from .models import Transcript, stable_hash

_ALLOWED_POLICY_KEYS = frozenset(
    {
        "name",
        "compare_structured_output",
        "compare_tool_sequence",
        "compare_safety",
        "compare_citation_domains",
        "max_latency_regression_ratio",
        "max_cost_regression_ratio",
        "ignored_output_paths",
        "normalize_whitespace",
    }
)


def _is_valid_ratio(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0


@dataclass
class ComparisonPolicy:
    name: str = "default"
    compare_structured_output: bool = True
    compare_tool_sequence: bool = True
    compare_safety: bool = True
    compare_citation_domains: bool = False
    max_latency_regression_ratio: float | None = 1.5
    max_cost_regression_ratio: float | None = 1.5
    ignored_output_paths: list[str] = field(default_factory=list)
    normalize_whitespace: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("policy.name must be a non-empty string")
        for bool_field in (
            "compare_structured_output",
            "compare_tool_sequence",
            "compare_safety",
            "compare_citation_domains",
            "normalize_whitespace",
        ):
            if not isinstance(getattr(self, bool_field), bool):
                raise ValueError(f"policy.{bool_field} must be a boolean")
        for ratio_field in ("max_latency_regression_ratio", "max_cost_regression_ratio"):
            ratio = getattr(self, ratio_field)
            if ratio is not None and not _is_valid_ratio(ratio):
                raise ValueError(f"policy.{ratio_field} must be a positive finite number or null")
        if not isinstance(self.ignored_output_paths, list) or not all(
            isinstance(path, str) for path in self.ignored_output_paths
        ):
            raise ValueError("policy.ignored_output_paths must be a list of strings")

    @classmethod
    def from_dict(cls, data: Any) -> ComparisonPolicy:
        """Build and validate a ComparisonPolicy from an untrusted JSON object."""
        if not isinstance(data, dict):
            raise ValueError("comparison policy must be a JSON object")
        extra = set(data) - _ALLOWED_POLICY_KEYS
        if extra:
            raise ValueError(f"comparison policy contains unexpected fields: {sorted(extra)}")
        return cls(**data)


@dataclass
class ComparisonResult:
    policy: str
    equivalent: bool
    regressions: list[dict[str, Any]]
    baseline_evidence_id: str
    candidate_evidence_id: str


def _normalize_whitespace_recursive(value: Any) -> Any:
    if isinstance(value, str):
        return " ".join(value.split())
    if isinstance(value, dict):
        return {k: _normalize_whitespace_recursive(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_normalize_whitespace_recursive(item) for item in value]
    return value


def _drop_paths(value: Any, ignored: list[str]) -> Any:
    value = json.loads(json.dumps(value, default=str))
    for path in ignored:
        current = value
        pieces = [part for part in path.strip("/").split("/") if part]
        for piece in pieces[:-1]:
            if isinstance(current, dict):
                current = current.get(piece, {})
            elif isinstance(current, list) and piece.isdigit() and int(piece) < len(current):
                current = current[int(piece)]
            else:
                current = {}
        if pieces and isinstance(current, dict):
            current.pop(pieces[-1], None)
    return value


def _tool_signature(calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for call in calls:
        if not isinstance(call, dict):
            continue
        fn = call.get("function")
        fn_dict = fn if isinstance(fn, dict) else {}
        result.append(
            {
                "name": call.get("name") or fn_dict.get("name"),
                "arguments": call.get("arguments", fn_dict.get("arguments", {})),
            }
        )
    return result


def _citation_domain(citation: Any) -> str:
    if not isinstance(citation, dict):
        return ""
    uri = citation.get("uri")
    if not isinstance(uri, str) or not uri:
        web = citation.get("web")
        uri = web.get("uri") if isinstance(web, dict) else ""
    if not isinstance(uri, str) or not uri:
        return ""
    parsed = urlparse(uri)
    return (parsed.hostname or parsed.netloc or "").lower()


def compare(baseline: Transcript, candidate: Transcript, policy: ComparisonPolicy | None = None) -> ComparisonResult:
    policy = policy or ComparisonPolicy()
    regressions: list[dict[str, Any]] = []
    if baseline.scenario.prompt_hash != candidate.scenario.prompt_hash:
        regressions.append(
            {
                "kind": "scenario_mismatch",
                "baseline": baseline.scenario.prompt_hash,
                "candidate": candidate.scenario.prompt_hash,
            }
        )
    if policy.compare_structured_output:
        before = _drop_paths(baseline.invocation.structured_output, policy.ignored_output_paths)
        after = _drop_paths(candidate.invocation.structured_output, policy.ignored_output_paths)
        if policy.normalize_whitespace:
            before = _normalize_whitespace_recursive(before)
            after = _normalize_whitespace_recursive(after)
        if stable_hash(before) != stable_hash(after):
            regressions.append({"kind": "structured_output", "baseline": before, "candidate": after})
    if policy.compare_tool_sequence:
        before_tools = _tool_signature(baseline.invocation.tool_calls)
        after_tools = _tool_signature(candidate.invocation.tool_calls)
        if before_tools != after_tools:
            regressions.append({"kind": "tool_sequence", "baseline": before_tools, "candidate": after_tools})
    if policy.compare_safety and baseline.invocation.safety != candidate.invocation.safety:
        regressions.append(
            {"kind": "safety", "baseline": baseline.invocation.safety, "candidate": candidate.invocation.safety}
        )
    if policy.compare_citation_domains:
        before_domains = sorted(_citation_domain(c) for c in baseline.invocation.citations)
        after_domains = sorted(_citation_domain(c) for c in candidate.invocation.citations)
        if before_domains != after_domains:
            regressions.append({"kind": "citation_domains", "baseline": before_domains, "candidate": after_domains})
    for metric, ratio in [
        ("latency_ms", policy.max_latency_regression_ratio),
        ("estimated_cost_usd", policy.max_cost_regression_ratio),
    ]:
        old, new = getattr(baseline.invocation, metric), getattr(candidate.invocation, metric)
        if ratio is not None:
            if not (isinstance(old, (int, float)) and isinstance(new, (int, float))) or not (
                math.isfinite(old) and math.isfinite(new)
            ):
                regressions.append(
                    {"kind": f"{metric}_regression", "baseline": old, "candidate": new, "maximum_ratio": ratio}
                )
            elif old > 0 and new / old > ratio:
                regressions.append(
                    {"kind": f"{metric}_regression", "baseline": old, "candidate": new, "maximum_ratio": ratio}
                )
    return ComparisonResult(policy.name, not regressions, regressions, baseline.evidence_id, candidate.evidence_id)
