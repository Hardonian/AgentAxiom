// SPDX-License-Identifier: Apache-2.0
// Keep the accounting exceptions in sync with agentaxiom.evidence.
const accounting = /^(token_usage|token_count|tokens_used|.*_token_count|.*_tokens|.*_token_details)$/i;
const sensitive = /api[_-]?key|authorization|token|password|secret|email|phone|ssn|private[_-]?key/i;
const hidden = '[REDACTED]';

function redactPan(candidate: string): string {
  const digits = candidate.replace(/\D/g, '');
  let sum = 0;
  for (let i = 0; i < digits.length; i++) {
    const n = Number(digits[i]) * ((digits.length - i) % 2 ? 1 : 2);
    sum += n > 9 ? n - 9 : n;
  }
  return sum % 10 === 0 ? hidden : candidate;
}

// JSON.stringify calls the replacer after toJSON, including for nested values.
export function redactTelemetry(key: string, value: unknown): unknown {
  if (!accounting.test(key) && sensitive.test(key)) return hidden;
  if (typeof value === 'number' && !Number.isFinite(value)) {
    throw new TypeError('Non-finite telemetry value');
  }
  if (typeof value !== 'string') return value;
  return value
    .replace(/-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)/g, hidden)
    .replace(/\bBearer\s+[A-Za-z0-9._~+/=-]+/gi, hidden)
    .replace(/\bsk-[\w-]{16,}|AIza[\w-]{20,}|\bya29\.[\w-]+/g, hidden)
    .replace(/(api[_-]?key|authorization|token|password)\s*[:=]\s*[^\s,]+/gi, hidden)
    .replace(/\b[\w.%+-]+@[\w.-]+\.[a-z]{2,}\b/gi, hidden)
    .replace(/\b\d(?:[ -]?\d){12,18}\b/g, redactPan)
    .replace(/\b\d{3}-?\d{2}-?\d{4}\b/g, hidden)
    .replace(/(?:\+?1[-.\s]?)?\(?\b\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b/g, hidden);
}
