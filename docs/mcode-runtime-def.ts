// OpenDesign runtime definition for MiniMax Code CLI.
//
// Placement: apps/daemon/src/runtimes/defs/mcode.ts
// Registration: apps/daemon/src/runtimes/registry.ts
//
// Why this works: OpenDesign's preferred integration shape is "ACP over stdio"
// (docs/new-agent-runtime-acp.md), and `mcode acp` is exactly that — an Agent
// Client Protocol server over stdin/stdout. The existing `acp-json-rpc`
// transport handles it, so no new engine file is needed.
//
// The command line produced by this def is: `mcode acp`

import { detectAcpModels, DEFAULT_MODEL_OPTION } from './shared.js';
import type { RuntimeAgentDef } from '../types.js';

export const mcodeAgentDef = {
  id: 'mcode',
  name: 'MiniMax Code CLI',
  bin: 'mcode',
  versionArgs: ['--version'],
  versionProbeTimeoutMs: 10_000,

  // Fallbacks only. The real list comes from the ACP handshake
  // (detectAcpModels), which reads MCode's `session/new` configOptions.
  // The id format is MCode's own ACP model config value:
  //   m:<providerId>:<modelId>:v:<variant>   (variant may be an empty string)
  // Verified against MCode 0.8.0: only the values below are advertised, and
  // `session/set_config_option` rejects anything else with
  // "Model selection is not advertised."
  fallbackModels: [
    DEFAULT_MODEL_OPTION,
    { id: 'm:minimax:MiniMax-M3.1-Flash:v:', label: 'MiniMax M3.1-Flash' },
    { id: 'm:minimax:MiniMax-M3.1-Flash:v:thinking', label: 'MiniMax M3.1-Flash · thinking' },
    { id: 'm:minimax:MiniMax-M3:v:', label: 'MiniMax M3' },
    { id: 'm:minimax:MiniMax-M3:v:thinking', label: 'MiniMax M3 · thinking' },
  ],

  // Probe `mcode acp` with initialize + session/new and enumerate models.
  fetchModels: async (resolvedBin, env) =>
    detectAcpModels({
      bin: resolvedBin,
      args: ['acp'],
      env,
      timeoutMs: 15_000,
      defaultModelOption: DEFAULT_MODEL_OPTION,
    }),

  buildArgs: () => ['acp'],
  streamFormat: 'acp-json-rpc',
  mcpDiscovery: 'mature-acp',
  // OpenDesign merges its own live-artifacts MCP server plus any external MCP
  // servers into session/new. MCode's ACP accepts stdio, http and sse MCP
  // servers, so 'acp-merge' is safe here.
  externalMcpInjection: 'acp-merge',
} satisfies RuntimeAgentDef;
