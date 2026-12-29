# RenderDoc MCP Ultimate

[![CI](https://github.com/oahc09/renderdoc-mcp-ultimate/actions/workflows/ci.yml/badge.svg)](https://github.com/oahc09/renderdoc-mcp-ultimate/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python ≥3.10](https://img.shields.io/badge/python-%E2%89%A53.10-blue.svg)](pyproject.toml)
[![MCP 1.0 + 2.0](https://img.shields.io/badge/MCP-1.0%20%2B%202.0-purple.svg)](docs/PROTOCOL.md)
[![RenderDoc v1.47](https://img.shields.io/badge/RenderDoc-v1.47-green.svg)](docs/COVERAGE.md)

**One MCP server for RenderDoc frame debugging — MCP 1.0 and MCP 2.0, headless
and live, zero dependencies.**

[中文说明](README_CN.md) · [Tool catalog](docs/TOOLS.md) ·
[Protocol notes](docs/PROTOCOL.md) · [Coverage ledger](docs/COVERAGE.md) ·
[Design](docs/DESIGN.md) · [Prior-art audit](docs/AUDIT.md)

Nine open-source RenderDoc MCP projects each solved part of the problem:
headless replay, live qrenderdoc bridges, one-call diagnostics, diff,
assertions, async reports, multi-client hubs, eval-style introspection.
This project distills those mechanisms (original implementation; see
[NOTICE.md](NOTICE.md)) into one server and fixes what none of them had:
crash/ABI isolation, explicit capture handles for stateless MCP 2.0,
evidence-labelled heuristics, and support for the latest RenderDoc (v1.47).

## Highlights

- **MCP 1.0 + 2.0 from one endpoint.** Legacy handshake revisions
  `2024-11-05` … `2025-11-25` and the stateless `2026-07-28` revision
  (`server/discover`, per-request `_meta`, header validation) over stdio or
  Streamable HTTP. Era is detected per request; no SDK pinning.
- **Three backends, one tool surface.** Headless replay of `.rdc` files in an
  isolated worker subprocess, a live qrenderdoc bridge extension that reuses
  the capture you already have open (multi-window), and `renderdoccmd` for
  capture/inject/convert/thumbnail.
- **68 tools, profiled.** `core` (31, default) keeps context small, `full`
  (66) adds descriptors/shader-edit/sections/reports, `expert` (68) adds
  live API search and a gated `eval_python` (off unless `--enable-eval`).
- **Summary-first, paginated, capped.** Overviews and pass lists before
  detail; every list takes `limit`/`offset`; bytes/text are capped with
  explicit truncation markers.
- **Evidence labels.** Every result says `measured`, `derived`, `estimated`,
  `heuristic`, or `synthetic` — a mobile-GPU guess never poses as a counter.
- **Diff + assertions for CI.** Compare two captures (summary/draws/
  pipeline/resources/framebuffer) and assert draw counts, pixel values,
  pipeline state, or a clean debug log, with a non-zero CLI exit on failure.
- **Latest RenderDoc.** Targets v1.47 (Oct 2026) and introspects the running
  `renderdoc` module (`search_api`), so new API surface appears without an
  update; older installs keep working.
- **Zero runtime dependencies.** Python ≥ 3.10 standard library only. No
  bundled RenderDoc binaries — it discovers your install.

## Quick start

```bash
pip install .            # or run from a checkout: PYTHONPATH=src python3 -m renderdoc_mcp_ultimate
renderdoc-mcp-ultimate doctor          # check RenderDoc discovery
renderdoc-mcp-ultimate print-config    # MCP client config (generic/claude/codex/cursor/vscode)
renderdoc-mcp-ultimate demo            # synthetic end-to-end demo, no RenderDoc needed
```

Point your MCP client at it (example):

```json
{
  "mcpServers": {
    "renderdoc": {
      "command": "renderdoc-mcp-ultimate",
      "args": ["--profile", "core"]
    }
  }
}
```

Then ask your agent: *"Open frame.rdc, give me the frame overview, find the
slowest pass, and tell me why the center pixel is black."*

### Live mode (qrenderdoc)

```bash
renderdoc-mcp-ultimate install-extension
```

Restart qrenderdoc, enable **RenderDoc MCP Ultimate Bridge** under
Tools → Manage Extensions, open a capture. `open_capture` with no path
attaches to it; `live_ui` can jump the UI to an event or texture.

### HTTP mode

```bash
renderdoc-mcp-ultimate serve --http --port 8765 --token "$RENDERDOC_MCP_TOKEN"
# POST http://127.0.0.1:8765/mcp   (loopback by default, Origin checked)
```

### CLI / CI

```bash
renderdoc-mcp-ultimate call frame_overview --capture frame.rdc
renderdoc-mcp-ultimate call assert_check --capture frame.rdc \
  --args '{"assertions":[{"kind":"count","field":"draws","op":"le","expected":500},{"kind":"clean"}]}'
```

## Configuration

| Variable | Meaning |
|---|---|
| `RENDERDOC_PATH` | RenderDoc install directory |
| `RENDERDOC_MODULE_PATH` | Directory containing the `renderdoc` Python module |
| `RENDERDOC_CMD` | Path to `renderdoccmd` |
| `RENDERDOC_PYTHON` | Interpreter matching the module ABI (v1.46+ bundles Python 3.8) |
| `RENDERDOC_MCP_ROOTS` | `os.pathsep`-separated roots confining file access |
| `RENDERDOC_MCP_TOKEN` | Bearer token required for incoming HTTP requests |
| `RENDERDOC_MCP_REMOTE` | Exact trusted MCP endpoint for `backend=remote`. Without it only explicit loopback URLs are accepted. Redirects are disabled. |
| `RENDERDOC_MCP_REMOTE_TOKEN` | Outgoing bearer token sent only to the configured endpoint. Use HTTPS or a trusted tunnel for remote traffic. |
| `RENDERDOC_MCP_READONLY` | Set to `1` to block write tools. Inline reports and texture reads remain available without output paths. |
| `RENDERDOC_MCP_REGISTRY` | Live-bridge instance registry directory |

## Safety

HTTP binds loopback by default and checks `Origin`; the live bridge uses a
per-instance token file (0600 where the OS supports it); `eval_python` needs
both the expert profile and `--enable-eval`; write/destructive tools carry
MCP annotations. Treat the HTTP token like a password if you expose it.

## Verification status

Protocol (both eras, stdio + HTTP), tool registry, mock end-to-end, CLI and
extension installation are covered by the test suite (`python3 -m unittest
discover -s tests`). **Real RenderDoc replay is UNVERIFIED in the build
environment** (no RenderDoc/GPU there): headless and live paths are written
against the documented v1.47 Python API and degrade with explicit errors
when RenderDoc is absent. Run `doctor` on your machine first; reports from
real captures (Vulkan/D3D11/D3D12/GL/GLES, Android) are welcome.

## Repository layout

```
src/renderdoc_mcp_ultimate/   cli, transports, mcp_protocol, tool_registry, backend_router, backends, renderdoc_ops
extension/                    qrenderdoc live bridge (install-extension copies it)
docs/                         AUDIT · DESIGN · PROTOCOL · TOOLS · COVERAGE
tests/                        unittest suite (mock backend, no RenderDoc needed)
skills/renderdoc-ultimate/    agent workflow skill
examples/                     MCP client configuration
```

## Contributing

Start with [AGENTS.md](AGENTS.md) — layout, hard rules (zero dependencies,
Python 3.8 compatibility for the in-RenderDoc modules, evidence labels),
how to add a tool, and the verification-honesty standard in
[docs/COVERAGE.md](docs/COVERAGE.md). Real-capture verification reports
(Vulkan/D3D11/D3D12/GL/GLES/Android) are the most valuable contribution
right now.

## License

MIT. Original implementation; mechanisms distilled from prior art are
attributed in [NOTICE.md](NOTICE.md). RenderDoc is © Baldur Karlsson and
contributors; this project is not affiliated with RenderDoc.
