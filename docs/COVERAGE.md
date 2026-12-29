# RenderDoc coverage ledger

Target: **RenderDoc v1.47** (2026-10-31). Status vocabulary:
**implemented** (code written against the documented API) ·
**verified** (exercised by tests here) · **UNVERIFIED** (needs a machine with
RenderDoc + GPU; the build environment has neither). Nothing below claims
real-replay verification that did not happen.

## ReplayController → tool/op

| RenderDoc API | Surface | Status |
|---|---|---|
| GetRootActions / action tree | list_events, get_event, find_events, frame_overview, list_passes | implemented, mock-verified, real verified (Vulkan/Win live bridge, 2026-12-19: list_events, frame_overview, list_passes) |
| SetFrameEvent | set_event (+ implicit cursor on most tools) | implemented, real verified via implicit cursor (pick_pixel/export at event) |
| GetPipelineState (common PipeState) | pipeline_state, get_bindings, vertex_inputs | implemented, UNVERIFIED |
| GetVulkan/D3D11/D3D12/GLPipelineState | pipeline_state detail=full | implemented (generic serializer), UNVERIFIED |
| GetDescriptorAccess / Locations / Stores / Descriptors / SamplerDescriptors | descriptors, get_bindings | implemented, UNVERIFIED |
| GetShader / entry points / reflection / source | list_shaders, get_shader, search_shaders | implemented, UNVERIFIED |
| DisassembleShader / targets | disassemble_shader | implemented, UNVERIFIED |
| GetCBufferVariableContents | cbuffer_contents | implemented, UNVERIFIED |
| GetResources / GetTextures / GetBuffers | list_resources, resource_info | implemented, real verified (resource_info; v1.47 has no ResourceId.FromString/int ctor — numeric ids now resolve via GetResources) |
| GetUsage | resource_usage, find_events (reverse) | implemented, UNVERIFIED |
| GetTextureData / SaveTexture | read_texture, export | implemented, real verified (export render_target PNG) |
| GetBufferData | read_buffer, export | implemented, UNVERIFIED |
| PickPixel / PixelHistory | pick_pixel, sample_texture_region, pixel_history | implemented, mock-verified, real verified (pick_pixel); pixel_history UNVERIFIED |
| GetMinMax / GetHistogram | texture_stats | implemented, UNVERIFIED |
| GetPostVSData | post_vs_data, mesh_info, export mesh | implemented, UNVERIFIED |
| DebugPixel / DebugVertex / DebugThread / DebugMeshThread / ContinueDebug / FreeTrace | debug_shader (capped paging) | implemented, mock-verified, real UNVERIFIED |
| EnumerateCounters / DescribeCounter / FetchCounters | counters, action_timings | implemented, real verified (action_timings/EventGPUDuration); other counters UNVERIFIED |
| GetDebugMessages | debug_messages, assert clean | implemented, real verified (assert clean, 0 errors) |
| GetStructuredFile / chunks | structured_query, get_event chunk | implemented, UNVERIFIED |
| BuildCustomShader / BuildTargetShader / ReplaceResource / RemoveReplacement | shader_edit | implemented, UNVERIFIED |
| AddFakeMarkers | open_capture fake_markers | implemented, UNVERIFIED |
| ClearReplayCache / ReloadShaderDebugInfo / FileChanged / fatal error | replay_control | implemented, UNVERIFIED |
| GetAPIProperties / frame info | capture_status, frame_overview | implemented, real verified |
| CreateOutput / window systems (in-window preview) | — | not exposed: headless/agent use does not need a preview window; live UI covers it |
| CreateRGPProfile | — | not exposed (AMD RGP-specific); candidate for expert profile |
| ReplayLoop / CancelReplayLoop | internal to worker lifecycle | n/a |

## CaptureFile / device / CLI

| Capability | Surface | Status |
|---|---|---|
| OpenFile metadata, sections list/extract, dependencies embed/remove | capture_info, capture_sections | implemented, UNVERIFIED |
| Convert | convert_capture (API, renderdoccmd fallback) | implemented, UNVERIFIED |
| renderdoccmd capture / inject / thumb / version | capture_frame, thumbnail, doctor | implemented, UNVERIFIED (no renderdoccmd here) |
| Device protocols / remote devices (Android) | list_targets | implemented, UNVERIFIED; Android scripting is fragile upstream — labelled as such |
| Remote replay server | — | not exposed in 1.0; list_targets reports devices only |

## Protocol / product

| Capability | Status |
|---|---|
| MCP legacy 2024-11-05 … 2025-11-25 (stdio + HTTP session) | verified by tests |
| MCP modern 2026-07-28 (discover, _meta, headers, -32020/-32022) | verified by tests |
| Tool profiles core 31 / full 66 / expert 68, eval gating | verified by tests |
| Remote split-client backend | authenticated loopback HTTP and tool aliases verified with synthetic replay. Cross-host replay UNVERIFIED |
| profile_report per-pass table | synthetic and 60-event controller fixture verified. Real per-pass totals UNVERIFIED |
| trace_bad_pixel / shader_debug_session | synthetic failed-fragment, NaN and concurrent session cases verified. Real traces UNVERIFIED |
| capture_context sidecar aliases/notes | verified by tests (temp registry) |
| Path-addressed resources + RENDERDOC_MCP_READONLY gate | verified by tests including inline reads vs file output |
| event_dossier / analysis_worklist / compare_events / investigation | verified on synthetic |
| probe_texture_regions (luma/nan_inf/local_outlier/gradient) | verified on synthetic; real texture UNVERIFIED |
| region_query (grid pixel-history aggregation) | derived; verified on synthetic, real capture UNVERIFIED |
| cbuffer_edit by variable name (reflection offset/type) | verified on synthetic; real reflection shapes UNVERIFIED |
| assert pass kind (exists + draw range) | verified by tests |
| frame_graph (pass/resource edges + Mermaid) | derived; verified on synthetic AND real Vulkan capture (2026-12-20). Real-backend `list_resources` had to build explicit dicts (ResourceDescription proxies degrade to strings under to_jsonable); single-pass captures yield 0 cross-pass edges by design |
| cbuffer_edit preview (patched bytes + diff) | verified on synthetic AND real capture (measured, 496-byte block, 1 diff entry); apply needs fork buffer-override API, upstream Python has none |
| visualize_shader (output rewrite + optional hot-replace) | injection verified on synthetic/HLSL patterns; real compile VERIFIED 2026-12-20 (GLSL source override → BuildTargetShader SPIR-V hot-replace on Vulkan, restore_all freed it). Bound SPIR-V shaders have no readable source: `no_source` is the honest answer unless source is supplied |
| Mock end-to-end (open→overview→pipeline→pixel→analyze→diff→assert→export) | verified by tests, evidence=synthetic |
| No-RenderDoc degradation (doctor + explicit errors) | verified by tests |
| Extension install copy completeness | verified by tests |
| Live qrenderdoc bridge on Windows | verified 2026-12-19 (v1.47; required adding mandatory `extension_api: 1` to extension.json, which qrenderdoc silently skips otherwise); multi-window verified 2026-12-20 after fixing Windows `SO_REUSEADDR` port sharing (second bridge claimed the same LISTEN port; now `SO_EXCLUSIVEADDRUSE`) and the v1.47 `ViewTexture(ResourceId, CompType, bool)` signature |
| Live qrenderdoc bridge on Linux | UNVERIFIED |
| Real captures: Vulkan | verified 2026-12-19 (pbr_demo frame 14951, 1280x720 4xMSAA, live bridge: open/status/overview/events/analyze/assert/pick_pixel/export/timings); re-verified 2026-12-20 on frame 438 incl. frame_graph, cbuffer_edit preview, visualize_shader hot-replace+restore, live_ui view_texture |
| Real captures: D3D11 / D3D12 / GL / GLES | UNVERIFIED |
| GPU counter values on real drivers | EventGPUDuration verified (Vulkan/Win); values vary with replay warm-up (cold ~1.5 ms vs warm ~0.1 ms total for this frame) |
| Shader-debug traces on real drivers | UNVERIFIED |

## Known limits (honest)

- Passes are derived from marker regions; captures without markers get one
  synthetic pass (labelled derived). `fake_markers` helps.
- Unity export is an import-ready manifest + assets, not a `.unitypackage`.
- Texture-purpose/lighting "analysis" from prior art is deliberately not
  claimed; `analyze` findings are labelled heuristic where they guess.
- One headless worker process serializes replay ops (RenderDoc replay is
  single-controller per capture); throughput work is future, correctness first.
- MSAA attachments with `storeOp=DONT_CARE` read as undefined after
  `vkCmdEndRendering`: pick/export at the last draw event of the pass, not at
  the pass-boundary event (observed on the Vulkan capture above).
- `analyze`'s uncompressed_texture heuristic also fires on render-target
  attachments, which cannot be block-compressed; treat those hits as noise.
- Post-review fixes (live `view_texture` session binding, replacement-shader
  lifecycle/canonical keys, leading-zero id normalization) are regression-
  verified against a faked v1.47 API surface (tests/test_resource_ids.py);
  live re-verification awaits a new capture — the original temp .rdc was
  auto-deleted by RenderDoc when the last qrenderdoc window closed.
- qrenderdoc rewrites UI.config on exit: an instance started before the
  bridge was enabled drops it from AlwaysLoad_Extensions when it closes.
  Re-enable after such an exit, or restart all instances after installing.
- `capture_frame mode=launch` with a `timeout` kills the launcher when it
  expires, taking the hooked app with it — before a hotkey capture can be
  triggered. For interactive F12 captures launch detached (no timeout) and
  poll with `mode=wait`.
- `visualize_shader` only claims `applied` when the backend registered a
  replacement; the synthetic backend answers encodings for every
  shader_edit mode and is reported as return-only.
