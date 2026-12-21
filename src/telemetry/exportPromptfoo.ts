// SPDX-License-Identifier: MIT
// Exports captured .agentaxiom/golden-evals.jsonl anomalies into a Promptfoo-compatible config.

import { readFile, writeFile } from 'node:fs/promises';
import { redactTelemetry } from './redact.ts';

export interface ExportResult {
  readonly exportedCount: number;
  readonly configPath: string;
}

export async function exportToPromptfooConfig(
  jsonlPath = '.agentaxiom/golden-evals.jsonl',
  outputPath = 'promptfooconfig.json'
): Promise<ExportResult> {
  let raw = '';
  try {
    raw = await readFile(jsonlPath, 'utf8');
  } catch (err) {
    if ((err as NodeJS.ErrnoException).code !== 'ENOENT') throw err;
    return { exportedCount: 0, configPath: outputPath };
  }

  const lines = raw.split('\n').map((l) => l.trim()).filter(Boolean);
  const tests = lines.map((line, idx) => {
    let parsed: unknown;
    try {
      parsed = JSON.parse(line, redactTelemetry);
    } catch {
      throw new SyntaxError('Invalid JSON in fixture #' + (idx + 1));
    }
    const rec = parsed as Record<string, unknown>;
    if (!rec || typeof rec !== 'object' || Array.isArray(rec) ||
        typeof rec.toolName !== 'string' || !rec.toolName.trim() ||
        !rec.inputSnapshot || typeof rec.inputSnapshot !== 'object' || Array.isArray(rec.inputSnapshot)) {
      throw new TypeError('Invalid fixture #' + (idx + 1));
    }
    return {
      description: `Captured anomaly #${idx + 1}: ${rec.toolName}`,
      vars: {
        tool: rec.toolName,
        input: JSON.stringify(rec.inputSnapshot),
      },
      assert: [
        { type: 'is-json' },
        { type: 'latency', threshold: 4000 },
      ],
    };
  });

  const config = {
    description: 'AgentAxiom Auto-Generated Regression Suite (powered by Promptfoo)',
    prompts: ['Execute tool {{tool}} safely with input: {{input}}'],
    providers: ['google:gemini-2.5-flash'],
    tests,
  };

  await writeFile(outputPath, `${JSON.stringify(config, null, 2)}\n`, 'utf8');
  return { exportedCount: tests.length, configPath: outputPath };
}
