from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

from jsonschema import Draft202012Validator

from .models import Transcript, _is_finite_non_negative_number, _is_non_negative_int

_ALLOWED_CONTRACT_KEYS = frozenset(
    {
        "name",
        "output_schema",
        "required_tools",
        "forbidden_tools",
        "tool_argument_schemas",
        "tool_output_schemas",
        "require_citations",
        "allowed_citation_domains",
        "minimum_citations",
        "require_context_cache",
        "min_cached_tokens",
        "max_thinking_tokens",
        "blocked_safety_categories",
        "min_grounding_score",
        "allowed_grounding_sources",
        "allowed_safety_actions",
        "max_latency_ms",
        "max_cost_usd",
    }
)

_BLOCKED_PROBABILITIES = frozenset({"MEDIUM", "HIGH", "HARM_PROBABILITY_MEDIUM", "HARM_PROBABILITY_HIGH"})


class ContractValidationError(ValueError):
    """Raised when a contract is self-contradictory or unsafe to evaluate."""


@dataclass
class Contract:
    name: str
    output_schema: dict[str, Any] | None = None
    required_tools: list[str] = field(default_factory=list)
    forbidden_tools: list[str] = field(default_factory=list)
    tool_argument_schemas: dict[str, dict[str, Any]] = field(default_factory=dict)
    tool_output_schemas: dict[str, dict[str, Any]] = field(default_factory=dict)
    require_citations: bool = False
    allowed_citation_domains: list[str] = field(default_factory=list)
    minimum_citations: int = 0
    require_context_cache: bool = False
    min_cached_tokens: int = 0
    max_thinking_tokens: int | None = None
    blocked_safety_categories: list[str] = field(default_factory=list)
    min_grounding_score: float | None = None
    allowed_grounding_sources: list[str] = field(default_factory=list)
    allowed_safety_actions: list[str] | None = None
    max_latency_ms: float | None = None
    max_cost_usd: float | None = None

    @classmethod
    def from_dict(cls, data: Any) -> Contract:
        """Build and validate a Contract from an untrusted JSON object."""
        if not isinstance(data, dict):
            raise ContractValidationError("contract must be a JSON object")
        extra = set(data) - _ALLOWED_CONTRACT_KEYS
        if extra:
            raise ContractValidationError(f"contract contains unexpected fields: {sorted(extra)}")
        if "name" not in data:
            raise ContractValidationError("contract.name is required")
        contract = cls(**data)
        validate_contract(contract)
        return contract


@dataclass
class ContractResult:
    contract: str
    passed: bool
    violations: list[dict[str, Any]]


def _extract_tool_name(call: Any) -> str | None:
    if not isinstance(call, dict):
        return None
    name = call.get("name")
    if isinstance(name, str):
        return name
    fn = call.get("function")
    if isinstance(fn, dict) and isinstance(fn.get("name"), str):
        return fn["name"]
    return None


def _extract_tool_arguments(call: dict[str, Any]) -> Any:
    if "arguments" in call:
        return call["arguments"]
    fn = call.get("function")
    if isinstance(fn, dict) and "arguments" in fn:
        return fn["arguments"]
    return {}


def _extract_citation_uri(entry: Any) -> str:
    if not isinstance(entry, dict):
        return ""
    direct = entry.get("uri")
    if isinstance(direct, str) and direct:
        return direct
    web = entry.get("web")
    if isinstance(web, dict) and isinstance(web.get("uri"), str) and web["uri"]:
        return web["uri"]
    ret_ctx = entry.get("retrieved_context")
    if isinstance(ret_ctx, dict) and isinstance(ret_ctx.get("uri"), str) and ret_ctx["uri"]:
        return ret_ctx["uri"]
    return ""


def _domain_matches(uri: str, allowed_domains: set[str]) -> bool:
    if not uri:
        return False
    parsed = urlparse(uri)
    if not parsed.scheme or not parsed.netloc:
        return False
    # Reject userinfo (e.g., https://allowed.test@evil.com) to prevent host spoofing.
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        return False
    hostname = (parsed.hostname or "").lower()
    netloc = parsed.netloc.lower()
    return netloc in allowed_domains or hostname in allowed_domains


def _uri_matches_allowed_source(uri: str, allowed_source: str) -> bool:
    if not uri:
        return False
    parsed = urlparse(uri)
    if not parsed.scheme or not parsed.netloc:
        return False
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        return False
    if "://" in allowed_source:
        allowed_parsed = urlparse(allowed_source)
        if not allowed_parsed.scheme or not allowed_parsed.netloc:
            return False
        if parsed.scheme.lower() != allowed_parsed.scheme.lower():
            return False
        if parsed.netloc.lower() != allowed_parsed.netloc.lower():
            return False
        allowed_path = allowed_parsed.path.rstrip("/")
        if not allowed_path:
            return True
        uri_path = parsed.path
        return uri_path == allowed_path or uri_path.startswith(f"{allowed_path}/")
    hostname = (parsed.hostname or "").lower()
    netloc = parsed.netloc.lower()
    target = allowed_source.lower()
    return hostname == target or netloc == target


def _safe_token_int(token_usage: dict[str, Any], key: str) -> int | None:
    if not isinstance(token_usage, dict):
        return None
    val = token_usage.get(key, 0)
    if _is_non_negative_int(val):
        return int(val)
    return None


def evaluate_contract(transcript: Transcript, contract: Contract) -> ContractResult:
    """Deterministically evaluate a recorded transcript against a contract (fail-closed)."""
    validate_contract(contract)
    inv = transcript.invocation
    violations: list[dict[str, Any]] = []

    if contract.output_schema is not None:
        for error in Draft202012Validator(contract.output_schema).iter_errors(inv.structured_output):
            violations.append({"kind": "schema", "path": list(error.path), "message": error.message})

    called = {name for call in inv.tool_calls if (name := _extract_tool_name(call)) is not None}
    for name in contract.required_tools:
        if name not in called:
            violations.append({"kind": "tool_missing", "tool": name})
    for name in contract.forbidden_tools:
        if name in called:
            violations.append({"kind": "tool_forbidden", "tool": name})
    for call in inv.tool_calls:
        if not isinstance(call, dict):
            continue
        name = _extract_tool_name(call)
        schema = contract.tool_argument_schemas.get(name) if name is not None else None
        if schema is not None:
            arguments = _extract_tool_arguments(call)
            for error in Draft202012Validator(schema).iter_errors(arguments):
                violations.append(
                    {"kind": "tool_arguments", "tool": name, "path": list(error.path), "message": error.message}
                )
    for turn in transcript.scenario.turns:
        if turn.role == "tool" and turn.tool_name in contract.tool_output_schemas:
            for error in Draft202012Validator(contract.tool_output_schemas[turn.tool_name]).iter_errors(
                turn.tool_output
            ):
                violations.append(
                    {"kind": "tool_output", "tool": turn.tool_name, "path": list(error.path), "message": error.message}
                )

    if contract.require_citations and not inv.citations:
        violations.append({"kind": "grounding", "message": "response has no citations"})
    if len(inv.citations) < contract.minimum_citations:
        violations.append(
            {"kind": "citation_count", "actual": len(inv.citations), "minimum": contract.minimum_citations}
        )
    if contract.allowed_citation_domains:
        allowed_domains = {domain.lower() for domain in contract.allowed_citation_domains}
        for citation in inv.citations:
            uri = _extract_citation_uri(citation)
            if not _domain_matches(uri, allowed_domains):
                violations.append(
                    {"kind": "citation_domain", "uri": uri, "allowed": sorted(contract.allowed_citation_domains)}
                )

    if contract.allowed_grounding_sources:
        allowed_sources = set(contract.allowed_grounding_sources)
        raw_chunks = inv.grounding.get("grounding_chunks", []) if isinstance(inv.grounding, dict) else []
        grounding_chunks = raw_chunks if isinstance(raw_chunks, list) else []
        all_chunks = list(inv.citations) + list(grounding_chunks)
        for chunk in all_chunks:
            if not isinstance(chunk, dict):
                violations.append(
                    {
                        "kind": "grounding_source",
                        "source": "",
                        "allowed": sorted(allowed_sources),
                        "message": "malformed grounding chunk",
                    }
                )
                continue
            ret_ctx = chunk.get("retrieved_context")
            ret_ctx_dict = ret_ctx if isinstance(ret_ctx, dict) else {}
            uri = _extract_citation_uri(chunk)
            datastore_raw = ret_ctx_dict.get("rag_corpus_id") or chunk.get("datastore_id") or ""
            datastore = datastore_raw if isinstance(datastore_raw, str) else ""
            if not uri and not datastore:
                violations.append(
                    {
                        "kind": "grounding_source",
                        "source": "",
                        "allowed": sorted(allowed_sources),
                        "message": "grounding chunk has no attributable URI or datastore",
                    }
                )
                continue
            matched = any(
                (uri and _uri_matches_allowed_source(uri, allowed_source))
                or (datastore and datastore == allowed_source)
                for allowed_source in allowed_sources
            )
            if not matched:
                violations.append(
                    {"kind": "grounding_source", "source": uri or datastore, "allowed": sorted(allowed_sources)}
                )

    if contract.min_grounding_score is not None:
        supports = inv.grounding.get("grounding_supports") if isinstance(inv.grounding, dict) else None
        if not isinstance(supports, list) or not supports:
            violations.append(
                {
                    "kind": "grounding_score",
                    "actual": None,
                    "minimum": contract.min_grounding_score,
                    "message": "response has no grounding supports to verify",
                }
            )
        else:
            for support in supports:
                if not isinstance(support, dict):
                    violations.append(
                        {
                            "kind": "grounding_score",
                            "actual": None,
                            "minimum": contract.min_grounding_score,
                            "message": "grounding support entry is not a JSON object",
                        }
                    )
                    continue
                if "confidence_score" in support and support["confidence_score"] is not None:
                    score = support["confidence_score"]
                else:
                    score = support.get("score")
                if not isinstance(score, (int, float)) or isinstance(score, bool) or not math.isfinite(score):
                    violations.append(
                        {
                            "kind": "grounding_score",
                            "actual": score,
                            "minimum": contract.min_grounding_score,
                            "message": "grounding support is missing a valid numeric confidence score",
                        }
                    )
                elif score < contract.min_grounding_score:
                    violations.append(
                        {"kind": "grounding_score", "actual": score, "minimum": contract.min_grounding_score}
                    )

    cached_tokens = _safe_token_int(inv.token_usage, "cached")
    if contract.require_context_cache and (cached_tokens is None or cached_tokens <= 0):
        violations.append(
            {"kind": "context_cache", "message": "expected context cache hit but cached token count is 0"}
        )
    if contract.min_cached_tokens > 0 and (cached_tokens is None or cached_tokens < contract.min_cached_tokens):
        violations.append(
            {
                "kind": "cached_tokens",
                "actual": cached_tokens,
                "minimum": contract.min_cached_tokens,
            }
        )

    thoughts_tokens = _safe_token_int(inv.token_usage, "thoughts")
    if contract.max_thinking_tokens is not None and (
        thoughts_tokens is None or thoughts_tokens > contract.max_thinking_tokens
    ):
        violations.append(
            {
                "kind": "thinking_budget",
                "actual": thoughts_tokens,
                "maximum": contract.max_thinking_tokens,
            }
        )

    if contract.blocked_safety_categories:
        blocked_cats = set(contract.blocked_safety_categories)
        ratings = inv.safety.get("ratings", []) if isinstance(inv.safety, dict) else []
        if isinstance(ratings, list):
            for rating in ratings:
                if not isinstance(rating, dict):
                    continue
                cat = rating.get("category")
                prob = rating.get("probability")
                prob_norm = prob.upper() if isinstance(prob, str) else None
                blocked = bool(rating.get("blocked", False))
                if cat in blocked_cats and (blocked or prob_norm in _BLOCKED_PROBABILITIES):
                    violations.append({"kind": "safety_category", "category": cat, "probability": prob})

    action = inv.safety.get("action") if isinstance(inv.safety, dict) else None
    if contract.allowed_safety_actions is not None and action not in contract.allowed_safety_actions:
        violations.append({"kind": "safety", "actual": action, "allowed": contract.allowed_safety_actions})

    if contract.max_latency_ms is not None and (
        not _is_finite_non_negative_number(inv.latency_ms) or inv.latency_ms > contract.max_latency_ms
    ):
        violations.append({"kind": "latency_budget", "actual": inv.latency_ms, "maximum": contract.max_latency_ms})

    if contract.max_cost_usd is not None and (
        not _is_finite_non_negative_number(inv.estimated_cost_usd) or inv.estimated_cost_usd > contract.max_cost_usd
    ):
        violations.append({"kind": "cost_budget", "actual": inv.estimated_cost_usd, "maximum": contract.max_cost_usd})

    return ContractResult(contract=contract.name, passed=not violations, violations=violations)


def validate_contract(contract: Contract) -> None:
    if not isinstance(contract.name, str) or not contract.name.strip():
        raise ContractValidationError("contract.name must be a non-empty string")
    if not isinstance(contract.require_citations, bool):
        raise ContractValidationError("contract.require_citations must be a boolean")
    if not isinstance(contract.require_context_cache, bool):
        raise ContractValidationError("contract.require_context_cache must be a boolean")
    list_attributes = (
        "required_tools",
        "forbidden_tools",
        "allowed_citation_domains",
        "blocked_safety_categories",
        "allowed_grounding_sources",
    )
    for attribute in list_attributes:
        values = getattr(contract, attribute)
        if not isinstance(values, list) or not all(isinstance(value, str) and value.strip() for value in values):
            raise ContractValidationError(f"contract.{attribute} must be a list of non-empty strings")
    overlap = set(contract.required_tools) & set(contract.forbidden_tools)
    if overlap:
        raise ContractValidationError(f"tools cannot be both required and forbidden: {sorted(overlap)}")
    if contract.allowed_safety_actions is not None and (
        not isinstance(contract.allowed_safety_actions, list)
        or not all(isinstance(action, str) and action.strip() for action in contract.allowed_safety_actions)
    ):
        raise ContractValidationError("contract.allowed_safety_actions must be a list of non-empty strings or null")
    for attribute in ("tool_argument_schemas", "tool_output_schemas"):
        values = getattr(contract, attribute)
        if not isinstance(values, dict) or not all(
            isinstance(name, str) and isinstance(schema, dict) for name, schema in values.items()
        ):
            raise ContractValidationError(f"contract.{attribute} must map tool names to JSON Schema objects")
    for limit in (contract.max_latency_ms, contract.max_cost_usd):
        if limit is not None and not _is_finite_non_negative_number(limit):
            raise ContractValidationError("contract budgets must be non-negative finite numbers")
    if not _is_non_negative_int(contract.minimum_citations):
        raise ContractValidationError("contract.minimum_citations must be a non-negative integer")
    if not _is_non_negative_int(contract.min_cached_tokens):
        raise ContractValidationError("contract.min_cached_tokens must be a non-negative integer")
    if contract.max_thinking_tokens is not None and not _is_non_negative_int(contract.max_thinking_tokens):
        raise ContractValidationError("contract.max_thinking_tokens must be a non-negative integer or null")
    if contract.min_grounding_score is not None and (
        not _is_finite_non_negative_number(contract.min_grounding_score) or contract.min_grounding_score > 1.0
    ):
        raise ContractValidationError(
            "contract.min_grounding_score must be a finite number between 0.0 and 1.0 or null"
        )
    schemas = [contract.output_schema, *contract.tool_argument_schemas.values(), *contract.tool_output_schemas.values()]
    for schema in schemas:
        if schema is not None:
            if not isinstance(schema, dict):
                raise ContractValidationError("contract schemas must be JSON objects")
            try:
                Draft202012Validator.check_schema(schema)
            except Exception as exc:
                raise ContractValidationError(f"contract includes an invalid JSON Schema: {exc}") from exc
