# Audit of nine RenderDoc MCP projects (2026-12-19)

Method: shallow-cloned each repository named by the user, read README, license,
package metadata and source layout/tool registries. No third-party code was run
or copied; mechanisms were re-implemented originally. Commit dates are the
cloned HEAD author dates. Tool counts are as claimed by each README/registry
and were spot-checked against source, not executed.

| # | Project | HEAD | License | Stack / transport | Tools | Backend | Strength to absorb | Weakness / rejection |
|---|---------|------|---------|-------------------|-------|--------------------|--------------------|----------------------|
| 1 | halby24/RenderDocMCP | 2026-01-21 | MIT | Python, FastMCP 2, stdio | ~13 | qrenderdoc extension, file IPC (embedded Python lacks socket on Windows) | File-IPC fallback; service split (action/pipeline/resource/search); timing | Small tool surface; Windows/D3D11-tested only; single window |
| 2 | jiaboli-github/renderdoc-mcp | 2026-05-19 | MIT | C++17, own MCP stdio, bundled renderdoc.dll (pinned v1.43) | 59 | Headless replay API linked directly + CLI twin | Widest structured surface: diff engine, assertions for CI, pass deps, shader edit, export, snapshot; CLI+MCP parity; skills pack | Windows-centric binary; pinned RenderDoc version; build needs RenderDoc source; MCP 1.x era only |
| 3 | Linkingooo/renderdoc-mcp | 2026-03-06 | **none** | Python, official mcp>=1, stdio | 42 (10 high-level) | Headless `renderdoc` Python module in-process | High-level one-call diagnostics (mobile risks, precision, negative values, reflection mismatch, overdraw, bandwidth); human-readable enums; prompts | No license → mechanism only, no code; in-process module ABI pain (Python version must match); crash kills server |
| 4 | Hengle/RenderDocMCP2 | 2026-04-14 | MIT | Python, mcp>=1, stdio | 37 | qrenderdoc extension, file IPC | Texture purpose identification, shader reverse, Unity export, lighting analysis, launch_renderdoc | Fork-lineage of #1; heuristic claims (reverse/identify) need evidence labels; single window |
| 5 | JinxiangW/renderdoc-mcp | 2026-09-30 | **none** | Python, FastMCP>=3.2 | 50 | Live bridge (multi-window) + offline adapter | Summary-first/token economy, packet abstraction, marker/pass filters everywhere, reverse lookup first-class, capture context sidecar, TA workflows, skill pack | No license → mechanism only; D3D11/12 focus; RenderDuck camera is frontend-specific (rejected as core, kept as optional live_ui note) |
| 6 | Azuredusk026/renderdoc-mcp-analyzer | 2026-04-13 | MIT | Python, mcp, stdio | 7 | Headless module + cache + HTML report | Async analysis tasks, result cache, batch analyze, VRAM audit, localized HTML report, instant file info | Tiny surface; requires recompiling RenderDoc Python bindings (worst onboarding); report-first not interactive |
| 7 | KallkaGo/RenderDocMCPFusion | 2026-11-08 | MIT | Python 3.11+, mcp==1.30 pinned, stdio connector → shared Hub over loopback Streamable HTTP w/ token | 44 | GUI bridge + bundled headless engine (vendored #2 v0.3.0, RenderDoc 1.46, provenance.json with hashes) | Multi-client shared hub, capture handles, connector/hub split, provenance & capability manifest, print-config onboarding, window reuse across restarts | Windows x64 only; pinned old MCP SDK; bundled binaries (size/trust); GUI+headless tool parity gaps |
| 8 | EdenLabs/agentic-renderdoc | 2025 (MIT) | MIT | Python, mcp>=1.26<2, stdio | 4 | qrenderdoc extension, TCP JSON-lines loopback; headless via renderdoccmd remoteserver | Radical simplicity: Eval + Search-API (live introspection, always version-true) + Get-Texture image + Instance; preloaded utilities (inspect, diff_state) | Eval = arbitrary code execution by design (must be gated, off by default); 4 tools = model must write code for everything (token/error cost); no structured diff/assert |
| 9 | SleepEaaarly/RenderDocMCP | 2026 | MIT (HALBY) | Fork of #1 | ~13+ | Extension, file IPC | All-API buffer contents fix; remote-device replay | Fork delta small; inherits #1 limits |

## Cross-cutting findings

1. **Two backend families, both necessary.** Headless replay (#2,#3,#6,#7-headless)
   is scriptable/CI-friendly but needs a GPU/driver matching the capture and a
   Python ABI match for the `renderdoc` module. Live GUI bridge (#1,#4,#5,#7-GUI,#8)
   reuses the user's open qrenderdoc (already replaying, UI navigation) but needs
   extension install and IPC. Ultimate supports both behind one op protocol,
   plus `renderdoccmd` CLI backend for capture/convert/thumb/sections.
2. **Crash/ABI isolation is the missing piece.** In-process module (#3,#6) dies
   with the server and breaks on Python version mismatch. Ultimate runs the
   `renderdoc` module in a **worker subprocess** with a configurable interpreter
   (`RENDERDOC_PYTHON`), JSON-lines RPC, timeouts and restart.
3. **Tool count vs token cost.** 4 tools (#8) pushes work into Eval code;
   59 tools (#2) costs context every session. Ultimate: **profiles**
   (core 28 default, full, expert) + summary-first pagination everywhere (#5).
4. **Nobody speaks MCP 2.0.** All pin MCP 1.x SDKs (mcp 1.30, FastMCP 2/3).
   Ultimate implements the wire protocol directly (zero dependencies):
   legacy handshake revisions 2024-11-05…2025-11-25 **and** modern stateless
   2026-07-28 (`server/discover`, per-request `_meta`, header validation).
5. **Nobody targets RenderDoc 1.47.** Pins seen: 1.43 (#2), 1.46 (#7).
   Ultimate introspects the live module (`search_api`, generic serializer) so
   new API surface is discoverable, and explicitly covers 1.44–1.47 additions
   (annotations via structured data, descriptor access/locations, mesh-thread
   debug, unbounded cbuffer arrays in shader debug, VK_KHR_device_address_commands
   captures replay through the same controller).
6. **Evidence discipline.** Heuristic tools (#3,#4,#6) present guesses as facts.
   Ultimate labels every derived result `measured|derived|estimated|heuristic`
   and returns the inputs it used.
7. **Licensing.** #3 and #5 have no license: ideas only. Others MIT: still
   re-implemented originally; attribution in NOTICE.md. No bundled RenderDoc
   binaries (unlike #7): discover the user's install instead.

## Disposition counts

9/9 audited. Mechanisms absorbed: dual backend + file-IPC fallback (#1,#9),
diff/assert/CLI parity (#2), diagnostics + readable enums (#3), export/identify
with evidence labels (#4), summary-first packets + multi-window (#5),
async/cache/batch/report/VRAM (#6), hub/handles/provenance/print-config (#7),
search_api + gated eval + image texture (#8). Rejected: arbitrary eval by
default, bundled binaries, pinned SDK/RenderDoc, RenderDuck-only camera as
core, recompiling bindings as onboarding.

## Addendum 2026-12-20: Straw1997/renderdocBread (BreadUltra)

Not an MCP server: a RenderDoc fork (1.46 base, MIT, Windows portable,
embedded AI in qrenderdoc). Audited from README + commit history at
`3906e66` (2026-12-18); mechanism only, no code copied.

Absorbed in v1.1.0: frame flow graph -> `frame_graph`; CBuffer live edit
-> `cbuffer_edit` (preview everywhere; apply needs the fork's C++ buffer
override, upstream Python API has none - stated honestly in-tool);
shader intermediate visualization -> `visualize_shader` +
`visualize_variable` prompt.

Deferred: RT region annotation -> region_query (pixel_history exists);
parameter aliases / project association (sidecar context); Unity effect
restoration (export bundle could grow mesh+texture+shader+params).
Rejected: "AI 破甲" safety-boundary bypass, agent monitor UI, mesh/UV
viewer GUI, forking RenderDoc itself (lags upstream, 1.46 vs 1.47).

## Addendum 2026-12-27: GitHub/X exploration round

Searched GitHub (renderdoc mcp / ai agent / shader debugging) and the web
for X discussion (no X results surfaced; stated, not invented). New since
the original nine: BANANASJIM/rdc-cli (212 stars, Unix text streams,
path-addressed capture contents, split client/remote), formetaohy/Godray
(39, token-efficient CLI, Metal), Latias94/renderdog (7, Rust in-app API
+ automation MCP), scarletfantasy/renderdoc-mcp (33, AI-first v2 surface),
taqu/RenderEyeMCP (read-only live bridge, never moves GUI selection),
zajalist/shadereye (shader compile/render/test MCP).

Absorbed in v1.3.0 (mechanisms, original code): event dossier + analysis
worklist + probe_texture_regions (nan_inf/local_outlier/gradient) +
investigation evidence workspace (scarletfantasy); compare_events
(EdenLabs diff_state). Deferred: rdc-cli path addressing as a resource
URI scheme, split-client remote replay, RenderEye read-only live mode
flag, Godray token-budget output mode. Rejected: rebuilding the renderdoc
Python module from source as onboarding (rdc-cli), Rust rewrite.
