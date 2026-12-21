import assert from 'node:assert/strict';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { captureEvalFixtureIfAnomalous as capture } from '../src/telemetry/otelEvalCapture.ts';
import { exportToPromptfooConfig as exportConfig } from '../src/telemetry/exportPromptfoo.ts';

test('capture and legacy export redact independently and preserve usage', async (t) => {
  const dir = await mkdtemp(join(tmpdir(), 'axiom-'));
  t.after(() => rm(dir, { recursive: true }));
  const fixture = join(dir, 'eval.jsonl');
  const output = join(dir, 'config.json');
  const usage = { input_token_count: 7, output_token_count: 3 };
  const span = {
    toolName: 'lookup', status: 'error', latencyMs: 20,
    errorMessage: 'Authorization: Bearer synthetic12345',
    'gen_ai.system': 'test', 'gen_ai.request.model': 'test',
    'gen_ai.usage.input_tokens': 7, 'gen_ai.usage.output_tokens': 3,
    inputSnapshot: {
      token_usage: usage, access_token: 'sensitive',
      values: ['sk-abcdefghijklmnop', '+1 (212) 555-0123', '4111111111111111',
        '-----BEGIN ENCRYPTED PRIVATE KEY-----\nsecret\n-----END ENCRYPTED PRIVATE KEY-----'],
    },
  };
  const expected = { token_usage: usage, access_token: '[REDACTED]', values: Array(4).fill('[REDACTED]') };
  await capture(span, 4000, fixture);
  const saved = JSON.parse(await readFile(fixture, 'utf8'));
  assert.deepEqual(saved.inputSnapshot, expected);
  assert.doesNotMatch(saved.errorMessage, /synthetic/);
  assert.equal(saved['gen_ai.usage.input_tokens'], 7);
  await writeFile(fixture, JSON.stringify(span));
  await exportConfig(fixture, output);
  assert.deepEqual(JSON.parse(JSON.parse(await readFile(output, 'utf8')).tests[0].vars.input), expected);
  await writeFile(fixture, 'null');
  await assert.rejects(exportConfig(fixture, output), TypeError);
  await assert.rejects(exportConfig(dir, output));
  await assert.rejects(capture({ ...span, latencyMs: NaN }, 4000, fixture));
});
