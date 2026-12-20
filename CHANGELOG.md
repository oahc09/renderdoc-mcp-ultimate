# Changelog

## 1.1.0 — 2026-12-20

Three mechanisms distilled from Straw1997/renderdocBread (BreadUltra, a
RenderDoc fork with embedded AI; mechanism only, original code):

- `frame_graph` (core): passes as nodes, resources as producer->consumer
  edges derived from usage events, plus a Mermaid flowchart.
- `cbuffer_edit` (full): live constant-buffer parameter edits.
  `mode=preview` computes exact patched bytes + diff anywhere;
  `mode=apply` uses a fork buffer-override API when present
  (SetBufferOverride*/CreateBuffer) and otherwise fails honestly -
  upstream RenderDoc's Python API has no buffer override.
- `visualize_shader` (full) + `visualize_variable` prompt: rewrite the
  bound shader's final colour output to show an intermediate expression;
  `apply=true` hot-replaces via shader_edit, restore as usual.

Tool counts: core 29 / full 56 / expert 58. Tests: 42.

## 1.0.1 — 2026-12-19

Refactor plus RenderDoc v1.47 live-bridge compatibility fixes.

- Fix: numeric resource ids resolve against `GetResources()` on RenderDoc
  v1.47 (its `ResourceId` exposes no `FromString`/int constructor);
  `shader_edit` keeps native replacement ids so restore can free them, and
  the live `view_texture` action resolves ids through the live session.
- Fix: `extension.json` declares the mandatory `extension_api: 1` so
  qrenderdoc actually loads the bridge extension.
- CI: unit tests + CLI smoke on Linux/Windows/macOS × py3.10/3.12.
- Modules renamed for clarity: `rdops`→`renderdoc_ops`, `serialize`→`jsonable`,
  `worker_main`→`headless_worker`, `protocol`→`mcp_protocol`,
  `server`→`transports`, `tools`→`tool_registry`, `router`→`backend_router`,
  `analysis`→`diagnostics`, `discovery`→`install_discovery`, and backends
  `worker/bridge/cli/mock`→`headless/live_bridge/renderdoccmd/synthetic`
  (classes renamed to match; backend name strings `cli`→`renderdoccmd`,
  `mock`→`synthetic`, with `backend="mock"` kept as a legacy alias).
- Dedupe: `public_instances()` (token stripping), `_overview_and_draws()`,
  backend package exports.
- Added `AGENTS.md` / `CLAUDE.md`; README badges, layout, contributing.

## 1.0.0 — 2026-12-19

Initial release.

- MCP 1.0 legacy revisions (2024-11-05 … 2025-11-25) and MCP 2.0 stateless
  revision (2026-07-28) served from one endpoint, stdio + Streamable HTTP,
  zero runtime dependencies, era detected per request.
- Three backends: headless replay in an isolated worker subprocess, live
  qrenderdoc bridge extension (multi-window, token + file-IPC fallback),
  renderdoccmd for capture/inject/convert/thumbnail.
- 55 tools in core/full/expert profiles: events/passes/pipeline/bindings/
  descriptors/shaders/cbuffers/resources/pixel history/shader debug/counters/
  diagnostics/export/shader edit/diff/assertions/reports/batch/live UI,
  plus gated expert eval and live API search.
- Evidence labels (measured/derived/estimated/heuristic/synthetic),
  summary-first pagination, capped payloads with truncation markers.
- Targets RenderDoc v1.47; introspects the running module so newer API
  surface is discoverable via search_api.
- CLI: serve / doctor / print-config / install-extension / tools / call / demo.
- Synthetic mock backend for demos and tests; real replay labelled UNVERIFIED
  until exercised on a machine with RenderDoc + GPU.
