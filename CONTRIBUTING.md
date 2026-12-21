# Contributing to AgentAxiom

## Local development

```bash
python -m pip install -e '.[test,lint]'
# or with uv:
# uv sync --extra test --extra lint
```

## Required verification gate

Every pull request must pass the full offline quality gate before review:

```bash
python -m ruff check .
python -m ruff format --check src tests examples
python -m mypy src/agentaxiom
python -m pytest -v
python -m build
python -m twine check dist/*
```

All behavior changes need a regression test covering both the happy path and fail-closed failure modes. Keep all default execution offline. A test that invokes a live model must be opt-in, use an isolated project, declare a bounded maximum cost, and never run in pull-request CI.

## Evidence compatibility

Treat the transcript format, contract schema, and evidence manifest as public compatibility surfaces. Add a `schema_version` migration and fixture whenever changing their semantics (see [`docs/MIGRATIONS.md`](docs/MIGRATIONS.md)). Do not log raw prompts, model responses, secrets, or customer identifiers in tests or issue reports.
