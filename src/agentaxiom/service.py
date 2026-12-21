"""Small Cloud Run-compatible HTTP surface for offline evaluation."""

from __future__ import annotations

import json
import os
import re
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from typing import Any

from .comparison import ComparisonPolicy, compare
from .contracts import Contract, evaluate_contract
from .evidence import write_bundle
from .exports import format_gcp_log_entry
from .models import Transcript

_TRACE_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


def _emit_gcp_log(entry: dict[str, Any]) -> None:
    print(json.dumps(entry, default=str), flush=True)


def _extract_trace_id(header_value: str) -> str | None:
    candidate = header_value.split("/", 1)[0].strip()
    if candidate and _TRACE_ID_RE.match(candidate):
        return candidate
    return None


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == "/":
            self._html(files("agentaxiom.ui").joinpath("index.html").read_text(encoding="utf-8"))
            return
        if self.path != "/healthz":
            self.send_error(404)
            return
        self._reply(200, {"ok": True})

    def do_POST(self) -> None:
        if self.path not in {"/evaluate", "/compare"}:
            self.send_error(404)
            return
        try:
            content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if content_type != "application/json":
                raise ValueError("Content-Type must be application/json")
            size = int(self.headers.get("Content-Length", "0"))
            if size <= 0:
                raise ValueError("request body is required")
            if size > 2_000_000:
                raise ValueError("request exceeds 2 MB")
            body = json.loads(self.rfile.read(size).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError("request body must be a JSON object")
            if self.path == "/compare":
                policy_data = body.get("policy")
                policy = ComparisonPolicy.from_dict(policy_data) if policy_data is not None else ComparisonPolicy()
                comparison_result = compare(
                    Transcript.from_dict(body["baseline"]),
                    Transcript.from_dict(body["candidate"]),
                    policy,
                )
                self._reply(
                    200,
                    {"equivalent": comparison_result.equivalent, "regressions": comparison_result.regressions},
                )
                return
            transcript = Transcript.from_dict(body["transcript"])
            transcript.invocation.trace_id = transcript.invocation.trace_id or _extract_trace_id(
                self.headers.get("X-Cloud-Trace-Context", "")
            )
            contract = Contract.from_dict(body["contract"])
            contract_result = evaluate_contract(transcript, contract)
            if body.get("write_evidence"):
                default_dir = str(Path(tempfile.gettempdir()) / "agentaxiom-evidence")
                evidence_dir = os.environ.get("AGENTAXIOM_EVIDENCE_DIR") or default_dir
                write_bundle(evidence_dir, transcript, contract_result)

            log_entry = format_gcp_log_entry(
                transcript,
                contract_result,
                project_id=os.environ.get("GOOGLE_CLOUD_PROJECT"),
            )
            _emit_gcp_log(log_entry)

            self._reply(
                200,
                {
                    "passed": contract_result.passed,
                    "violations": contract_result.violations,
                    "prompt_hash": transcript.scenario.prompt_hash,
                    "trace_id": transcript.invocation.trace_id,
                },
            )
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            _emit_gcp_log(
                {
                    "severity": "WARNING",
                    "message": f"Bad evaluation request: {exc}",
                    "component": "agentaxiom-evaluator",
                }
            )
            self._reply(400, {"error": str(exc)})
        except OSError:
            _emit_gcp_log(
                {
                    "severity": "ERROR",
                    "message": "Internal I/O error while handling evaluation request",
                    "component": "agentaxiom-evaluator",
                }
            )
            self._reply(500, {"error": "internal server error"})

    def _reply(self, status: int, payload: dict[str, Any]) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _html(self, content: str) -> None:
        data = content.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; "
            "script-src 'self' 'unsafe-inline'; connect-src 'self'",
        )
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: Any) -> None:
        pass


def main() -> None:
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8080"))), Handler).serve_forever()


if __name__ == "__main__":
    main()
