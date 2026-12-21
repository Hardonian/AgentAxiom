"""Fail-closed contract violations and evidence tamper detection example.

Run directly:
    python examples/tampered_and_failing_run.py
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from agentaxiom import (
    Contract,
    Invocation,
    Scenario,
    Transcript,
    Turn,
    evaluate_contract,
    verify_bundle,
    write_bundle,
)


def main() -> int:
    transcript = Transcript(
        scenario=Scenario("billing-regression", [Turn("user", "Refund invoice INV-9021")]),
        invocation=Invocation(
            model="gemini-2.5-flash",
            region="us-central1",
            structured_output={"answer": "Issued refund"},
            tool_calls=[{"name": "delete_account", "arguments": {"id": "acct-1"}}],
            citations=[{"uri": "https://corp.test.evil.example/fake"}],
            grounding={"grounding_supports": [{"confidence_score": 0.0}]},
            token_usage={"input": 10_000, "output": 500, "cached": 0, "thoughts": 1500},
            latency_ms=3200,
            estimated_cost_usd=0.05,
        ),
    )
    contract = Contract(
        name="strict-billing-gate",
        required_tools=["lookup_invoice"],
        forbidden_tools=["delete_account"],
        require_context_cache=True,
        min_cached_tokens=5000,
        max_thinking_tokens=1000,
        min_grounding_score=0.85,
        allowed_grounding_sources=["https://corp.test"],
        max_latency_ms=2500,
        max_cost_usd=0.01,
    )

    result = evaluate_contract(transcript, contract)
    assert not result.passed, "Expected failing transcript to be rejected"

    with tempfile.TemporaryDirectory() as tmpdir:
        bundle_dir = write_bundle(tmpdir, transcript, result)
        assert verify_bundle(bundle_dir) is True

        # Simulate a single-character tamper on the stored evidence JSON
        evidence_path = Path(bundle_dir) / "evidence.json"
        original = evidence_path.read_text(encoding="utf-8")
        evidence_path.write_text(original.replace('"passed": false', '"passed": true', 1), encoding="utf-8")

        tampered_ok = verify_bundle(bundle_dir)
        assert tampered_ok is False, "Tampered evidence bundle must fail verification"

        print(
            json.dumps(
                {
                    "passed": result.passed,
                    "violation_kinds": sorted({v["kind"] for v in result.violations}),
                    "tampered_bundle_verified": tampered_ok,
                },
                indent=2,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
