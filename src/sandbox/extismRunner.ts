// SPDX-License-Identifier: BSD-3-Clause
// Adapted from extism/js-sdk patterns for capability-bounded Termux ARM64 WASM tool execution.

import { readFile } from 'node:fs/promises';

export interface WasmToolRequest {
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
    const extismMod: unknown = await import('@extism/extism');
    if (typeof extismMod !== 'object' || extismMod === null || !('default' in extismMod)) {
      return { ok: false, output: '', error: 'Invalid @extism/extism module export.' };
    }
    const createPlugin = (extismMod as { default: (src: Uint8Array, opts: Record<string, unknown>) => Promise<{ call: (fn: string, data: string) => Promise<{ text: () => string } | null>; close: () => Promise<void> }> }).default;
    const plugin = await createPlugin(wasmBytes, {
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
