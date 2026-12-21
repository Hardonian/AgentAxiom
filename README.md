# AgentAxiom

**Evidence-first, fail-closed regression and contract testing for Gemini and Vertex AI agents.** AgentAxiom captures structured agent transcripts and verifies deterministic JSON-schema, tool, citation, grounding, context-cache, thinking-budget, safety, latency, and cost contracts completely offline with SHA-256 tamper-evident bundles.

---

## Installation

```bash
# Using pip
pip install agentaxiom
pip install 'agentaxiom[vertex,export]'   # Optional: google-genai + GCS/BigQuery sinks

# Using uv
uv add agentaxiom
uv add 'agentaxiom[vertex,export]'
```

Requires Python `>=3.10`. The core package depends only on `jsonschema>=4.23` and makes **zero network calls** by default.

---

## Quick Start

### 1. Verify an Offline Fixture via CLI

```bash
agentaxiom check examples/fixture.json examples/contract.json --evidence-dir agentaxiom-evidence
# {"passed": true, "violations": []}

agentaxiom verify agentaxiom-evidence
# {"verified": true, "evidence_dir": "agentaxiom-evidence"}
```

Exit codes are machine-friendly: `0` on pass/verified, `1` on contract/comparison/integrity failure, `2` on invalid input or malformed JSON/files.

### 2. Verify Offline in Pytest

```python
def test_grounded_answer(agent_contract):
    # Accepts Transcript instances, dicts, or JSON file paths
    agent_contract("examples/fixture.json", "examples/contract.json")
```

### 3. Capture a Gemini Run in 2 Lines (Optional `[vertex]` Extra)

```python
import json
from google import genai
from agentaxiom import PricingCatalog, record_gemini

client = genai.Client()

with record_gemini(client, scenario_name="billing-agent", pricing=PricingCatalog.bundled()) as rec:
    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents="Lookup invoice INV-9021 and return balance JSON.",
        config={"response_mime_type": "application/json"},
    )

with open("billing_agent.json", "w", encoding="utf-8") as handle:
    json.dump(rec.transcript.to_dict(), handle, indent=2, sort_keys=True)
```

### 4. Programmatic SDK Evaluation & Tamper Verification

```python
import json
from pathlib import Path
from agentaxiom import Contract, Transcript, evaluate_contract, verify_bundle, write_bundle

transcript = Transcript.from_dict(json.loads(Path("examples/fixture.json").read_text(encoding="utf-8")))
contract = Contract.from_dict(json.loads(Path("examples/contract.json").read_text(encoding="utf-8")))

result = evaluate_contract(transcript, contract)
assert result.passed

bundle = write_bundle("agentaxiom-evidence", transcript, result)
assert verify_bundle(bundle)
```

See self-contained runnable examples in [`examples/`](examples/):

- [`examples/verified_run.py`](examples/verified_run.py) — happy-path contract verification and SHA-256 bundle verification.
- [`examples/tampered_and_failing_run.py`](examples/tampered_and_failing_run.py) — fail-closed violation reporting and single-character tamper detection.
- [`examples/sdk_and_cli_workflow.py`](examples/sdk_and_cli_workflow.py) — end-to-end offline `record_gemini`, `compare`, and CLI workflow.

---

## Key Capabilities

1. **Zero-Touch SDK Recording (`google-genai`)**: Wrap `genai.Client` in `record_gemini(...)` without rewriting application loops.
2. **Context Caching Regression Gates**: Require prompt cache hits (`require_context_cache`, `min_cached_tokens`) to prevent silent cost spikes.
3. **Thinking Budget Assertions**: Cap reasoning tokens (`max_thinking_tokens`) on Gemini Thinking models.
4. **Vertex AI Grounding & Safety Verification**: Fail-closed checks on `min_grounding_score`, `allowed_grounding_sources` (domains, URL prefixes, and Vertex Search `ragCorpora` IDs), `allowed_citation_domains`, and `blocked_safety_categories`.
5. **Deterministic Cross-Run Comparison & Delta Minimization**: Compare candidate runs against baselines (`compare`) and delta-debug multi-turn failing traces (`minimize_conversation`).
6. **Automatic Secret & PII Redaction**: Scrubs Google OAuth tokens (`ya29...`), `Bearer` tokens, `sk-...` keys, `AIza...` keys, GCP Service Account emails, PEM private keys, emails, SSNs, and US phone numbers while preserving LLM token-usage accounting.
7. **Google Cloud Integrations**: Structured Cloud Logging with Cloud Trace correlation (`format_gcp_log_entry`), Vertex AI Gen AI Evaluation JSONL export (`export-eval`), optional GCS/BigQuery sinks, Cloud Build pipeline (`cloudbuild.yaml`), and a private Cloud Run evaluator (`agentaxiom serve`).

---

## Trust Boundary & Scope Matrix

| Dimension | Deterministically Guaranteed by AgentAxiom | Explicitly NOT Guaranteed |
| --- | --- | --- |
| **Contract evaluation** | Deterministic, offline, fail-closed checks on recorded JSON schemas, tool calls/args/outputs, citations, grounding scores/sources, cache/thinking tokens, safety ratings/actions, latency, and cost. | Semantic truthfulness, factual accuracy beyond recorded citations/scores, or live LLM output determinism. |
| **Evidence integrity** | Atomic UTF-8 writes with SHA-256 `manifest.json` covering `evidence.json` and `index.html`; `verify_bundle` rejects missing files, tampered bytes, symlinks, and path traversal. | Cryptographic signing against an adversary with write access to both `evidence.json` and `manifest.json` (use Sigstore/WORM bucket retention for non-repudiation). |
| **Redaction & privacy** | Recursive scrubbing of default secret keys/patterns and common PII patterns before writing evidence bundles, GCS exports, BigQuery violations, and Cloud Logging violation payloads. | Completeness for arbitrary org-specific PII, proprietary identifiers, or unstructured secrets not matching configured patterns. |
| **Live execution & cost** | `ReplayRunner` stays offline by default and fails closed unless `live_verification=True` plus positive call, per-call, and total cost ceilings are configured. | Billing authority: `PricingCatalog.estimate()` is an explicit local estimate, never a provider invoice or hard GCP billing cap. |
| **HTTP service (`serve`)** | Offline-only evaluation, 2 MB payload cap, strict JSON validation, sanitized trace IDs, `no-store` / CSP headers, and server-controlled evidence directory. | Authentication, TLS termination, or multi-tenant isolation (must run behind Cloud Run IAM / internal ingress per [`docs/THREAT_MODEL.md`](docs/THREAT_MODEL.md)). |

---

## CLI Reference

- `agentaxiom --version`: Print the installed AgentAxiom version.
- `agentaxiom check <transcript> <contract> [--evidence-dir <dir>]`: Evaluate a transcript against a contract offline and write a redacted, checksummed evidence bundle.
- `agentaxiom verify <evidence_dir>`: Verify SHA-256 integrity of a written evidence bundle (`manifest.json`).
- `agentaxiom compare <baseline> <candidate> [--policy <policy.json>]`: Compare cross-run structured outputs, tool sequences, safety, citations, latency, and cost.
- `agentaxiom minimize <failing_transcript> <contract> --output <min.json>`: Delta-debug a failing multi-turn trace down to a minimal failing sequence.
- `agentaxiom record --model gemini-2.5-flash --prompt "..." --output <fixture.json>`: Record a live Gemini or Vertex AI call to a fixture file (requires `[vertex]`).
- `agentaxiom export-eval <transcript> --output <dataset.jsonl>`: Export a transcript to Vertex AI Gen AI Evaluation (`EvalTask`) JSONL format.
- `agentaxiom serve`: Launch the local/Cloud Run offline evaluator service and browser console.

---

## Google Cloud Enterprise Integrations

### Vertex AI Evaluation Service Export

```bash
agentaxiom export-eval examples/fixture.json --output eval_dataset.jsonl
```

### Cloud Run Evaluator Service

```bash
docker build -t agentaxiom .
docker run -p 8080:8080 agentaxiom
# POST /evaluate with {"transcript": <fixture>, "contract": <contract>}
```

See [`cloudbuild.yaml`](cloudbuild.yaml) for the full Google Cloud Build CI/CD pipeline.

---

## Documentation & Governance

- [Public API Reference](docs/API.md)
- [Threat Model](docs/THREAT_MODEL.md)
- [Operations & Incident Readiness](docs/OPERATIONS.md)
- [Schema Migration Policy](docs/MIGRATIONS.md)
- [PyPI Publishing Runbook](docs/PUBLISHING.md)
- [100-Item Go-Live Gate](docs/GO_LIVE_100.md)
- [Contributing Guide](CONTRIBUTING.md)
- [Changelog](CHANGELOG.md)
- [Citation Metadata](CITATION.cff)
- [Security Policy](SECURITY.md)
