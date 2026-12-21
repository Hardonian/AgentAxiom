from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from agentaxiom import Invocation, ProviderError, Scenario, Transcript, Turn, __version__
from agentaxiom.cli import main as cli_main

ROOT = Path(__file__).parents[1]


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "agentaxiom.cli", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def test_cli_help_and_version() -> None:
    help_proc = _run_cli("--help")
    assert help_proc.returncode == 0
    assert "agentaxiom" in help_proc.stdout
    for subcmd in ("check", "verify", "compare", "minimize", "record", "export-eval", "serve"):
        assert subcmd in help_proc.stdout

    ver_proc = _run_cli("--version")
    assert ver_proc.returncode == 0
    assert __version__ in ver_proc.stdout


def test_cli_check_and_verify_happy_and_tampered_paths(tmp_path: Path) -> None:
    evidence_dir = tmp_path / "evidence"
    check_proc = _run_cli(
        "check",
        str(ROOT / "examples" / "fixture.json"),
        str(ROOT / "examples" / "contract.json"),
        "--evidence-dir",
        str(evidence_dir),
    )
    assert check_proc.returncode == 0
    payload = json.loads(check_proc.stdout)
    assert payload == {"passed": True, "violations": []}

    verify_ok = _run_cli("verify", str(evidence_dir))
    assert verify_ok.returncode == 0
    assert json.loads(verify_ok.stdout)["verified"] is True

    # Tamper with evidence.json -> verify must exit non-zero
    ev_file = evidence_dir / "evidence.json"
    ev_file.write_text(ev_file.read_text(encoding="utf-8") + " ", encoding="utf-8")
    verify_bad = _run_cli("verify", str(evidence_dir))
    assert verify_bad.returncode == 1
    assert json.loads(verify_bad.stdout)["verified"] is False


def test_cli_check_failing_contract_returns_exit_code_1(tmp_path: Path) -> None:
    strict_contract = tmp_path / "strict.json"
    strict_contract.write_text(json.dumps({"name": "fail-gate", "required_tools": ["nonexistent_tool"]}), "utf-8")
    evidence_dir = tmp_path / "fail-evidence"

    proc = _run_cli(
        "check",
        str(ROOT / "examples" / "fixture.json"),
        str(strict_contract),
        "--evidence-dir",
        str(evidence_dir),
    )
    assert proc.returncode == 1
    data = json.loads(proc.stdout)
    assert data["passed"] is False
    assert data["violations"][0]["kind"] == "tool_missing"
    assert (evidence_dir / "manifest.json").is_file()


def test_cli_handles_missing_files_malformed_json_and_invalid_utf8_cleanly(tmp_path: Path) -> None:
    # Missing file
    missing = _run_cli("check", str(tmp_path / "nope.json"), str(ROOT / "examples" / "contract.json"))
    assert missing.returncode == 2
    assert "error" in json.loads(missing.stdout)

    # Malformed JSON
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{broken", encoding="utf-8")
    proc_bad = _run_cli("check", str(bad_json), str(ROOT / "examples" / "contract.json"))
    assert proc_bad.returncode == 2
    assert "error" in json.loads(proc_bad.stdout)

    # Invalid UTF-8 bytes
    bad_utf8 = tmp_path / "bad_utf8.json"
    bad_utf8.write_bytes(b"\xff\xfe\xfd")
    proc_utf8 = _run_cli("check", str(bad_utf8), str(ROOT / "examples" / "contract.json"))
    assert proc_utf8.returncode == 2
    assert "error" in json.loads(proc_utf8.stdout)

    # Unknown contract key
    bad_contract = tmp_path / "bad_contract.json"
    bad_contract.write_text(json.dumps({"name": "x", "bogus_rule": 123}), encoding="utf-8")
    proc_key = _run_cli("check", str(ROOT / "examples" / "fixture.json"), str(bad_contract))
    assert proc_key.returncode == 2
    assert "unexpected fields" in json.loads(proc_key.stdout)["error"]


def test_cli_compare_minimize_and_export_eval(tmp_path: Path) -> None:
    fixture = ROOT / "examples" / "fixture.json"
    contract = ROOT / "examples" / "contract.json"

    # Compare identical fixtures -> exit 0
    same = _run_cli("compare", str(fixture), str(fixture))
    assert same.returncode == 0
    assert json.loads(same.stdout)["equivalent"] is True

    # Compare modified candidate -> exit 1
    cand_data = json.loads(fixture.read_text(encoding="utf-8"))
    cand_data["invocation"]["tool_calls"] = [{"name": "other_tool"}]
    cand_path = tmp_path / "cand.json"
    cand_path.write_text(json.dumps(cand_data), encoding="utf-8")
    diff = _run_cli("compare", str(fixture), str(cand_path))
    assert diff.returncode == 1
    assert json.loads(diff.stdout)["equivalent"] is False

    # Minimize passing transcript -> exit 2
    min_out = tmp_path / "nested" / "min.json"
    refused = _run_cli("minimize", str(fixture), str(contract), "--output", str(min_out))
    assert refused.returncode == 2
    assert "refusing" in json.loads(refused.stdout)["error"]

    # Minimize failing multi-turn transcript -> exit 0 and reduces turns
    failing_trace = Transcript(
        Scenario(
            "multi-turn-fail",
            [
                Turn("user", "noise turn"),
                Turn("tool", tool_name="lookup", tool_output={"status": 500}),
            ],
        ),
        Invocation(model="gemini-2.5-flash", region="us-central1"),
    )
    failing_path = tmp_path / "failing.json"
    failing_path.write_text(json.dumps(failing_trace.to_dict()), encoding="utf-8")
    tool_contract = tmp_path / "tool_contract.json"
    tool_contract.write_text(
        json.dumps(
            {
                "name": "tool-status-200",
                "tool_output_schemas": {
                    "lookup": {"type": "object", "properties": {"status": {"const": 200}}, "required": ["status"]}
                },
            }
        ),
        encoding="utf-8",
    )
    min_ok = _run_cli("minimize", str(failing_path), str(tool_contract), "--output", str(min_out))
    assert min_ok.returncode == 0
    min_summary = json.loads(min_ok.stdout)
    assert min_summary["turns_before"] == 2
    assert min_summary["turns_after"] == 1
    assert min_out.is_file()

    # export-eval -> exit 0 and valid JSONL
    eval_out = tmp_path / "eval.jsonl"
    exp_proc = _run_cli("export-eval", str(fixture), "--output", str(eval_out))
    assert exp_proc.returncode == 0
    rows = [json.loads(line) for line in eval_out.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1
    assert rows[0]["scenario"] == "grounded-answer"


def test_cli_record_with_stubbed_client_and_provider_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import agentaxiom.providers as providers_mod

    class StubClient:
        def __init__(self, **kwargs: Any) -> None:
            self.model = kwargs["model"]

        def invoke(self, scenario: Scenario) -> Invocation:
            return Invocation(
                model=self.model,
                region="us-central1",
                response_text="ok",
                token_usage={"input": 5, "output": 3, "total": 8},
            )

    monkeypatch.setattr(providers_mod, "GeminiVertexClient", StubClient)
    out_file = tmp_path / "recorded" / "fixture.json"
    code = cli_main(["record", "--prompt", "hi", "--output", str(out_file)])
    assert code == 0
    assert out_file.is_file()
    out_json = json.loads(capsys.readouterr().out)
    assert out_json["tokens"]["total"] == 8

    class FailingClient:
        def __init__(self, **kwargs: Any) -> None:
            pass

        def invoke(self, scenario: Scenario) -> Invocation:
            raise ProviderError(kind="rate_limited", message="429 quota exceeded", retryable=True, status=429)

    monkeypatch.setattr(providers_mod, "GeminiVertexClient", FailingClient)
    err_code = cli_main(["record", "--prompt", "hi", "--output", str(tmp_path / "fail.json")])
    assert err_code == 2
    assert "429 quota exceeded" in json.loads(capsys.readouterr().out)["error"]


def test_pytest_plugin_accepts_file_paths_and_sanitizes_evidence_dir(
    agent_contract: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Matches README quickstart: agent_contract(fixture_path, contract_path)
    res = agent_contract(ROOT / "examples" / "fixture.json", ROOT / "examples" / "contract.json")
    assert res.passed

    res_str = agent_contract(str(ROOT / "examples" / "fixture.json"), str(ROOT / "examples" / "contract.json"))
    assert res_str.passed

    # Failing transcript with traversal-like scenario name writes safely under evidence dir
    bad_transcript = Transcript(
        Scenario("../../outside-attempt", [Turn("user", "hello")]),
        Invocation(model="gemini-2.5-flash", region="us-central1"),
    )
    with pytest.raises(AssertionError):
        agent_contract(bad_transcript, {"name": "must-fail", "required_tools": ["missing"]})
    assert not (ROOT.parent / "outside-attempt").exists()


@pytest.mark.parametrize(
    "script_name",
    [
        "verified_run.py",
        "tampered_and_failing_run.py",
        "sdk_and_cli_workflow.py",
    ],
)
def test_runnable_examples_execute_cleanly(script_name: str) -> None:
    proc = subprocess.run(
        [sys.executable, str(ROOT / "examples" / script_name)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"{script_name} failed:\nstdout={proc.stdout}\nstderr={proc.stderr}"


def test_readme_quickstart_snippets_and_cli_commands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Smoke-test the offline SDK snippet and CLI commands advertised in README.md."""
    readme_text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "agentaxiom check examples/fixture.json examples/contract.json" in readme_text
    assert "agentaxiom verify agentaxiom-evidence" in readme_text
    assert "agentaxiom export-eval examples/fixture.json --output eval_dataset.jsonl" in readme_text

    # Run README Quick Start #4 programmatic snippet verbatim inside tmp_path
    from agentaxiom import Contract, Transcript, evaluate_contract, verify_bundle, write_bundle

    transcript = Transcript.from_dict(json.loads((ROOT / "examples" / "fixture.json").read_text(encoding="utf-8")))
    contract = Contract.from_dict(json.loads((ROOT / "examples" / "contract.json").read_text(encoding="utf-8")))
    result = evaluate_contract(transcript, contract)
    assert result.passed
    bundle = write_bundle(tmp_path / "agentaxiom-evidence", transcript, result)
    assert verify_bundle(bundle)

    # Run README CLI commands against a clean working dir copy of examples/
    eval_out = tmp_path / "eval_dataset.jsonl"
    assert _run_cli("export-eval", str(ROOT / "examples" / "fixture.json"), "--output", str(eval_out)).returncode == 0
    assert eval_out.is_file()
