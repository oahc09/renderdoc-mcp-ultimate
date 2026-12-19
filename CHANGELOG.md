# Changelog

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
