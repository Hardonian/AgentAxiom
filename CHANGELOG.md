# Changelog

All notable changes are documented here. This project follows Semantic Versioning.

## [1.1.0] - 2026-12-21

### Fixed

- Redact sensitive telemetry before writing golden fixtures and exporting Promptfoo configs. Report invalid records and non-missing-file read errors.
- Compile WASM before handing it to Extism and configure worker execution with a five-second timeout and memory limits.

- **Fail-closed grounding score enforcement (`contracts.py`)**: Fixed `min_grounding_score` silently passing when `confidence_score` was `0.0` (falsy float) or when `grounding_supports` was empty/missing, and rejected non-finite (`NaN`/`Inf`) or boolean scores.
- **Grounding & citation spoofing hardening (`contracts.py`)**: Prevented origin-prefix bypasses on `allowed_grounding_sources` (e.g., `https://corp.test` matching `https://corp.test.evil.com`), rejected `@` userinfo host spoofing on `allowed_citation_domains` / `allowed_grounding_sources`, failed closed on unattributed grounding chunks, and added support for Vertex AI `HARM_PROBABILITY_MEDIUM` / `HARM_PROBABILITY_HIGH` enum strings.
- **Evidence redaction preserving token accounting (`evidence.py`)**: Fixed key-name redaction accidentally overwriting `token_usage` and `*_token_count` fields with `"[REDACTED]"` while expanding secret/PII pattern coverage (`Bearer`, `sk-...`, encrypted PEM private keys, and US phone numbers) to match `docs/APPROVALS.md` Gate 25.
- **Pytest plugin file-path support & path safety (`pytest_plugin.py`)**: Fixed `agent_contract` to accept file paths and dicts for both `transcript` and `contract` (matching `README.md`) and sanitized `scenario.name` to prevent path traversal when writing failure evidence.
- **Dead `ComparisonPolicy.normalize_whitespace` option (`comparison.py`)**: Wired whitespace normalization into `compare()` and aligned citation-domain extraction with nested `web.uri` entries.
- **Strict static typing & formatting**: Resolved all `mypy` errors across `cli.py`, `service.py`, `recorder.py`, and `pytest_plugin.py`, enabled strict `[tool.mypy]` configuration in `pyproject.toml`, and enforced `ruff format --check` and `mypy` in CI.

### Added

- **Hardened bundle integrity verification (`evidence.py`, `cli.py`)**: `write_bundle` now hashes both `evidence.json` and `index.html` into `manifest.json`; `verify_bundle` fails closed on missing files, malformed manifests, path traversal, symlink escapes, and digest mismatches using constant-time comparison. Exposed `agentaxiom verify <evidence_dir>` and `agentaxiom --version` in the CLI.
- **Structured CLI error handling & safe deserializers (`cli.py`, `contracts.py`, `comparison.py`, `models.py`)**: Added `Contract.from_dict` and `ComparisonPolicy.from_dict`, hardened `validate_transcript_data` against unexpected keys, booleans, and non-finite floats, and converted CLI I/O/validation/provider errors into structured JSON error payloads with exit code `2`.
- **Canonical Unicode & set hashing (`models.py`)**: Normalized Unicode strings to NFC and sorted set/frozenset items in `stable_hash` for deterministic cross-platform digests.
- **Violation secret redaction in GCP sinks (`exports.py`)**: Applied `redact()` to violation payloads in `format_gcp_log_entry` and `export_bigquery` and sanitized GCS object path segments.
- **Runnable offline examples & adversarial test suite**: Added `examples/verified_run.py`, `examples/tampered_and_failing_run.py`, and `examples/sdk_and_cli_workflow.py`, plus `tests/test_adversarial_invariants.py`, `tests/test_cli_and_examples.py`, and `CITATION.cff`.

## [1.0.0] - 2026-10-27

### Added

- All 100 go-live gates closed, audited, and approved (`docs/GO_LIVE_100.md`, `docs/APPROVALS.md`).
- Drop-in SDK recording: `record_gemini` context manager in `agentaxiom.recorder` to capture transcripts directly from `google.genai.Client` without modifying application loops.
- Gemini 2.0 / 2.5 Flash Thinking token budgeting: `max_thinking_tokens` in `Contract` and `thought_text` separation in `Invocation`.
- Vertex AI Context Caching contracts: `require_context_cache` and `min_cached_tokens` assertions in `Contract` to prevent silent prompt cache invalidation and billing regressions.
- Multimodal and GCS turn support: `Turn.parts` preserving GCS URIs (`gs://...`), MIME types, and structured parts.
- Vertex AI Grounding and datastore validation: `min_grounding_score` and `allowed_grounding_sources` supporting domain matching and Vertex Search `ragCorpora` datastore IDs.
- Vertex AI Safety category filtering: `blocked_safety_categories` checking against `MEDIUM` and `HIGH` probability ratings or blocked actions.
- Google Cloud Structured Logging: `format_gcp_log_entry` in `agentaxiom.exports` and integrated in `agentaxiom.service` with `logging.googleapis.com/trace` correlation for Cloud Run.
- Vertex AI Gen AI Evaluation export: `export_vertex_evaluation` and CLI command `agentaxiom export-eval` to export transcripts to JSONL for Vertex AI `EvalTask`.
- Google Cloud Build pipeline: `cloudbuild.yaml` running linting, offline tests, contract gates, wheel build, and container build for Artifact Registry.
- Bundled schemas and catalogs: `agentaxiom.schemas` and `agentaxiom.catalogs` packaged into the wheel distribution; accessible via `PricingCatalog.bundled()` and `agentaxiom.schemas.get_schema()`.
- Production container hardening: `Dockerfile` updated with non-root user (`USER nobody`), active `HEALTHCHECK` probe against `/healthz`, and `[export]` dependencies.
- Google secret redactions: added automatic detection and redaction for Google OAuth access tokens (`ya29...`), Service Account emails, and GCP private keys in `agentaxiom.evidence`.
- Pytest plugin enhancements: `@pytest.mark.agentaxiom` marker registration, flexible `agent_contract` supporting file paths and dicts, and `recorded_gemini` fixture.
- Provider retry, timeout, and error-normalization policies: `RetryPolicy`, `ProviderError`, `classify_provider_error`, and `call_with_retry` in `agentaxiom.providers`; `GeminiVertexClient` now accepts `timeout_s` and `retry_policy`.
- Approved Gemini pricing catalog (`2026-10-27-approved.1`) in `pricing/` covering Gemini 1.5, 2.0, and 2.5 with context caching discounts.
- Infrastructure alert policies for service 5xx errors, violation spikes, and export failures in `infra/main.tf`.
- Automated staging load, failure, and recovery drill script (`scripts/staging_drills.py`).

## [0.1.0] - 2026-10-20

### Added

- Initial public MVP, including contract validation, comparison, replay, minimization, redacted evidence bundles, optional exports, a pytest plugin, reusable GitHub Action, and an offline Cloud Run evaluator.
- Release, security, operations, migration, API, and threat-model guidance.
