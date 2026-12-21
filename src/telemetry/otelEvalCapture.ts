// SPDX-License-Identifier: Apache-2.0
// Captures OpenTelemetry GenAI semantic spans and exports failed/slow runs as golden eval fixtures.

import { appendFile, mkdir } from 'node:fs/promises';
import { dirname } from 'node:path';
import { redactTelemetry } from './redact.ts';

export interface GenAiSpanRecord {
  readonly 'gen_ai.system': string;
  readonly 'gen_ai.request.model': string;
  readonly 'gen_ai.usage.input_tokens': number;
  readonly 'gen_ai.usage.output_tokens': number;
  readonly toolName: string;
  readonly latencyMs: number;
  readonly status: 'ok' | 'error';
  readonly errorMessage?: string;
  readonly inputSnapshot: Record<string, unknown>;
}

export async function captureEvalFixtureIfAnomalous(
  span: GenAiSpanRecord,
  latencyThresholdMs = 4_000,
  fixturePath = '.agentaxiom/golden-evals.jsonl'
): Promise<{ readonly captured: boolean; readonly path: string }> {
  if (!Number.isFinite(span.latencyMs) || !Number.isFinite(latencyThresholdMs) ||
      (span.status !== 'ok' && span.status !== 'error')) {
    throw new TypeError('Invalid span status or timing');
  }
  const isAnomalous = span.status === 'error' || span.latencyMs >= latencyThresholdMs;
  if (!isAnomalous) {
    return { captured: false, path: fixturePath };
  }
  await mkdir(dirname(fixturePath), { recursive: true });
  await appendFile(
    fixturePath,
    `${JSON.stringify({ capturedAt: new Date().toISOString(), ...span }, redactTelemetry)}\n`,
    'utf8'
  );
  return { captured: true, path: fixturePath };
}
