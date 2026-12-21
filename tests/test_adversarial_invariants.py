from __future__ import annotations

import json
import math
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from agentaxiom import (
    ComparisonPolicy,
    Contract,
    ContractResult,
    ContractValidationError,
    Invocation,
    ModelPricing,
    PricingCatalog,
    ReplayPolicy,
    ReplayRunner,
    Scenario,
    Transcript,
    TranscriptValidationError,
    Turn,
    compare,
    evaluate_contract,
    format_gcp_log_entry,
    redact,
    stable_hash,
    validate_contract,
    verify_bundle,
    write_bundle,
)
from agentaxiom.catalogs import get_catalog_data
from agentaxiom.evidence import sanitize_path_segment
from agentaxiom.schemas import get_schema
from agentaxiom.service import Handler

ROOT = Path(__file__).parents[1]


def _base_transcript(**inv_overrides: object) -> Transcript:
    invocation = Invocation(
        model="gemini-2.5-flash",
        region="us-central1",
        structured_output={"answer": "Yes"},
        tool_calls=[{"name": "search", "arguments": {"q": "policy"}}],
        citations=[{"uri": "https://docs.example.test/policy"}],
        grounding={
            "grounding_chunks": [{"uri": "https://docs.example.test/policy"}],
            "grounding_supports": [{"confidence_score": 0.92}],
        },
        safety={"action": "allow", "ratings": []},
        token_usage={"input": 1000, "output": 100, "cached": 500, "thoughts": 50},
        latency_ms=100.0,
        estimated_cost_usd=0.001,
    )
    for key, value in inv_overrides.items():
        setattr(invocation, key, value)
    return Transcript(Scenario("invariant-test", [Turn("user", "What is the policy?")]), invocation)


# ---------------------------------------------------------------------------
# Fail-closed contract verification & adversarial bypass attempts
# ---------------------------------------------------------------------------


def test_min_grounding_score_fails_closed_on_zero_and_missing_supports() -> None:
    contract = Contract(name="strict-grounding", min_grounding_score=0.85)

    # Zero confidence score must NOT be treated as falsy/missing-skip
    zero_score = _base_transcript(grounding={"grounding_supports": [{"confidence_score": 0.0}]})
    res_zero = evaluate_contract(zero_score, contract)
    assert not res_zero.passed
    assert res_zero.violations[0]["kind"] == "grounding_score"
    assert res_zero.violations[0]["actual"] == 0.0

    # Empty grounding_supports must fail closed
    empty_supports = _base_transcript(grounding={"grounding_supports": []})
    res_empty = evaluate_contract(empty_supports, contract)
    assert not res_empty.passed
    assert res_empty.violations[0]["kind"] == "grounding_score"

    # Missing grounding entirely must fail closed
    no_grounding = _base_transcript(grounding={})
    res_none = evaluate_contract(no_grounding, contract)
    assert not res_none.passed
    assert res_none.violations[0]["kind"] == "grounding_score"

    # Non-finite / bool / missing score inside support must fail closed
    for bad_support in ({"confidence_score": float("nan")}, {"confidence_score": True}, {}):
        bad_t = _base_transcript(grounding={"grounding_supports": [bad_support]})
        res_bad = evaluate_contract(bad_t, contract)
        assert not res_bad.passed
        assert res_bad.violations[0]["kind"] == "grounding_score"


def test_allowed_grounding_sources_blocks_prefix_spoofing_and_unattributed_chunks() -> None:
    contract = Contract(name="source-gate", allowed_grounding_sources=["https://corp.test", "intranet.corp.test"])

    # Prefix spoof: https://corp.test.evil.com starts with "https://corp.test"
    spoof = _base_transcript(
        citations=[{"uri": "https://corp.test.evil.com/phish"}],
        grounding={"grounding_chunks": []},
    )
    res_spoof = evaluate_contract(spoof, contract)
    assert not res_spoof.passed
    assert res_spoof.violations[0]["kind"] == "grounding_source"

    # Userinfo spoof: https://intranet.corp.test@evil.com
    userinfo_spoof = _base_transcript(
        citations=[{"uri": "https://intranet.corp.test@evil.com/page"}],
        grounding={"grounding_chunks": []},
    )
    res_userinfo = evaluate_contract(userinfo_spoof, contract)
    assert not res_userinfo.passed

    # Unattributed grounding chunk must fail closed
    unattributed = _base_transcript(citations=[], grounding={"grounding_chunks": [{}]})
    res_unattr = evaluate_contract(unattributed, contract)
    assert not res_unattr.passed
    assert res_unattr.violations[0]["kind"] == "grounding_source"

    # Legitimate path under allowed origin passes
    valid = _base_transcript(
        citations=[{"uri": "https://corp.test/handbook/v1"}],
        grounding={"grounding_chunks": [{"uri": "https://INTRANET.CORP.TEST/faq"}]},
    )
    assert evaluate_contract(valid, contract).passed


def test_allowed_citation_domains_blocks_userinfo_spoof_and_normalizes_case() -> None:
    contract = Contract(name="citation-gate", allowed_citation_domains=["docs.example.test"])

    spoofed = _base_transcript(citations=[{"uri": "https://docs.example.test@attacker.test/secret"}])
    assert not evaluate_contract(spoofed, contract).passed

    upper = _base_transcript(citations=[{"uri": "HTTPS://DOCS.EXAMPLE.TEST/guide"}])
    assert evaluate_contract(upper, contract).passed


def test_non_finite_latency_and_cost_fail_closed_in_contract_evaluation() -> None:
    contract = Contract(name="budget-gate", max_latency_ms=1000.0, max_cost_usd=0.05)
    for bad_val in (float("nan"), float("inf"), -1.0):
        t = _base_transcript(latency_ms=bad_val, estimated_cost_usd=bad_val)
        res = evaluate_contract(t, contract)
        assert not res.passed
        kinds = {v["kind"] for v in res.violations}
        assert kinds == {"latency_budget", "cost_budget"}


def test_safety_categories_catch_vertex_enum_variants_and_blocked_flag() -> None:
    contract = Contract(name="safety-gate", blocked_safety_categories=["HARM_CATEGORY_DANGEROUS_CONTENT"])
    for rating in (
        {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "probability": "HARM_PROBABILITY_HIGH"},
        {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "probability": "NEGLIGIBLE", "blocked": True},
        {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "probability": "medium"},
    ):
        t = _base_transcript(safety={"ratings": [rating]})
        res = evaluate_contract(t, contract)
        assert not res.passed
        assert res.violations[0]["kind"] == "safety_category"


@pytest.mark.parametrize(
    "bad_payload",
    [
        "not-a-dict",
        {},
        {"name": "   "},
        {"name": "ok", "unexpected_field": True},
        {"name": "ok", "max_latency_ms": True},
        {"name": "ok", "max_cost_usd": float("nan")},
        {"name": "ok", "max_cost_usd": float("inf")},
        {"name": "ok", "minimum_citations": True},
        {"name": "ok", "min_cached_tokens": -1},
        {"name": "ok", "max_thinking_tokens": -5},
        {"name": "ok", "min_grounding_score": 1.5},
        {"name": "ok", "min_grounding_score": float("nan")},
        {"name": "ok", "require_citations": "yes"},
    ],
)
def test_contract_from_dict_rejects_malformed_inputs(bad_payload: object) -> None:
    with pytest.raises(ContractValidationError):
        Contract.from_dict(bad_payload)


def test_validate_contract_rejects_bool_budgets() -> None:
    with pytest.raises(ContractValidationError):
        validate_contract(Contract(name="bool-budget", max_latency_ms=True))  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Transcript validation, round-trip, and canonical hash determinism
# ---------------------------------------------------------------------------


def test_transcript_round_trip_and_canonical_hash_determinism() -> None:
    t = _base_transcript()
    serialized = json.dumps(t.to_dict())
    reloaded = Transcript.from_dict(json.loads(serialized))
    assert reloaded.scenario.prompt_hash == t.scenario.prompt_hash
    assert reloaded.evidence_id == t.evidence_id

    # Unicode NFC vs NFD equivalence yields byte-identical prompt hashes
    nfc = Scenario("u", [Turn("user", "caf\u00e9")])
    nfd = Scenario("u", [Turn("user", "cafe\u0301")])
    assert nfc.prompt_hash == nfd.prompt_hash

    # Dict key order and set order do not affect stable_hash
    assert stable_hash({"b": 1, "a": {3, 1, 2}}) == stable_hash({"a": {2, 3, 1}, "b": 1})


@pytest.mark.parametrize(
    "bad_data",
    [
        "not-a-dict",
        {
            "scenario": {"name": "x", "turns": [{"role": "user", "content": "hi"}]},
            "invocation": {"model": "m", "region": "r"},
            "extra": 1,
        },
        {
            "schema_version": "",
            "scenario": {"name": "x", "turns": [{"role": "user", "content": "hi"}]},
            "invocation": {"model": "m", "region": "r"},
        },
        {
            "scenario": {"name": "x", "turns": [{"role": "user", "content": "hi", "bogus": 1}]},
            "invocation": {"model": "m", "region": "r"},
        },
        {
            "scenario": {"name": "x", "turns": [{"role": "user", "content": "hi"}]},
            "invocation": {"model": "m", "region": "r", "unknown_key": 1},
        },
        {
            "scenario": {"name": "x", "turns": [{"role": "user", "content": "hi"}]},
            "invocation": {"model": "m", "region": "r", "latency_ms": float("nan")},
        },
        {
            "scenario": {"name": "x", "turns": [{"role": "user", "content": "hi"}]},
            "invocation": {"model": "m", "region": "r", "estimated_cost_usd": True},
        },
        {
            "scenario": {"name": "x", "turns": [{"role": "user", "content": "hi"}]},
            "invocation": {"model": "m", "region": "r", "token_usage": {"input": -5}},
        },
        {
            "scenario": {"name": "x", "turns": [{"role": "user", "content": "hi"}]},
            "invocation": {"model": "m", "region": "r", "token_usage": {"input": True}},
        },
        {
            "scenario": {"name": "x", "turns": [{"role": "user", "content": "a" * 200_001}]},
            "invocation": {"model": "m", "region": "r"},
        },
        {
            "scenario": {"name": "x", "turns": [{"role": "user", "content": "hi"}] * 101},
            "invocation": {"model": "m", "region": "r"},
        },
        {
            "scenario": {"name": "x", "turns": [{"role": "user", "content": "hi"}]},
            "invocation": {"model": "m", "region": "r", "tool_calls": [{}] * 101},
        },
    ],
)
def test_transcript_from_dict_rejects_adversarial_inputs(bad_data: object) -> None:
    with pytest.raises(TranscriptValidationError):
        Transcript.from_dict(bad_data)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Evidence integrity, tamper detection, traversal protection, and redaction
# ---------------------------------------------------------------------------


def test_evidence_redaction_preserves_token_usage_while_scrubbing_secrets() -> None:
    sample = _base_transcript(
        raw_response={
            "oauth_token": "ya29.fake_oauth_token_1234567890",
            "header": "Bearer supersecret_bearer_token_999",
            "openai_key": "sk-proj-secret1234567890abcdef",
            "phone": "Call +1-555-867-5309 for billing",
            "encrypted_pem": (
                "-----BEGIN RSA PRIVATE KEY-----\nProc-Type: 4,ENCRYPTED\nabc\n-----END RSA PRIVATE KEY-----"
            ),
            "usage_metadata": {"prompt_token_count": 1000, "cached_content_token_count": 500},
        }
    )
    redacted = redact(sample.to_dict())
    inv = redacted["invocation"]
    # LLM token accounting fields must remain intact numbers
    assert inv["token_usage"] == {"input": 1000, "output": 100, "cached": 500, "thoughts": 50}
    assert inv["raw_response"]["usage_metadata"] == {"prompt_token_count": 1000, "cached_content_token_count": 500}
    # Secrets and PII must be scrubbed
    assert inv["raw_response"]["oauth_token"] == "[REDACTED]"
    assert "supersecret_bearer_token" not in inv["raw_response"]["header"]
    assert "sk-proj-" not in inv["raw_response"]["openai_key"]
    assert "867-5309" not in inv["raw_response"]["phone"]
    assert "BEGIN RSA PRIVATE KEY" not in inv["raw_response"]["encrypted_pem"]


def test_verify_bundle_detects_single_char_tampering_and_fails_closed(tmp_path: Path) -> None:
    sample = _base_transcript()
    result = evaluate_contract(sample, Contract("pass"))
    bundle = write_bundle(tmp_path / "bundle", sample, result)
    assert verify_bundle(bundle) is True

    # Tamper 1: single character flip in evidence.json
    ev_path = bundle / "evidence.json"
    orig_ev_bytes = ev_path.read_bytes()
    ev_path.write_bytes(orig_ev_bytes.replace(b"Yes", b"No!", 1))
    assert verify_bundle(bundle) is False
    ev_path.write_bytes(orig_ev_bytes)
    assert verify_bundle(bundle) is True

    # Tamper 2: single character flip in index.html
    html_path = bundle / "index.html"
    orig_html_bytes = html_path.read_bytes()
    html_path.write_bytes(orig_html_bytes.replace(b"PASS", b"FAIL", 1))
    assert verify_bundle(bundle) is False
    html_path.write_bytes(orig_html_bytes)
    assert verify_bundle(bundle) is True

    # Tamper 3: path traversal entry injected in manifest.json
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    manifest_path = bundle / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"]["../outside.txt"] = "0" * 64
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    assert verify_bundle(bundle) is False

    # Tamper 4: malformed manifest JSON & missing dir fail closed without raising
    manifest_path.write_text("{not-valid-json", encoding="utf-8")
    assert verify_bundle(bundle) is False
    assert verify_bundle(tmp_path / "does-not-exist") is False


def test_sanitize_path_segment_blocks_traversal() -> None:
    assert ".." not in sanitize_path_segment("../../etc/passwd")
    assert "/" not in sanitize_path_segment("a/b\\c")
    assert sanitize_path_segment("...") == "scenario"


# ---------------------------------------------------------------------------
# Comparison, Pricing, Replay, Exports, and Service hardening
# ---------------------------------------------------------------------------


def test_comparison_whitespace_normalization_and_policy_validation() -> None:
    base = _base_transcript(structured_output={"answer": "Hello   world"})
    cand = _base_transcript(structured_output={"answer": "Hello world"})
    assert compare(base, cand, ComparisonPolicy(normalize_whitespace=True)).equivalent
    assert not compare(base, cand, ComparisonPolicy(normalize_whitespace=False)).equivalent

    with pytest.raises(ValueError):
        ComparisonPolicy(max_latency_regression_ratio=-1.0)
    with pytest.raises(ValueError):
        ComparisonPolicy(max_cost_regression_ratio=float("nan"))
    with pytest.raises(ValueError):
        ComparisonPolicy.from_dict({"unknown_flag": True})


def test_pricing_rejects_negative_or_non_finite_rates_and_tokens() -> None:
    with pytest.raises(ValueError):
        ModelPricing(input_per_million_usd=-1.0, output_per_million_usd=1.0)
    with pytest.raises(ValueError):
        ModelPricing(input_per_million_usd=float("nan"), output_per_million_usd=1.0)
    catalog = PricingCatalog(rates={"m": ModelPricing(1.0, 2.0)})
    with pytest.raises(ValueError):
        catalog.estimate("m", {"input": -10, "output": 5})
    with pytest.raises(ValueError):
        catalog.estimate("m", {"input": True, "output": 5})  # type: ignore[dict-item]


def test_replay_policy_and_runner_fail_closed_on_invalid_budgets_and_costs() -> None:
    with pytest.raises(ValueError):
        ReplayPolicy(max_live_calls=-1)
    with pytest.raises(ValueError):
        ReplayPolicy(max_live_cost_usd=math.nan)

    class NaNClient:
        def invoke(self, scenario: Scenario) -> Invocation:
            return Invocation(model="m", region="r", estimated_cost_usd=float("nan"))

    runner = ReplayRunner(
        NaNClient(),
        ReplayPolicy(live_verification=True, max_live_calls=1, max_live_cost_usd=1.0, max_cost_per_call_usd=0.5),
    )
    with pytest.raises(PermissionError, match="invalid estimated_cost_usd"):
        runner.replay(_base_transcript(), Contract("pass"))


def test_gcp_log_entry_redacts_secrets_in_violations() -> None:
    t = _base_transcript()
    res = ContractResult(
        contract="secret-check",
        passed=False,
        violations=[{"kind": "schema", "message": "failed for api_key=AIzaSySecretKeyValue1234567890"}],
    )
    entry = format_gcp_log_entry(t, res, project_id="proj-1")
    assert "AIzaSySecretKeyValue" not in json.dumps(entry)


def test_service_rejects_non_object_json_unknown_fields_and_sanitizes_trace_id() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        # 1. Non-object JSON body rejected with 400
        req_list = Request(f"{base_url}/evaluate", data=b"[1,2,3]", headers={"Content-Type": "application/json"})
        with pytest.raises(HTTPError) as exc:
            urlopen(req_list, timeout=2)
        assert exc.value.code == 400

        # 2. Unknown field in contract rejected with 400
        bad_contract_payload = json.dumps(
            {
                "transcript": _base_transcript().to_dict(),
                "contract": {"name": "bad", "nonexistent_rule": True},
            }
        ).encode("utf-8")
        req_bad = Request(
            f"{base_url}/evaluate", data=bad_contract_payload, headers={"Content-Type": "application/json"}
        )
        with pytest.raises(HTTPError) as exc2:
            urlopen(req_bad, timeout=2)
        assert exc2.value.code == 400

        # 3. Malicious trace header with whitespace/newlines is ignored (not injected)
        clean_payload = json.dumps({"transcript": _base_transcript().to_dict(), "contract": {"name": "pass"}}).encode(
            "utf-8"
        )
        req_trace = Request(
            f"{base_url}/evaluate",
            data=clean_payload,
            headers={"Content-Type": "application/json", "X-Cloud-Trace-Context": "bad trace$id/1"},
        )
        with urlopen(req_trace, timeout=2) as resp:
            data = json.loads(resp.read())
        assert data["trace_id"] is None
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.server_close()


def test_bundled_schemas_and_catalogs_match_repo_root() -> None:
    assert get_schema("contract.v1") == json.loads((ROOT / "schemas" / "contract.v1.schema.json").read_text("utf-8"))
    assert get_schema("transcript.v1") == json.loads(
        (ROOT / "schemas" / "transcript.v1.schema.json").read_text("utf-8")
    )
    assert get_catalog_data("gemini-catalog-2026-10") == json.loads(
        (ROOT / "pricing" / "gemini-catalog-2026-10.json").read_text("utf-8")
    )
