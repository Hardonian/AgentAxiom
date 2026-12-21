from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from . import __version__
from .comparison import ComparisonPolicy, compare
from .contracts import Contract, evaluate_contract
from .evidence import verify_bundle, write_bundle
from .exports import export_vertex_evaluation
from .minimize import minimize_conversation
from .models import Scenario, Transcript, Turn
from .providers import ProviderError
from .service import main as serve


def _load_json_file(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agentaxiom",
        description="Evidence-first regression and contract testing for Gemini and Vertex AI agents.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", help="evaluate a recorded transcript against a contract offline")
    check.add_argument("transcript", help="Path to transcript JSON")
    check.add_argument("contract", help="Path to contract JSON")
    check.add_argument("--evidence-dir", default="agentaxiom-evidence", help="Evidence output directory")

    verify = sub.add_parser("verify", help="verify SHA-256 integrity of a written evidence bundle")
    verify.add_argument("evidence_dir", help="Path to evidence bundle directory containing manifest.json")

    diff = sub.add_parser("compare", help="compare a baseline transcript against a candidate transcript")
    diff.add_argument("baseline", help="Path to baseline transcript JSON")
    diff.add_argument("candidate", help="Path to candidate transcript JSON")
    diff.add_argument("--policy", help="Optional path to ComparisonPolicy JSON")

    minimize = sub.add_parser("minimize", help="delta-debug a failing multi-turn transcript")
    minimize.add_argument("transcript", help="Path to failing transcript JSON")
    minimize.add_argument("contract", help="Path to contract JSON")
    minimize.add_argument("--output", required=True, help="Output path for minimized transcript JSON")

    record = sub.add_parser("record", help="record a live Gemini / Vertex response to a fixture")
    record.add_argument("--model", default="gemini-2.5-flash", help="Gemini or Vertex AI model name")
    record.add_argument("--prompt", required=True, help="User prompt to send")
    record.add_argument("--output", required=True, help="Path to write the transcript fixture")
    record.add_argument("--project", default=None, help="GCP project ID (enables Vertex AI mode)")
    record.add_argument("--location", default="us-central1", help="GCP location / region")
    record.add_argument("--scenario-name", default="cli-recorded", help="Scenario identifier")

    export_eval = sub.add_parser("export-eval", help="export transcripts to Vertex AI Evaluation format")
    export_eval.add_argument("transcript", help="Path to transcript JSON")
    export_eval.add_argument("--output", required=True, help="Output JSONL path for Vertex AI EvalTask")

    sub.add_parser("serve", help="start the plain-language browser console")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "serve":
        serve()
        return 0

    try:
        if args.command == "check":
            transcript = Transcript.from_dict(_load_json_file(args.transcript))
            contract = Contract.from_dict(_load_json_file(args.contract))
            contract_result = evaluate_contract(transcript, contract)
            write_bundle(args.evidence_dir, transcript, contract_result)
            print(json.dumps({"passed": contract_result.passed, "violations": contract_result.violations}))
            return 0 if contract_result.passed else 1

        if args.command == "verify":
            ok = verify_bundle(args.evidence_dir)
            print(json.dumps({"verified": ok, "evidence_dir": str(args.evidence_dir)}))
            return 0 if ok else 1

        if args.command == "compare":
            baseline = Transcript.from_dict(_load_json_file(args.baseline))
            candidate = Transcript.from_dict(_load_json_file(args.candidate))
            policy = ComparisonPolicy.from_dict(_load_json_file(args.policy)) if args.policy else ComparisonPolicy()
            comparison_result = compare(baseline, candidate, policy)
            print(
                json.dumps({"equivalent": comparison_result.equivalent, "regressions": comparison_result.regressions})
            )
            return 0 if comparison_result.equivalent else 1

        if args.command == "minimize":
            recorded = Transcript.from_dict(_load_json_file(args.transcript))
            contract = Contract.from_dict(_load_json_file(args.contract))
            if evaluate_contract(recorded, contract).passed:
                print(json.dumps({"error": "refusing to minimize a passing transcript"}))
                return 2
            minimized = minimize_conversation(recorded, lambda trace: not evaluate_contract(trace, contract).passed)
            out_path = Path(args.output)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(minimized.to_dict(), indent=2, sort_keys=True), encoding="utf-8")
            print(
                json.dumps(
                    {
                        "turns_before": len(recorded.scenario.turns),
                        "turns_after": len(minimized.scenario.turns),
                        "output": args.output,
                    }
                )
            )
            return 0

        if args.command == "record":
            from .providers import GeminiVertexClient

            client = GeminiVertexClient(
                model=args.model,
                project=args.project,
                location=args.location,
            )
            scenario = Scenario(name=args.scenario_name, turns=[Turn(role="user", content=args.prompt)])
            invocation = client.invoke(scenario)
            transcript = Transcript(scenario=scenario, invocation=invocation)
            out_path = Path(args.output)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(transcript.to_dict(), indent=2, sort_keys=True), encoding="utf-8")
            print(json.dumps({"recorded": args.output, "model": args.model, "tokens": invocation.token_usage}))
            return 0

        if args.command == "export-eval":
            transcript = Transcript.from_dict(_load_json_file(args.transcript))
            out = export_vertex_evaluation(transcript, args.output)
            print(json.dumps({"exported": str(out), "scenario": transcript.scenario.name}))
            return 0
    except (
        OSError,
        UnicodeDecodeError,
        json.JSONDecodeError,
        ValueError,
        TypeError,
        ImportError,
        ProviderError,
    ) as exc:
        print(json.dumps({"error": str(exc)}))
        return 2

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
