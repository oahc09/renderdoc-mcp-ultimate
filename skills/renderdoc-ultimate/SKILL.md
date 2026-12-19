---
name: renderdoc-ultimate
description: Debug GPU frames with the renderdoc-mcp-ultimate MCP server — open .rdc captures headless or attach to qrenderdoc, inspect passes/draws/pipeline/shaders, trace wrong pixels, compare captures, and assert regressions in CI.
---

# RenderDoc Ultimate workflow

## Setup check
1. Call `doctor` first when anything is uncertain. It reports RenderDoc
   install/module/renderdoccmd discovery and live bridge windows.
2. No RenderDoc found → tell the user to install RenderDoc (v1.47 target)
   or set `RENDERDOC_PATH` / `RENDERDOC_MODULE_PATH` / `RENDERDOC_PYTHON`.
   Do not fabricate frame data.

## Opening a capture
- File: `open_capture {path}` → keep the returned `capture_id`, pass it to
  every later call (required for stateless MCP 2.0, harmless on 1.0).
- Already open in qrenderdoc: `open_capture {}` attaches live;
  `list_instances` shows windows, pass `window_id` if ambiguous.
- Cheap metadata without replay: `capture_info {path}`.

## Standard investigation order
1. `frame_overview` — API, counts, passes, largest textures, memory.
2. `list_passes` / `list_events {kind:"draws", marker:"..."}` — narrow down.
3. `pipeline_state {event_id}` + `get_bindings` + `get_shader` +
   `cbuffer_contents` at the suspect draw.
4. Pixel wrong? `pick_pixel` → `pixel_history` → `debug_shader {kind:"pixel"}`.
5. Slow? `analyze {checks:["performance","vram","draws"]}` then
   `action_timings` / `counters` for measured numbers.
6. Reverse lookup: `find_events {resource_name:"..."}` — who uses this texture/shader.

## Evidence discipline
Results carry `evidence`: measured / derived / estimated / heuristic /
synthetic. Never present heuristic or synthetic findings as measured facts.
Quote event ids, pass names and numbers from tool output, not from memory.

## Diff and CI
Open both captures, `diff_captures` summary → draws → pipeline/framebuffer at
the first divergence. For CI use `assert_check` (count/pixel/state/clean) or
the CLI `call assert_check` which exits non-zero on failure.

## Safety
`eval_python` is expert-only and gated; prefer structured tools.
`shader_edit` replace/restore and `capture_sections` dependency edits are
destructive — confirm intent, restore after experiments.
