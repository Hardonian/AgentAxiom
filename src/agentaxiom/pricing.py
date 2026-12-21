"""Explicit, versioned cost estimation; no hidden or remotely fetched pricing."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def _validate_non_negative_rate(name: str, value: Any) -> None:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be a non-negative finite number")


@dataclass
class ModelPricing:
    input_per_million_usd: float
    output_per_million_usd: float
    cached_read_per_million_usd: float = 0.0
    thinking_per_million_usd: float | None = None
    effective_date: str | None = None
    source: str | None = None

    def __post_init__(self) -> None:
        _validate_non_negative_rate("input_per_million_usd", self.input_per_million_usd)
        _validate_non_negative_rate("output_per_million_usd", self.output_per_million_usd)
        _validate_non_negative_rate("cached_read_per_million_usd", self.cached_read_per_million_usd)
        if self.thinking_per_million_usd is not None:
            _validate_non_negative_rate("thinking_per_million_usd", self.thinking_per_million_usd)


@dataclass
class PricingCatalog:
    rates: dict[str, ModelPricing] = field(default_factory=dict)
    version: str = "user-supplied"
    effective_date: str | None = None
    approval_status: str | None = None

    @classmethod
    def from_json(cls, path: str | Path) -> PricingCatalog:
        """Loads a catalog file; unknown rate keys fail loudly instead of silently dropping."""
        data: Any = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("pricing catalog must be a JSON object")
        raw_rates = data.get("rates", {})
        if not isinstance(raw_rates, dict):
            raise ValueError("pricing catalog 'rates' must be a JSON object")
        rates: dict[str, ModelPricing] = {}
        for name, spec in raw_rates.items():
            if not isinstance(name, str) or not isinstance(spec, dict):
                raise ValueError("each pricing catalog rate must map a model name to an object")
            rates[name] = ModelPricing(**spec)
        return cls(
            rates=rates,
            version=data.get("version", "user-supplied"),
            effective_date=data.get("effective_date"),
            approval_status=data.get("approval_status"),
        )

    @classmethod
    def bundled(cls, name: str = "gemini-catalog-2026-10") -> PricingCatalog:
        """Loads a bundled pricing catalog included with AgentAxiom."""
        from .catalogs import get_catalog_data

        data = get_catalog_data(name)
        rates = {model_name: ModelPricing(**spec) for model_name, spec in data.get("rates", {}).items()}
        return cls(
            rates=rates,
            version=data.get("version", "bundled"),
            effective_date=data.get("effective_date"),
            approval_status=data.get("approval_status"),
        )

    def estimate(self, model: str, usage: dict[str, int]) -> float:
        """Returns zero for unknown models: caller must never treat it as a quote."""
        rate = self.rates.get(model)
        if not rate:
            return 0.0
        for token_key in ("input", "output", "cached", "thoughts"):
            raw = usage.get(token_key, 0)
            if not isinstance(raw, int) or isinstance(raw, bool) or raw < 0:
                raise ValueError(f"token usage '{token_key}' must be a non-negative integer")
        input_tokens = usage.get("input", 0)
        output_tokens = usage.get("output", 0)
        cached_tokens = usage.get("cached", 0)
        thinking_tokens = usage.get("thoughts", 0)

        # In Gemini / Vertex AI, cached tokens are charged at the cached rate.
        standard_input = max(0, input_tokens - cached_tokens) if cached_tokens else input_tokens
        input_cost = standard_input * rate.input_per_million_usd
        cached_cost = cached_tokens * rate.cached_read_per_million_usd

        thinking_rate = (
            rate.thinking_per_million_usd if rate.thinking_per_million_usd is not None else rate.output_per_million_usd
        )
        standard_output = max(0, output_tokens - thinking_tokens) if thinking_tokens else output_tokens
        output_cost = standard_output * rate.output_per_million_usd + thinking_tokens * thinking_rate

        return round((input_cost + cached_cost + output_cost) / 1_000_000, 8)
