# Changelog

## Unreleased

- Remote split-client backend: `open_capture backend=remote`
  (`remote_url` or `RENDERDOC_MCP_REMOTE`) forwards ops to another
  instance's HTTP MCP endpoint — GPU workstation replays, laptop asks.
- `profile_report` (full): RGP-style per-pass timing table with
  share-of-frame and optional CSV.

- Restrict remote destinations, separate outbound authentication, map
  replay operation names to public tools, and enforce read-only output checks.
- Sum pass timings before pagination, preserve synthetic evidence, filter
  failed fragments, and run both bad-pixel probes in their requested modes.
- Keep debug session IDs unique, return paginated investigation entries,
  and reject named constant edits without verified offsets.

Tool counts: core 31 / full 66 / expert 68. Tests: 72.

## 1.5.0 — 2026-12-27

- `trace_bad_pixel` (full): pixel_history → last writer → dossier →
  NaN/outlier neighbourhood probe → derived next steps, one call.
- `shader_debug_session` (full): stepwise cursor over a debug_shader
  trace (start|step|back|goto|vars|close), states fetched once.

Tool counts: core 31 / full 65 / expert 67. Tests: 64.

## 1.4.0 — 2026-12-27

Deferred mechanisms from the exploration round, landed locally.

- `capture_context` (full): persistent per-capture aliases + notes in a
  sidecar JSON (Bread parameter aliases / JinxiangW capture context).
- Path-addressed resources (rdc-cli style):
  `renderdoc://capture/{id}/passes|graph|worklist` and
  `.../draws/{event}/pipeline|bindings|dossier`.
- `RENDERDOC_MCP_READONLY=1` blocks write tools at the protocol layer
  (RenderEye read-only stance, opt-in).
- `event_dossier` token budget (`max_chars` drops bindings first).
- Unity export manifest gains shaders, pass order and import steps.

Tool counts: core 31 / full 63 / expert 65. Tests: 62.

## 1.3.0 — 2026-12-27

GitHub/X exploration round (see docs/AUDIT.md addendum; X surfaced no
results, stated honestly). Mechanisms distilled, original code:

- `event_dossier` (core): one bounded call - event, owning pass,
  pipeline, bindings.
- `analysis_worklist` (core): ranked next investigation steps from
  overview + diagnostics, focus=performance|correctness.
- `probe_texture_regions` (full): find sparse/active/bad areas without
  exporting the texture; modes luma|max_rgb|alpha|nan_inf|local_outlier|
  gradient.
- `compare_events` (full): pipeline-state diff between two events.
- `investigation` (full): pin evidence notes during a debugging session,
  summarize the case later.

Tool counts: core 31 / full 62 / expert 64. Tests: 58.

## 1.2.0 — 2026-12-27

Self-evolution round: deferred Bread mechanisms + usability hardening.

- `region_query` (full): which draws wrote a screen region - grid-sampled
  pixel histories ranked by passed samples (agent form of circling a spot
  on the render target). Derived evidence, sampling limits stated.
- `cbuffer_edit` by variable name: `{name, values}` resolves byte offset
  and patch type from shader reflection; unknown names list known ones.
- `visualize_shader` injection is declaration-aware (any GLSL `out vec4`
  name, insert when never assigned) and handles HLSL struct-field outputs.
- `frame_graph`: intra-pass resource use reported; `detail=resources`
  puts resource nodes in the Mermaid graph.
- `assert_check` gains `pass` kind (exists + min/max draws) for CI.

Tool counts: core 29 / full 57 / expert 59. Tests: 53.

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

Real-device fixes (2026-12-20, second Vulkan capture round, frame 438):

- Fix: bridge TCP bind uses `SO_EXCLUSIVEADDRUSE` on Windows; `SO_REUSEADDR`
  let a second qrenderdoc window claim the same LISTEN port, so clients
  reached the wrong window and failed with bad token.
- Fix: `live_ui view_texture` calls the v1.47
  `ViewTexture(ResourceId, CompType, bool)` signature instead of ints.
- Fix: real-backend `list_resources` builds explicit dicts for the `all`
  kind (ResourceDescription proxies degraded to strings, crashing
  `frame_graph`) and adds the `resource_id` alias on textures/buffers.
- Fix: `visualize_shader` reports `applied` only when the backend actually
  registered a replacement (synthetic answers encodings for every mode).
- Verified on real hardware: frame_graph, cbuffer_edit preview (measured),
  visualize_shader GLSL→SPIR-V hot-replace + restore, view_texture.

Tool counts: core 29 / full 56 / expert 58. Tests: 47.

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
