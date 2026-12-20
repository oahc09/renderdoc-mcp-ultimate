# renderdoc-mcp-ultimate — design

Outcome: one MCP server that a graphics programmer installs in one command and
that lets an AI agent debug any RenderDoc capture — live in qrenderdoc or
headless from `.rdc` — with structured, evidence-labelled results, on both
MCP protocol eras, against the user's installed RenderDoc (target: v1.47).

## Architecture

```
MCP client (Claude/Codex/Cursor/VS Code/…)
  │  stdio NDJSON  ──or──  Streamable HTTP (127.0.0.1, token optional)
  ▼
renderdoc-mcp-ultimate (Python ≥3.10, zero runtime dependencies)
  cli.py        serve / doctor / print-config / install-extension / call / demo
  transports.py     stdio NDJSON + Streamable HTTP transports
  mcp_protocol.py   MCP 1.0 legacy handshake + MCP 2.0 stateless (2026-07-28)
  tool_registry.py      registry (58 tools), profiles core/full/expert, schemas
  backend_router.py     capture_id -> backend routing, path confinement, doctor
  install_discovery.py  RenderDoc install / module / renderdoccmd discovery
  diagnostics.py   derived diagnostics, diff, assertions, reports (server-side)
  backends/
    headless.py   headless: subprocess running renderdoc_ops.py under RENDERDOC_PYTHON
    live_bridge.py   live: qrenderdoc extension over TCP JSON-lines (+file IPC)
    renderdoccmd.py  capture/inject/convert/thumb/embed/extract via renderdoccmd capture/inject/convert/thumb/embed/extract
    synthetic.py     synthetic capture for tests/demo (labelled synthetic)
  renderdoc_ops.py      op implementations against `renderdoc` module (py3.8-compatible,
                shared verbatim by worker and qrenderdoc extension)
  jsonable.py  generic, bounded, human-readable object → JSON
```

Key decisions:

- **Zero-dependency protocol layer.** SDKs pin one era; the wire is small.
  Implementing it directly serves legacy `initialize` clients and modern
  stateless clients from one endpoint, and keeps install to `pip install .`
  or even `python -m renderdoc_mcp_ultimate` from a checkout.
- **Explicit capture handles** (`capture_id`) instead of session state —
  required by MCP 2.0 statelessness, and enables multi-capture diff.
- **Worker subprocess for headless replay.** The `renderdoc` Python module is
  ABI-locked to the Python RenderDoc was built with (bundled 3.8 in v1.46+)
  and can crash on hostile captures. A worker with configurable interpreter
  isolates both. The qrenderdoc extension runs the same `renderdoc_ops.py` in-process
  (blocking controller), so live and headless return identical shapes.
- **Generic serializer + live introspection.** RenderDoc's Python API is huge
  and grows each release. Instead of hand-mapping every struct, `jsonable.py`
  walks public attributes with depth/item/byte caps, renders enums by name and
  ResourceIds as strings; `search_api` introspects the running module. New
  RenderDoc fields appear automatically; nothing is fabricated when absent.
- **Summary-first, detail on demand.** Every list paginates (`limit`/`offset`),
  every heavy payload is capped with `truncated` markers, `detail=summary|full`
  switches verbosity. Profiles keep the default tool list small.
- **Evidence labels.** Results carry `evidence: measured|derived|estimated|
  heuristic|synthetic` where applicable; heuristics list their inputs.
- **Safety defaults.** HTTP binds loopback; bridge uses a per-instance token
  file (0600); `eval_python` is expert-profile and off unless
  `--enable-eval`; optional `RENDERDOC_MCP_ROOTS` confines file paths;
  destructive tools are annotated as such.

## MCP era mapping

| | MCP 1.0 (legacy) | MCP 2.0 (modern) |
|---|---|---|
| Revisions | 2024-11-05, 2025-03-26, 2025-06-18, 2025-11-25 | 2026-07-28 |
| Lifecycle | `initialize` + `notifications/initialized`, session id on HTTP | no handshake; `server/discover`; per-request `_meta` |
| Version field | negotiated in `initialize` | `io.modelcontextprotocol/protocolVersion` in `_meta` (+ `MCP-Protocol-Version` header) |
| Result shape | content (+structuredContent ≥2025-06-18) | + `resultType:"complete"`, `ttlMs`/`cacheScope` on cacheable lists, serverInfo in `_meta` |
| Errors | JSON-RPC errors; tool errors `isError` | same + `-32022` unsupported version, `-32020` header mismatch |

Era is detected per request, so one server instance serves both.

## RenderDoc coverage target (v1.47)

APIs: Vulkan 1.4, D3D11, D3D12 (SM6.9 captures), OpenGL 3.2–4.6, GLES 2.0–3.2;
platforms Windows/Linux/Android captures, remote replay. Controller surface
covered by tools: root actions/events, pipeline state (common + API-specific),
bindings/descriptors (stores, access, locations — bindless), shaders
(reflection, source, disassembly targets, encodings, build/replace/restore,
custom shaders), cbuffers, resources/textures/buffers + usage, texture
min/max/histogram/pick/pixel-history, post-VS/mesh data, shader debugging
(pixel/vertex/compute/mesh thread, ContinueDebug paging), counters, debug
messages, structured data (incl. annotations chunks), save texture, capture
file sections/dependencies/convert/thumbnail, target/remote device protocols,
fatal-error status, replay cache control. See docs/COVERAGE.md for the
method-by-method map and what remains unverified without a GPU.
