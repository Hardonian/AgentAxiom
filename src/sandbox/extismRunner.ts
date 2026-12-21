// SPDX-License-Identifier: BSD-3-Clause
// Adapted from extism/js-sdk patterns for capability-bounded Termux ARM64 WASM tool execution.

import { readFile } from 'node:fs/promises';

export interface WasmToolRequest {
  // The embedding application must select a trusted module and host policy.
  // Never forward a model-provided path or allowlist.
  readonly wasmPath: string;
  readonly fnName: string;
  readonly inputJson: string;
  readonly allowedHosts?: readonly string[];
}

export interface WasmToolResult {
  readonly ok: boolean;
  readonly output: string;
  readonly error?: string;
}

export async function runSandboxedWasmTool(req: WasmToolRequest): Promise<WasmToolResult> {
  try {
    const wasmBytes = await readFile(req.wasmPath);
    // Dynamic import keeps Termux startup lean and fails cleanly if @extism/extism isn't installed yet
    const { default: createPlugin } = await import('@extism/extism');
    if (typeof createPlugin !== 'function') {
      return { ok: false, output: '', error: 'Invalid @extism/extism module export.' };
    }
    const plugin = await createPlugin(await WebAssembly.compile(wasmBytes), {
      runInWorker: true,
      timeoutMs: 5_000,
      memory: { maxPages: 1024, maxHttpResponseBytes: 4 * 1024 * 1024 },
      useWasi: true,
      allowedHosts: req.allowedHosts ? [...req.allowedHosts] : [],
    });
    try {
      const out = await plugin.call(req.fnName, req.inputJson);
      return { ok: true, output: out ? out.text() : '' };
    } finally {
      await plugin.close();
    }
  } catch (err: unknown) {
    return { ok: false, output: '', error: err instanceof Error ? err.message : 'WASM tool execution failed' };
  }
}
