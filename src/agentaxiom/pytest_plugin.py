from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from .contracts import Contract, ContractResult, evaluate_contract
from .evidence import sanitize_path_segment, write_bundle
from .models import Transcript
from .recorder import record_gemini


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("agentaxiom")
    group.addoption("--agentaxiom-evidence", default="agentaxiom-evidence", help="evidence output directory")


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "agentaxiom: mark test as an AgentAxiom contract or regression test",
    )


def _load_transcript(transcript: Transcript | dict[str, Any] | str | Path) -> Transcript:
    if isinstance(transcript, Transcript):
        return transcript
    if isinstance(transcript, (str, Path)):
        data = json.loads(Path(transcript).read_text(encoding="utf-8"))
        return Transcript.from_dict(data)
    if isinstance(transcript, dict):
        return Transcript.from_dict(transcript)
    raise TypeError("transcript must be a Transcript, dict, or JSON file path")


def _load_contract(contract: Contract | dict[str, Any] | str | Path) -> Contract:
    if isinstance(contract, Contract):
        return contract
    if isinstance(contract, (str, Path)):
        data = json.loads(Path(contract).read_text(encoding="utf-8"))
        return Contract.from_dict(data)
    if isinstance(contract, dict):
        return Contract.from_dict(contract)
    raise TypeError("contract must be a Contract, dict, or JSON file path")


@pytest.fixture
def agent_contract(
    request: pytest.FixtureRequest,
) -> Callable[[Transcript | dict[str, Any] | str | Path, Contract | dict[str, Any] | str | Path], ContractResult]:
    """Pytest fixture to verify an AgentAxiom transcript against a contract."""

    def verify(
        transcript: Transcript | dict[str, Any] | str | Path,
        contract: Contract | dict[str, Any] | str | Path,
    ) -> ContractResult:
        loaded_transcript = _load_transcript(transcript)
        loaded_contract = _load_contract(contract)

        result = evaluate_contract(loaded_transcript, loaded_contract)
        if not result.passed:
            evidence_root = Path(str(request.config.getoption("--agentaxiom-evidence")))
            safe_dir = sanitize_path_segment(loaded_transcript.scenario.name)
            write_bundle(evidence_root / safe_dir, loaded_transcript, result)
        assert result.passed, json.dumps(result.violations, indent=2)
        return result

    return verify


@pytest.fixture
def recorded_gemini() -> Any:
    """Convenience fixture providing the record_gemini context manager."""
    return record_gemini
