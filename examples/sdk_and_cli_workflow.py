"""Programmatic SDK (record_gemini + compare + PricingCatalog) and CLI workflow.

Runs completely offline using a deterministic stub Gemini client.

Run directly:
    python examples/sdk_and_cli_workflow.py
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

from agentaxiom import (
    ComparisonPolicy,
    Contract,
    PricingCatalog,
    compare,
    record_gemini,
)
from agentaxiom.cli import main as cli_main


class _OfflineStubResponse:
    def __init__(self, text: str, cached_tokens: int) -> None:
        self.text = text
        self._cached_tokens = cached_tokens

    def model_dump(self, exclude_none: bool = True) -> dict[str, Any]:
        return {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {"text": self.text},
                            {"function_call": {"name": "lookup_invoice", "args": {"id": "INV-9021"}}},
                        ]
                    },
                    "grounding_metadata": {
                        "grounding_chunks": [{"uri": "https://finance.corp.test/inv-9021"}],
                        "grounding_supports": [{"confidence_score": 0.94}],
                    },
                    "safety_ratings": [],
                }
            ],
            "usage_metadata": {
                "prompt_token_count": 6000,
                "candidates_token_count": 120,
                "total_token_count": 6120,
                "cached_content_token_count": self._cached_tokens,
            },
        }


class _OfflineStubClient:
    location = "us-central1"

    class _Models:
        def generate_content(self, *, model: str, contents: Any, config: Any = None) -> _OfflineStubResponse:
            return _OfflineStubResponse('{"invoice": "INV-9021", "balance_usd": 42.5}', cached_tokens=5500)

    def __init__(self) -> None:
        self.models = self._Models()


def main() -> int:
    catalog = PricingCatalog.bundled()
    stub_client = _OfflineStubClient()

    with record_gemini(stub_client, scenario_name="billing-sdk-demo", pricing=catalog) as rec:
        stub_client.models.generate_content(
            model="gemini-2.5-flash",
            contents="Lookup invoice INV-9021 and return balance JSON.",
            config={"response_mime_type": "application/json"},
        )

    baseline = rec.transcript
    comparison = compare(baseline, baseline, ComparisonPolicy(compare_citation_domains=True))
    assert comparison.equivalent

    contract = Contract(
        name="billing-contract",
        output_schema={"type": "object", "required": ["invoice", "balance_usd"]},
        required_tools=["lookup_invoice"],
        require_context_cache=True,
        min_cached_tokens=5000,
        min_grounding_score=0.9,
        allowed_grounding_sources=["finance.corp.test"],
    )

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        fixture_path = tmp / "fixture.json"
        contract_path = tmp / "contract.json"
        evidence_dir = tmp / "evidence"
        eval_jsonl = tmp / "eval.jsonl"

        fixture_path.write_text(json.dumps(baseline.to_dict(), indent=2), encoding="utf-8")
        contract_path.write_text(json.dumps(contract.__dict__, indent=2), encoding="utf-8")

        assert cli_main(["check", str(fixture_path), str(contract_path), "--evidence-dir", str(evidence_dir)]) == 0
        assert cli_main(["verify", str(evidence_dir)]) == 0
        assert cli_main(["compare", str(fixture_path), str(fixture_path)]) == 0
        assert cli_main(["export-eval", str(fixture_path), "--output", str(eval_jsonl)]) == 0
        assert eval_jsonl.is_file()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
