"""Happy-path offline contract verification and SHA-256 evidence bundle check.

Run directly:
    python examples/verified_run.py
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from agentaxiom import Contract, Transcript, evaluate_contract, verify_bundle, write_bundle

ROOT = Path(__file__).resolve().parent


def main() -> int:
    transcript = Transcript.from_dict(json.loads((ROOT / "fixture.json").read_text(encoding="utf-8")))
    contract = Contract.from_dict(json.loads((ROOT / "contract.json").read_text(encoding="utf-8")))

    result = evaluate_contract(transcript, contract)
    assert result.passed, f"Expected contract to pass, got violations: {result.violations}"

    with tempfile.TemporaryDirectory() as tmpdir:
        bundle_dir = write_bundle(tmpdir, transcript, result)
        assert verify_bundle(bundle_dir), "Evidence bundle failed SHA-256 verification"
        manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
        print(
            json.dumps(
                {
                    "contract": result.contract,
                    "passed": result.passed,
                    "evidence_id": manifest["evidence_id"],
                    "verified": True,
                },
                indent=2,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
