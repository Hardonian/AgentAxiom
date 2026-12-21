from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Protocol

from .contracts import Contract, ContractResult, evaluate_contract
from .models import Invocation, Scenario, Transcript


class AgentClient(Protocol):
    def invoke(self, scenario: Scenario) -> Invocation: ...


@dataclass
class ReplayPolicy:
    live_verification: bool = False
    max_live_calls: int = 0
    max_live_cost_usd: float = 0.0
    max_cost_per_call_usd: float = 0.0

    def __post_init__(self) -> None:
        if not isinstance(self.live_verification, bool):
            raise ValueError("live_verification must be a boolean")
        if not isinstance(self.max_live_calls, int) or isinstance(self.max_live_calls, bool) or self.max_live_calls < 0:
            raise ValueError("max_live_calls must be a non-negative integer")
        for field_name in ("max_live_cost_usd", "max_cost_per_call_usd"):
            value = getattr(self, field_name)
            if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value) or value < 0:
                raise ValueError(f"{field_name} must be a non-negative finite number")


class ReplayRunner:
    """Offline replay by default. Live providers must be explicitly permitted."""

    def __init__(self, client: AgentClient | None = None, policy: ReplayPolicy | None = None):
        self.client, self.policy, self.live_calls, self.live_cost = client, policy or ReplayPolicy(), 0, 0.0

    def replay(self, recorded: Transcript, contract: Contract) -> tuple[Transcript, ContractResult]:
        if self.client is None:
            return recorded, evaluate_contract(recorded, contract)
        if not self.policy.live_verification:
            raise PermissionError("live verification is disabled; use recorded evidence or explicitly enable it")
        if self.live_calls >= self.policy.max_live_calls:
            raise PermissionError("live-call budget exhausted")
        if self.policy.max_cost_per_call_usd <= 0:
            raise PermissionError("live replay requires an explicit positive max_cost_per_call_usd")
        if self.live_cost + self.policy.max_cost_per_call_usd > self.policy.max_live_cost_usd:
            raise PermissionError("remaining live-cost budget is smaller than the per-call ceiling")
        invocation = self.client.invoke(recorded.scenario)
        cost = invocation.estimated_cost_usd
        if not isinstance(cost, (int, float)) or isinstance(cost, bool) or not math.isfinite(cost) or cost < 0:
            raise PermissionError("live invocation returned an invalid estimated_cost_usd")
        if self.live_cost + cost > self.policy.max_live_cost_usd:
            raise PermissionError("live-cost budget exceeded")
        self.live_calls += 1
        self.live_cost += cost
        replayed = Transcript(scenario=recorded.scenario, invocation=invocation, schema_version=recorded.schema_version)
        return replayed, evaluate_contract(replayed, contract)
