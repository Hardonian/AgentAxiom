// SPDX-License-Identifier: MIT
// Exports captured .agentaxiom/golden-evals.jsonl anomalies into a Promptfoo-compatible config.

import { readFile, writeFile } from 'node:fs/promises';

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
  } catch {
    return { exportedCount: 0, configPath: outputPath };
  }

  const lines = raw.split('\n').map((l) => l.trim()).filter(Boolean);
  const tests = lines.map((line, idx) => {
    const parsed: unknown = JSON.parse(line);
    const rec = typeof parsed === 'object' && parsed !== null ? (parsed as Record<string, unknown>) : {};
    return {
      description: `Captured anomaly #${idx + 1}: ${String(rec.toolName ?? 'unknown-tool')}`,
      vars: {
        tool: String(rec.toolName ?? 'unknown'),
        input: JSON.stringify(rec.inputSnapshot ?? {}),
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
