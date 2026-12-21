from __future__ import annotations

import hmac
import html
import json
import re
import tempfile
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from typing import Any

from .contracts import ContractResult
from .models import Transcript

DEFAULT_SECRET_PATTERNS = [
    r"(?i)(api[_-]?key|authorization|token|password)\s*[:=]\s*[^\s,]+",
    r"\bBearer\s+[A-Za-z0-9._~+/=-]{8,}\b",
    r"\bsk-[A-Za-z0-9_-]{16,}\b",
    r"AIza[\w-]{20,}",
    r"\bya29\.[A-Za-z0-9_-]+\b",
    r"\b[a-z0-9._%+-]+@[a-z0-9-]+\.iam\.gserviceaccount\.com\b",
    r"\"private_key\"\s*:\s*\"[^\"]+\"",
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
]
DEFAULT_PII_PATTERNS = [
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b",
    r"\b\d{3}-?\d{2}-?\d{4}\b",
    r"\b(?:\+1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}\b",
]
DEFAULT_REDACTION_PATTERNS = DEFAULT_SECRET_PATTERNS + DEFAULT_PII_PATTERNS

_SENSITIVE_KEY_RE = re.compile(r"(?i)(api[_-]?key|authorization|token|password|secret|email|phone|ssn)")
_SAFE_TOKEN_COUNT_KEY_RE = re.compile(
    r"(?i)^(token_usage|token_count|tokens_used|.*_token_count|.*_tokens|.*_token_details)$"
)
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")


def sanitize_path_segment(name: str, fallback: str = "scenario") -> str:
    """Convert an arbitrary identifier into a single traversal-safe path segment."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", name.strip()).strip("._-")
    if not cleaned or cleaned in {".", ".."}:
        return fallback
    return cleaned[:128]


def _is_sensitive_key(key: str) -> bool:
    if _SAFE_TOKEN_COUNT_KEY_RE.match(key):
        return False
    return bool(_SENSITIVE_KEY_RE.search(key))


def redact(value: Any, patterns: list[str] = DEFAULT_REDACTION_PATTERNS) -> Any:
    """Redact values recursively without breaking otherwise-valid JSON evidence."""
    if isinstance(value, dict):
        return {
            key: ("[REDACTED]" if isinstance(key, str) and _is_sensitive_key(key) else redact(item, patterns))
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact(item, patterns) for item in value]
    if isinstance(value, str):
        for pattern in patterns:
            value = re.sub(pattern, "[REDACTED]", value)
    return value


def write_bundle(
    directory: str | Path, transcript: Transcript, result: ContractResult, extra: dict[str, Any] | None = None
) -> Path:
    target = Path(directory)
    target.mkdir(parents=True, exist_ok=True)
    payload = redact({"transcript": transcript.to_dict(), "result": asdict(result), "extra": extra or {}})
    encoded = json.dumps(payload, indent=2, sort_keys=True)
    status = "PASS" if result.passed else "FAIL"
    body = html.escape(encoded)
    page = (
        f"<!doctype html><meta charset=utf-8><title>AgentAxiom {status}</title>"
        f"<h1>{status}: {html.escape(result.contract)}</h1><pre>{body}</pre>"
    )
    _atomic_write(target / "evidence.json", encoded)
    _atomic_write(target / "index.html", page)
    _atomic_write(
        target / "manifest.json",
        json.dumps(
            {
                "schema_version": transcript.schema_version,
                "evidence_id": transcript.evidence_id,
                "files": {
                    "evidence.json": sha256(encoded.encode("utf-8")).hexdigest(),
                    "index.html": sha256(page.encode("utf-8")).hexdigest(),
                },
            },
            indent=2,
            sort_keys=True,
        ),
    )
    return target


def verify_bundle(directory: str | Path) -> bool:
    """Verify bundle integrity strictly (fail-closed on missing, tampered, or escaping files)."""
    target = Path(directory)
    try:
        resolved_root = target.resolve(strict=True)
    except OSError:
        return False
    if not resolved_root.is_dir():
        return False

    manifest_path = resolved_root / "manifest.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        return False

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False

    if not isinstance(manifest, dict):
        return False
    files_map = manifest.get("files")
    if not isinstance(files_map, dict) or "evidence.json" not in files_map:
        return False

    for rel_name, expected_digest in files_map.items():
        if not isinstance(rel_name, str) or not rel_name:
            return False
        if not isinstance(expected_digest, str) or not _SHA256_HEX_RE.match(expected_digest):
            return False
        rel_path = Path(rel_name)
        if rel_path.is_absolute() or ".." in rel_path.parts or len(rel_path.parts) != 1:
            return False
        candidate = resolved_root / rel_name
        if candidate.is_symlink():
            return False
        try:
            resolved_candidate = candidate.resolve(strict=True)
        except OSError:
            return False
        if resolved_candidate.parent != resolved_root or not resolved_candidate.is_file():
            return False
        try:
            actual_digest = sha256(resolved_candidate.read_bytes()).hexdigest()
        except OSError:
            return False
        if not hmac.compare_digest(actual_digest, expected_digest):
            return False

    return True


def _atomic_write(path: Path, content: str) -> None:
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="\n", dir=path.parent, delete=False) as handle:
            temp_path = Path(handle.name)
            handle.write(content)
            handle.flush()
        temp_path.replace(path)
    except Exception:
        if temp_path is not None and temp_path.exists():
            temp_path.unlink(missing_ok=True)
        raise
