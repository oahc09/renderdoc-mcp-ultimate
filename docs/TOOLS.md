# Tool catalog

Generated from the registry in `src/renderdoc_mcp_ultimate/tool_registry.py` —
the registry is the source of truth; this file is a readable snapshot.

Profiles: **core** 31 tools (default) · **full** 66 · **expert** 68 (adds gated eval + API search).

## core

### `event_dossier`

One bounded call for an event: action, owning pass, pipeline state and bindings. Prefer over separate calls.

- Arguments: `capture_id`, `event_id`, `max_chars`
- Required: `event_id`
- Read-only: yes

### `analysis_worklist`

Ranked next investigation steps from overview + diagnostics (focus=performance|correctness). Heuristic starting point, verify with measured tools.

- Arguments: `capture_id`, `focus`, `limit`
- Required: —
- Read-only: yes

### `doctor`

Diagnose the environment: RenderDoc install, Python module, renderdoccmd, live bridge windows, open captures. Start here when anything fails.

- Arguments: —
- Required: —
- Read-only: yes

### `list_instances`

List live qrenderdoc bridge windows and open capture handles.

- Arguments: —
- Required: —
- Read-only: yes

### `open_capture`

Open a .rdc headless (path) or attach to the capture open in qrenderdoc (no path / backend=live). Returns a capture_id handle used by every other tool. Multiple captures can be open for diff.

- Arguments: `path`, `backend`, `remote_url`, `window_id`, `capture_id`, `api_validation`, `optimisation`, `fake_markers`
- Required: —
- Read-only: no

### `close_capture`

Close a capture handle and free its replay.

- Arguments: `capture_id`
- Required: —
- Read-only: no

### `list_captures`

List .rdc files in a directory, newest first.

- Arguments: `directory`, `pattern`, `limit`, `offset`
- Required: —
- Read-only: yes

### `capture_info`

Cheap capture metadata without replay: driver, sections, dependencies, machine info. Accepts path or capture_id.

- Arguments: `path`, `capture_id`
- Required: —
- Read-only: yes

### `capture_status`

Summary of an open capture: API, frame, counts, fatal error.

- Arguments: `capture_id`
- Required: —
- Read-only: yes

### `list_events`

List frame events/actions with marker paths. kind=draws|markers|all, filter by marker substring and event range. Paginated, summary-first.

- Arguments: `capture_id`, `limit`, `offset`, `kind`, `marker`, `min_event`, `max_event`
- Required: —
- Read-only: yes

### `find_events`

Find events by name/marker text, or reverse-lookup every event that uses a resource/shader/texture (resource_id or resource_name).

- Arguments: `capture_id`, `limit`, `offset`, `resource_id`, `resource_name`, `query`
- Required: —
- Read-only: yes

### `set_event`

Move the replay cursor to an event (state after that event).

- Arguments: `capture_id`, `event_id`, `force`
- Required: `event_id`
- Read-only: no

### `frame_overview`

One-call frame summary: API, counts, passes, top draws, texture/buffer memory and largest textures.

- Arguments: `capture_id`
- Required: —
- Read-only: yes

### `list_passes`

Render passes derived from marker regions with draw/triangle counts.

- Arguments: `capture_id`
- Required: —
- Read-only: yes

### `frame_graph`

Frame flow graph: passes as nodes, resources as producer->consumer edges, plus a Mermaid flowchart. Derived from resource usage mapped to marker passes.

- Arguments: `capture_id`, `kind`, `limit`, `detail`
- Required: —
- Read-only: yes

### `pipeline_state`

Pipeline state at an event: common PipeState getters, bound shaders per stage; detail=full adds API-specific state (Vulkan/D3D11/D3D12/GL).

- Arguments: `capture_id`, `event_id`, `detail`
- Required: —
- Read-only: yes

### `get_bindings`

Shader bindings per stage (constant blocks, SRV/UAV, samplers) plus descriptor accesses at the event (bindless).

- Arguments: `capture_id`, `event_id`, `stage`
- Required: —
- Read-only: yes

### `list_shaders`

All shader resources in the capture.

- Arguments: `capture_id`, `limit`, `offset`
- Required: —
- Read-only: yes

### `get_shader`

Shader reflection + source files for the shader bound at a stage (or resource_id). Includes entry points.

- Arguments: `capture_id`, `event_id`, `resource_id`, `resource_name`, `stage`, `entry_point`
- Required: —
- Read-only: yes

### `cbuffer_contents`

Constant blocks of a bound shader; pass slot to read variable values at the event.

- Arguments: `capture_id`, `event_id`, `stage`, `slot`, `offset`, `length`
- Required: —
- Read-only: yes

### `list_resources`

Resources/textures/buffers in the capture, filterable by kind and name.

- Arguments: `capture_id`, `limit`, `offset`, `kind`, `query`
- Required: —
- Read-only: yes

### `resource_info`

Description plus texture/buffer details for one resource.

- Arguments: `capture_id`, `resource_id`, `resource_name`
- Required: —
- Read-only: yes

### `resource_usage`

Every event that uses a resource, with usage kind.

- Arguments: `capture_id`, `resource_id`, `resource_name`, `limit`, `offset`
- Required: —
- Read-only: yes

### `pick_pixel`

Read one pixel value from a texture at an event (top-left origin).

- Arguments: `capture_id`, `event_id`, `resource_id`, `resource_name`, `x`, `y`, `mip`, `slice`, `sample`
- Required: `x`, `y`
- Read-only: yes

### `pixel_history`

History of modifications to one pixel: which events wrote it, pre/post values, pass/fail reasons.

- Arguments: `capture_id`, `event_id`, `resource_id`, `resource_name`, `x`, `y`, `limit`, `offset`
- Required: `x`, `y`
- Read-only: yes

### `debug_shader`

Shader debugging trace: kind=pixel|vertex|thread|mesh_thread. Returns capped execution states (ContinueDebug paging).

- Arguments: `capture_id`, `event_id`, `kind`, `x`, `y`, `vertex_id`, `instance_id`, `index`, `group`, `thread`, `max_steps`
- Required: —
- Read-only: yes

### `counters`

GPU counters: mode=list (available + descriptions) or fetch values.

- Arguments: `capture_id`, `limit`, `offset`, `mode`, `counters`
- Required: —
- Read-only: yes

### `analyze`

Derived diagnostics with evidence labels: performance, draws, vram, mobile, state_changes, timings. Heuristics say so.

- Arguments: `capture_id`, `checks`
- Required: —
- Read-only: yes

### `export`

Export texture/render_target image, buffer bytes, post-VS mesh JSON, snapshot/bundle JSON, or Unity import manifest to output_path.

- Arguments: `capture_id`, `event_id`, `resource_id`, `resource_name`, `mode`, `output_path`, `format`, `mip`, `slice`, `stage`
- Required: `output_path`
- Read-only: no

### `diff_captures`

Compare two open captures: mode=summary|draws|pipeline|resources|framebuffer. Passes aligned by marker, draws by marker+name.

- Arguments: `capture_id_a`, `capture_id_b`, `mode`, `event_id_a`, `event_id_b`, `resource_id`, `resource_name`
- Required: `capture_id_a`, `capture_id_b`
- Read-only: yes

### `assert_check`

CI assertions against a capture: count, pixel, state, pass, clean (no error debug messages). Returns pass/fail with evidence.

- Arguments: `capture_id`, `assertions`
- Required: `assertions`
- Read-only: yes

## full

### `probe_texture_regions`

Find sparse/active/bad areas in a texture region without exporting it: channel_mode luma|max_rgb|alpha|nan_inf|local_outlier|gradient with threshold.

- Arguments: `capture_id`, `event_id`, `resource_id`, `resource_name`, `x`, `y`, `width`, `height`, `channel_mode`, `threshold`
- Required: —
- Read-only: yes

### `compare_events`

Diff pipeline state between two events in one capture (what changed between these draws?).

- Arguments: `capture_id`, `event_id_a`, `event_id_b`
- Required: `event_id_a`, `event_id_b`
- Read-only: yes

### `investigation`

Debugging-session workspace: action=create|pin|focus|summary|list|close. Pin evidence notes as you go, summarize the case later.

- Arguments: `capture_id`, `limit`, `offset`, `action`, `investigation_id`, `title`, `focus`, `tool`, `note`, `event_id`, `resource_id`
- Required: —
- Read-only: no

### `capture_context`

Persistent per-capture aliases and notes (sidecar JSON): action=get|set_alias|note|clear. Aliases give resources/parameters readable names across sessions.

- Arguments: `capture_id`, `path`, `action`, `alias`, `target`, `note`, `event_id`
- Required: —
- Read-only: no

### `trace_bad_pixel`

One call from a bad pixel to its last writer, that event's dossier, and a NaN/outlier probe of the neighbourhood, with derived next steps.

- Arguments: `capture_id`, `event_id`, `x`, `y`, `resource_id`, `radius`, `max_chars`
- Required: `x`, `y`
- Read-only: yes

### `shader_debug_session`

Stepwise cursor over a debug_shader trace: action=start|step|back|goto|vars|close. States are fetched once and stepped server-side.

- Arguments: `capture_id`, `event_id`, `action`, `session_id`, `kind`, `x`, `y`, `count`, `index`, `max_steps`
- Required: —
- Read-only: no

### `profile_report`

RGP-style per-pass GPU timing table: pass, draws, duration_ms, share of frame; optional CSV output. Missing timings are reported, never invented.

- Arguments: `capture_id`, `output`
- Required: —
- Read-only: no

### `get_event`

One event in detail, including the structured API call chunk.

- Arguments: `capture_id`, `event_id`
- Required: `event_id`
- Read-only: yes

### `get_pass`

One pass with output targets at its first/last event.

- Arguments: `capture_id`, `name`
- Required: —
- Read-only: yes

### `descriptors`

Descriptor stores/access/contents/samplers/locations (D3D12 heaps, Vulkan descriptor sets, bindless).

- Arguments: `capture_id`, `event_id`, `resource_id`, `resource_name`, `mode`, `ranges`
- Required: —
- Read-only: yes

### `vertex_inputs`

Vertex buffers, index buffer, vertex input layout and topology at an event.

- Arguments: `capture_id`, `event_id`
- Required: —
- Read-only: yes

### `disassemble_shader`

Disassembly for a bound shader; list available targets (native, SPIR-V, DXIL, ISA where supported).

- Arguments: `capture_id`, `event_id`, `resource_id`, `resource_name`, `stage`, `target`, `max_chars`
- Required: —
- Read-only: yes

### `search_shaders`

Search shader source across the capture for a substring; returns file/line hits.

- Arguments: `capture_id`, `query`, `limit`, `offset`, `max_shaders`
- Required: `query`
- Read-only: yes

### `cbuffer_edit`

Live-edit constant buffer parameters: mode=preview computes patched bytes + diff; mode=apply patches replay where the RenderDoc build exposes a buffer-override API (upstream Python has none - preview then bake via shader_edit); mode=restore undoes an apply.

- Arguments: `capture_id`, `event_id`, `resource_id`, `resource_name`, `mode`, `stage`, `slot`, `edits`
- Required: —
- Read-only: no

### `texture_stats`

Texture min/max values and optional histogram at an event.

- Arguments: `capture_id`, `event_id`, `resource_id`, `resource_name`, `mip`, `slice`, `sample`, `type_cast`, `histogram`
- Required: —
- Read-only: yes

### `sample_texture_region`

Read a small pixel region (max 64x64) from a texture.

- Arguments: `capture_id`, `event_id`, `resource_id`, `resource_name`, `x`, `y`, `width`, `height`, `mip`, `slice`
- Required: —
- Read-only: yes

### `read_buffer`

Read buffer bytes (base64, capped) at an event.

- Arguments: `capture_id`, `event_id`, `resource_id`, `resource_name`, `offset`, `length`, `max_bytes`
- Required: —
- Read-only: yes

### `read_texture`

Read raw texture subresource bytes (capped), or save_path to write PNG/DDS/EXR/JPG via SaveTexture.

- Arguments: `capture_id`, `event_id`, `resource_id`, `resource_name`, `mip`, `slice`, `sample`, `max_bytes`, `save_path`, `format`
- Required: —
- Read-only: no

### `post_vs_data`

Post-transform mesh data (VSOut/GSOut/MeshOut...): format, optionally raw vertex/index bytes.

- Arguments: `capture_id`, `event_id`, `stage`, `instance`, `view`, `include_data`
- Required: —
- Read-only: yes

### `mesh_info`

Mesh summary at an event: post-VS format + vertex inputs.

- Arguments: `capture_id`, `event_id`, `stage`
- Required: —
- Read-only: yes

### `region_query`

Which draws wrote this screen region? Grid-samples pixel_history over the region and ranks writing events (agent form of circling a spot on the render target).

- Arguments: `capture_id`, `event_id`, `resource_id`, `resource_name`, `x`, `y`, `width`, `height`, `grid`
- Required: —
- Read-only: yes

### `debug_messages`

Drain replay/API-validation debug messages at an event.

- Arguments: `capture_id`, `event_id`
- Required: —
- Read-only: yes

### `structured_query`

Structured data chunks: list/search by name (API calls, annotations), or fetch one chunk's parameters by index.

- Arguments: `capture_id`, `limit`, `offset`, `query`, `index`
- Required: —
- Read-only: yes

### `action_timings`

Per-event GPU duration (EventGPUDuration), slowest first.

- Arguments: `capture_id`, `limit`, `offset`, `by_pass`
- Required: —
- Read-only: yes

### `visualize_shader`

Visualize a shader intermediate value as colour: rewrites the bound (or supplied) shader's final output to vec4(vec3(expression),1); apply=true hot-replaces it via shader_edit. Restore with shader_edit mode=restore.

- Arguments: `capture_id`, `event_id`, `expression`, `stage`, `source`, `encoding`, `entry_point`, `apply`
- Required: —
- Read-only: no

### `shader_edit`

Hot shader editing: mode=encodings|build|replace|restore|restore_all. Replace swaps the bound shader for subsequent replay.

- Arguments: `capture_id`, `event_id`, `resource_id`, `resource_name`, `mode`, `stage`, `encoding`, `entry_point`, `source`, `source_base64`
- Required: —
- Read-only: no

### `capture_frame`

Launch an app hooked for capture, inject into a PID, or wait for a new .rdc to appear (renderdoccmd).

- Arguments: `mode`, `executable`, `args`, `working_dir`, `capture_file`, `pid`, `directory`, `timeout`
- Required: —
- Read-only: no

### `list_targets`

Remote device protocols and devices (Android etc.) for remote capture/replay.

- Arguments: —
- Required: —
- Read-only: yes

### `convert_capture`

Convert a capture between formats (rdc/zip/xml...) via CaptureFile.Convert or renderdoccmd.

- Arguments: `path`, `output_path`, `format`
- Required: `path`, `output_path`
- Read-only: no

### `capture_sections`

Capture file sections and shader-debug dependencies: mode=list|extract|dependencies|embed_dependencies|remove_dependencies.

- Arguments: `capture_id`, `path`, `mode`, `name`, `index`, `output_path`, `max_bytes`
- Required: —
- Read-only: no

### `thumbnail`

Extract the embedded capture thumbnail to an image file.

- Arguments: `path`, `output_path`, `format`
- Required: `path`, `output_path`
- Read-only: no

### `generate_report`

Markdown/HTML frame report (overview + findings); optionally written to output_path.

- Arguments: `capture_id`, `format`, `output_path`, `checks`
- Required: —
- Read-only: no

### `batch_analyze`

Open and analyze every .rdc in a directory; per-capture counts and findings. Failures are reported, not hidden.

- Arguments: `directory`, `limit`
- Required: —
- Read-only: no

### `live_ui`

Live qrenderdoc UI control: status, goto_event, view_texture. Requires the bridge extension.

- Arguments: `action`, `event_id`, `resource_id`, `resource_name`, `remote_url`, `window_id`
- Required: —
- Read-only: no

### `replay_control`

Replay housekeeping: status (fatal error), clear_cache, reload_debug_info, file_changed.

- Arguments: `capture_id`, `action`
- Required: —
- Read-only: no

## expert

### `search_api`

Search the running renderdoc module + ReplayController methods by name; always matches the installed RenderDoc version.

- Arguments: `query`, `limit`
- Required: —
- Read-only: yes

### `eval_python`

EXPERT, gated: execute Python in the replay process with rd/controller/session in scope. Disabled unless server started with --enable-eval. Prefer structured tools.

- Arguments: `capture_id`, `code`
- Required: `code`
- Read-only: no
