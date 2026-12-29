"""Synthetic backend for tests and demos without RenderDoc/GPU.

Every result is labelled evidence="synthetic". It exists so the protocol,
tool registry, analysis, diff and assertion layers can be verified anywhere;
it never pretends to be a real capture.
"""
import base64

from ..renderdoc_ops import OpError, _patch_bytes, _resolve_named_edits

ACTIONS = [
    {"event_id": 1, "action_id": 1, "name": "ShadowPass", "flags": ["PushMarker"],
     "depth": 0, "marker_path": [], "num_indices": 0, "num_instances": 0, "children": 2},
    {"event_id": 10, "action_id": 2, "name": "Draw Mesh Hero", "flags": ["Drawcall"],
     "depth": 1, "marker_path": ["ShadowPass"], "num_indices": 36000,
     "num_instances": 1, "children": 0},
    {"event_id": 11, "action_id": 3, "name": "Draw Mesh Terrain", "flags": ["Drawcall"],
     "depth": 1, "marker_path": ["ShadowPass"], "num_indices": 120000,
     "num_instances": 1, "children": 0},
    {"event_id": 20, "action_id": 4, "name": "GBufferPass", "flags": ["PushMarker"],
     "depth": 0, "marker_path": [], "num_indices": 0, "num_instances": 0, "children": 2},
    {"event_id": 30, "action_id": 5, "name": "Draw Mesh Hero", "flags": ["Drawcall"],
     "depth": 1, "marker_path": ["GBufferPass"], "num_indices": 36000,
     "num_instances": 1, "children": 0},
    {"event_id": 31, "action_id": 6, "name": "Draw Particles", "flags": ["Drawcall"],
     "depth": 1, "marker_path": ["GBufferPass"], "num_indices": 6000,
     "num_instances": 400, "children": 0},
    {"event_id": 40, "action_id": 7, "name": "LightingPass", "flags": ["PushMarker"],
     "depth": 0, "marker_path": [], "num_indices": 0, "num_instances": 0, "children": 1},
    {"event_id": 50, "action_id": 8, "name": "Dispatch LightCull", "flags": ["Dispatch"],
     "depth": 1, "marker_path": ["LightingPass"], "num_indices": 0,
     "num_instances": 0, "children": 0, "dispatchDimension": [120, 68, 1]},
    {"event_id": 60, "action_id": 9, "name": "Present", "flags": ["Present"],
     "depth": 0, "marker_path": [], "num_indices": 0, "num_instances": 0, "children": 0},
]

TEXTURES = [
    {"resourceId": "ResourceId::101", "name": "ShadowMap", "width": 2048, "height": 2048,
     "format": {"name": "D32S8"}, "byteSize": 2048 * 2048 * 8, "mips": 1},
    {"resourceId": "ResourceId::102", "name": "GBufferA", "width": 1920, "height": 1080,
     "format": {"name": "R8G8B8A8_UNORM"}, "byteSize": 1920 * 1080 * 4, "mips": 1},
    {"resourceId": "ResourceId::103", "name": "HeroAlbedo", "width": 4096, "height": 4096,
     "format": {"name": "R8G8B8A8_UNORM"}, "byteSize": 4096 * 4096 * 4, "mips": 1},
    {"resourceId": "ResourceId::104", "name": "BackBuffer", "width": 1920, "height": 1080,
     "format": {"name": "R8G8B8A8_UNORM_SRGB"}, "byteSize": 1920 * 1080 * 4, "mips": 1},
]
BUFFERS = [
    {"resourceId": "ResourceId::201", "name": "HeroVB", "length": 864000},
    {"resourceId": "ResourceId::202", "name": "CameraCB", "length": 256},
]
SHADERS = [
    {"resource_id": "ResourceId::301", "name": "HeroVS", "type": "Shader"},
    {"resource_id": "ResourceId::302", "name": "HeroPS", "type": "Shader"},
    {"resource_id": "ResourceId::303", "name": "LightCullCS", "type": "Shader"},
]


def _summary(capture_id, path):
    return {"capture_id": capture_id, "path": path, "current_event": None,
            "api": {"pipelineType": "Vulkan", "vendor": "Synthetic", "degraded": False,
                    "shaderDebugging": True, "pixelHistory": True},
            "frame": {"frameNumber": 42, "captureTime": 0},
            "counts": {"actions": len(ACTIONS), "draws": 5, "resources": 9,
                       "textures": len(TEXTURES), "buffers": len(BUFFERS)},
            "max_event_id": 60, "fatal_error": "Succeeded", "evidence": "synthetic"}


class SyntheticBackend:
    name = "synthetic"

    def __init__(self):
        self.sessions = {}
        self.counter = 0

    def call(self, op, params):
        params = params or {}
        handler = getattr(self, "op_" + op, None)
        if handler is None:
            raise OpError("unsupported_synthetic",
                          "Mock backend does not implement op %r" % op,
                          "Use a real RenderDoc backend for this operation.")
        return handler(params)

    def _session(self, params):
        cid = params.get("capture_id")
        if cid and cid in self.sessions:
            return cid, self.sessions[cid]
        if not cid and len(self.sessions) == 1:
            cid = next(iter(self.sessions))
            return cid, self.sessions[cid]
        if not self.sessions:
            raise OpError("no_capture", "No capture is open.", "Call open_capture first.")
        raise OpError("unknown_capture", "capture_id %r is not open" % cid)

    def op_info(self, params):
        return {"renderdoc_version": "synthetic", "python": "synthetic", "live": False,
                "open_captures": sorted(self.sessions), "evidence": "synthetic"}

    def op_open_capture(self, params):
        self.counter += 1
        cid = params.get("capture_id") or "mock-%d" % self.counter
        path = params.get("path") or "synthetic.rdc"
        self.sessions[cid] = {"path": path, "current_event": None}
        return _summary(cid, path)

    def op_close_capture(self, params):
        cid, _ = self._session(params)
        del self.sessions[cid]
        return {"closed": cid}

    def op_capture_status(self, params):
        if not self.sessions:
            return {"open_captures": [], "live": False, "evidence": "synthetic"}
        cid, s = self._session(params)
        return _summary(cid, s["path"])

    def op_capture_info(self, params):
        path = params.get("path") or "synthetic.rdc"
        return {"path": path, "size_bytes": 12345678, "DriverName": "Vulkan",
                "sections": [{"name": "renderdoc/internal/framecapture", "type": "FrameCapture"}],
                "evidence": "synthetic"}

    def op_list_events(self, params):
        self._session(params)
        actions = ACTIONS
        if params.get("kind") == "draws":
            actions = [a for a in actions if "Drawcall" in a["flags"] or "Dispatch" in a["flags"]]
        if params.get("marker"):
            needle = params["marker"].lower()
            actions = [a for a in actions if any(needle in m.lower() for m in a["marker_path"])]
        limit = int(params.get("limit") or 100)
        offset = int(params.get("offset") or 0)
        page = actions[offset:offset + limit]
        return {"events": page, "page": {"total": len(actions), "offset": offset,
                "limit": limit, "returned": len(page),
                "has_more": offset + len(page) < len(actions)}, "evidence": "synthetic"}

    def op_get_event(self, params):
        self._session(params)
        for a in ACTIONS:
            if a["event_id"] == int(params["event_id"]):
                return dict(a, api_events=[{"chunk": "vkCmdDrawIndexed", "data": {}}],
                            evidence="synthetic")
        raise OpError("not_found", "event not in synthetic capture")

    def op_find_events(self, params):
        self._session(params)
        query = str(params.get("query") or "").lower()
        matches = [a for a in ACTIONS if query in a["name"].lower()] if query else []
        if params.get("resource_id") or params.get("resource_name"):
            matches = [a for a in ACTIONS if a["event_id"] in (30, 50)]
            return {"events": matches, "page": {"total": len(matches), "offset": 0,
                    "limit": 100, "returned": len(matches), "has_more": False},
                    "usage": [{"event_id": 30, "usage": "ColorTarget"},
                              {"event_id": 50, "usage": "Resource"}],
                    "resource_id": params.get("resource_id") or "ResourceId::102",
                    "evidence": "synthetic"}
        return {"events": matches, "page": {"total": len(matches), "offset": 0,
                "limit": 100, "returned": len(matches), "has_more": False},
                "evidence": "synthetic"}

    def op_set_event(self, params):
        cid, s = self._session(params)
        s["current_event"] = int(params["event_id"])
        entry = [a for a in ACTIONS if a["event_id"] == s["current_event"]]
        return {"current_event": s["current_event"],
                "action": entry[0] if entry else None, "evidence": "synthetic"}

    def op_frame_overview(self, params):
        cid, s = self._session(params)
        out = _summary(cid, s["path"])
        out["passes"] = self.op_list_passes(params)["passes"]
        out["top_draws_by_indices"] = sorted(
            [a for a in ACTIONS if a["num_indices"]], key=lambda a: -a["num_indices"])[:3]
        out["memory"] = {
            "texture_bytes": sum(t["byteSize"] for t in TEXTURES),
            "buffer_bytes": sum(b["length"] for b in BUFFERS),
            "largest_textures": sorted(
                [{"resource_id": t["resourceId"], "name": t["name"], "width": t["width"],
                  "height": t["height"], "format": t["format"], "bytes": t["byteSize"]}
                 for t in TEXTURES], key=lambda t: -t["bytes"]),
        }
        return out

    def op_list_passes(self, params):
        self._session(params)
        return {"passes": [
            {"name": "ShadowPass", "first_event": 1, "last_event": 11, "draws": 2,
             "triangles_estimate": 52000, "markers": ["ShadowPass"]},
            {"name": "GBufferPass", "first_event": 20, "last_event": 31, "draws": 2,
             "triangles_estimate": 812000, "markers": ["GBufferPass"]},
            {"name": "LightingPass", "first_event": 40, "last_event": 50, "draws": 1,
             "triangles_estimate": 0, "markers": ["LightingPass"]},
        ], "evidence": "synthetic"}

    def op_get_pass(self, params):
        passes = self.op_list_passes(params)["passes"]
        name = params.get("name")
        for p in passes:
            if name is None or name.lower() in p["name"].lower():
                return dict(p, outputs_at_last_event={"GetOutputTargets": []},
                            outputs_at_first_event={"GetOutputTargets": []},
                            evidence="synthetic")
        raise OpError("not_found", "pass not found")

    def op_pipeline_state(self, params):
        cid, s = self._session(params)
        event = params.get("event_id") or s["current_event"] or 30
        return {"event_id": event, "evidence": "synthetic",
                "common": {"GetIAPrimitiveTopology": "TriangleList",
                           "GetViewport": [{"x": 0, "y": 0, "width": 1920, "height": 1080}]},
                "shaders": {"Vertex": {"shader_id": "ResourceId::301", "entry_point": "main",
                                       "name": "HeroVS"},
                            "Pixel": {"shader_id": "ResourceId::302", "entry_point": "main",
                                      "name": "HeroPS"}}}

    def op_bindings(self, params):
        self._session(params)
        return {"event_id": params.get("event_id") or 30, "evidence": "synthetic",
                "stages": {"Pixel": {"GetReadOnlyResources": [
                    {"descriptor": {"resource": "ResourceId::103"}}]}},
                "descriptor_access": []}

    def op_descriptors(self, params):
        self._session(params)
        return {"stores": [], "evidence": "synthetic"}

    def op_vertex_inputs(self, params):
        self._session(params)
        return {"event_id": params.get("event_id") or 30, "evidence": "synthetic",
                "GetVertexBuffers": [{"resourceId": "ResourceId::201", "byteOffset": 0,
                                      "byteStride": 32}],
                "GetVertexInputs": [{"name": "POSITION", "format": "R32G32B32_FLOAT"}]}

    def op_list_shaders(self, params):
        self._session(params)
        return {"shaders": SHADERS, "page": {"total": len(SHADERS), "offset": 0,
                "limit": 100, "returned": len(SHADERS), "has_more": False},
                "evidence": "synthetic"}

    def op_get_shader(self, params):
        self._session(params)
        stage = params.get("stage") or "Pixel"
        return {"stage": stage, "shader_id": "ResourceId::302", "name": "HeroPS",
                "entry_point": "main", "evidence": "synthetic",
                "reflection": {"entryPoint": "main", "stage": stage,
                               "constantBlocks": [{"name": "Camera", "byteSize": 256,
                                                   "bufferBacked": True}]},
                "sources": [{"filename": "hero.frag",
                             "contents": ("#version 450\nlayout(location=0) out vec4 outColor;\n"
                             "void main() { vec3 albedo = vec3(0.5); "
                             "outColor = vec4(albedo, 1.0); }"),
                             "truncated": False, "total_chars": 118}]}

    def op_disassemble(self, params):
        self._session(params)
        return {"stage": params.get("stage") or "Pixel", "shader_id": "ResourceId::302",
                "target": "", "available_targets": ["SPIR-V"],
                "disassembly": "; synthetic disassembly\nOpReturn",
                "truncated": False, "total_chars": 38, "evidence": "synthetic"}

    def op_search_shaders(self, params):
        self._session(params)
        return {"hits": [], "checked_shaders": len(SHADERS), "evidence": "synthetic"}

    def op_cbuffer(self, params):
        self._session(params)
        if params.get("slot") is None:
            return {"stage": "Pixel", "shader_id": "ResourceId::302",
                    "constant_blocks": [{"name": "Camera", "byteSize": 256}],
                    "evidence": "synthetic"}
        return {"stage": "Pixel", "shader_id": "ResourceId::302", "slot": params["slot"],
                "block": {"name": "Camera", "variables": [
                    {"name": "viewProj", "type": "Float", "byteOffset": 0,
                     "rows": 4, "columns": 4},
                    {"name": "exposure", "type": "Float", "byteOffset": 64},
                    {"name": "sunDir", "type": "Float", "byteOffset": 80,
                     "rows": 1, "columns": 3}]},
                "buffer_id": "ResourceId::202",
                "offset": 0, "length": 256,
                "variables": [{"name": "viewProj", "value": {"floatValue": [1, 0, 0, 0]}}],
                "evidence": "synthetic"}


    def op_cbuffer_edit(self, params):
        self._session(params)
        mode = params.get("mode") or "preview"
        if mode == "restore":
            return {"restored": params.get("resource_id") or "ResourceId::202",
                    "via": "synthetic", "evidence": "synthetic"}
        if mode not in ("preview", "apply"):
            raise OpError("bad_params", "mode must be preview|apply|restore")
        data = bytes(256)
        info = self.op_cbuffer(dict(params, slot=params.get("slot") or 0))
        edits = _resolve_named_edits(params.get("edits") or [],
                                     info.get("block"), info.get("variables"))
        patched, diff = _patch_bytes(data, edits)
        out = {"mode": mode, "buffer_id": "ResourceId::202",
               "slot": int(params.get("slot") or 0), "base_offset": 0,
               "size_bytes": 256, "diff": diff, "evidence": "synthetic"}
        if mode == "preview":
            out["patched_base64"] = base64.b64encode(patched).decode("ascii")
        else:
            out.update({"applied": True, "via": "synthetic"})
        return out

    def op_list_resources(self, params):
        self._session(params)
        kind = (params.get("kind") or "all").lower()
        if kind == "textures":
            items = [dict(t, resource_id=t["resourceId"]) for t in TEXTURES]
        elif kind == "buffers":
            items = [dict(b, resource_id=b["resourceId"]) for b in BUFFERS]
        else:
            items = ([{"resourceId": t["resourceId"], "name": t["name"], "type": "Texture"}
                      for t in TEXTURES] +
                     [{"resourceId": b["resourceId"], "name": b["name"], "type": "Buffer"}
                      for b in BUFFERS] +
                     [{"resourceId": s["resource_id"], "name": s["name"], "type": "Shader"}
                      for s in SHADERS])
        return {"resources": items, "page": {"total": len(items), "offset": 0,
                "limit": 100, "returned": len(items), "has_more": False},
                "kind": kind, "evidence": "synthetic"}

    def op_resource_info(self, params):
        self._session(params)
        rid = params.get("resource_id") or "ResourceId::102"
        tex = [t for t in TEXTURES if t["resourceId"] == rid]
        return {"resource_id": rid, "evidence": "synthetic",
                "description": {"resourceId": rid, "name": tex[0]["name"] if tex else "?",
                                "type": "Texture"},
                "texture": tex[0] if tex else None}

    def op_resource_usage(self, params):
        self._session(params)
        return {"resource_id": params.get("resource_id") or "ResourceId::102",
                "usage": [{"event_id": 30, "usage": "ColorTarget"},
                          {"event_id": 50, "usage": "Resource"}],
                "page": {"total": 2, "offset": 0, "limit": 200, "returned": 2,
                         "has_more": False}, "evidence": "synthetic"}

    def op_texture_stats(self, params):
        self._session(params)
        return {"resource_id": params.get("resource_id") or "ResourceId::104",
                "min": {"floatValue": [0.0, 0.0, 0.0, 1.0]},
                "max": {"floatValue": [0.92, 0.88, 0.85, 1.0]},
                "evidence": "synthetic"}

    def op_pick_pixel(self, params):
        self._session(params)
        return {"resource_id": params.get("resource_id") or "ResourceId::104",
                "x": int(params["x"]), "y": int(params["y"]),
                "value": {"floatValue": [0.5, 0.25, 0.125, 1.0]},
                "evidence": "synthetic"}

    def op_sample_region(self, params):
        self._session(params)
        w = min(int(params.get("width") or 2), 64)
        h = min(int(params.get("height") or 2), 64)
        pixel = {"floatValue": [0.5, 0.25, 0.125, 1.0]}
        return {"resource_id": params.get("resource_id") or "ResourceId::104",
                "x": int(params.get("x") or 0), "y": int(params.get("y") or 0),
                "width": w, "height": h,
                "pixels": [[pixel] * w for _ in range(h)], "evidence": "synthetic"}

    def op_read_buffer(self, params):
        self._session(params)
        return {"resource_id": params.get("resource_id") or "ResourceId::202",
                "offset": int(params.get("offset") or 0),
                "data": {"base64": "AAAAAA==", "total_bytes": 4},
                "evidence": "synthetic"}

    def op_read_texture(self, params):
        self._session(params)
        if params.get("save_path"):
            raise OpError("unsupported_synthetic", "Mock cannot save textures")
        return {"resource_id": params.get("resource_id") or "ResourceId::102",
                "data": {"base64": "AAAAAA==", "total_bytes": 4},
                "evidence": "synthetic"}

    def op_post_vs(self, params):
        self._session(params)
        return {"stage": params.get("stage") or "VSOut",
                "format": {"numIndices": 36000, "topology": "TriangleList",
                           "vertexStride": 32}, "evidence": "synthetic"}

    def op_pixel_history(self, params):
        self._session(params)
        mods = [{"eventId": 30, "passed": True, "preMod": {"floatValue": [0, 0, 0, 1]},
                 "postMod": {"floatValue": [0.5, 0.25, 0.125, 1]}}]
        return {"resource_id": params.get("resource_id") or "ResourceId::104",
                "x": int(params["x"]), "y": int(params["y"]), "modifications": mods,
                "page": {"total": 1, "offset": 0, "limit": 100, "returned": 1,
                         "has_more": False}, "evidence": "synthetic"}

    def op_debug_shader(self, params):
        self._session(params)
        return {"kind": params.get("kind") or "pixel",
                "event_id": params.get("event_id") or 30,
                "trace": {}, "states": [{"instruction": 0}, {"instruction": 1}],
                "states_returned": 2, "truncated": False, "evidence": "synthetic"}

    def op_debug_messages(self, params):
        self._session(params)
        return {"messages": [], "evidence": "synthetic"}

    def op_structured_query(self, params):
        self._session(params)
        return {"total_chunks": 3, "chunks": [
            {"index": 0, "name": "vkCmdDrawIndexed"},
            {"index": 1, "name": "vkCmdDispatch"}], "evidence": "synthetic"}

    def op_counters(self, params):
        self._session(params)
        if (params.get("mode") or "list") == "list":
            return {"counters": [{"counter": "EventGPUDuration",
                                  "description": {"name": "Event GPU Duration",
                                                  "unit": "Seconds"}}],
                    "page": {"total": 1, "offset": 0, "limit": 200, "returned": 1,
                             "has_more": False}, "evidence": "synthetic"}
        return {"results": [{"eventId": 30, "value": {"d": 0.0012}}],
                "page": {"total": 1, "offset": 0, "limit": 500, "returned": 1,
                         "has_more": False}, "evidence": "synthetic"}

    def op_action_timings(self, params):
        self._session(params)
        timings = [{"event_id": 11, "duration": 0.0021, "name": "Draw Mesh Terrain",
                    "marker_path": ["ShadowPass"]},
                   {"event_id": 30, "duration": 0.0012, "name": "Draw Mesh Hero",
                    "marker_path": ["GBufferPass"]}]
        if params.get("by_pass"):
            return {"pass_ms": {t["marker_path"][0]: t["duration"] * 1000
                                for t in timings}, "evidence": "synthetic"}
        return {"timings": timings, "page": {"total": 2, "offset": 0, "limit": 50,
                "returned": 2, "has_more": False},
                "unit": "seconds", "evidence": "synthetic"}

    def op_shader_edit(self, params):
        self._session(params)
        return {"target_encodings": ["SPIRV", "GLSL"], "custom_encodings": ["GLSL"],
                "disassembly_targets": ["SPIR-V"], "evidence": "synthetic"}

    def op_replay_control(self, params):
        self._session(params)
        return {"fatal_error": "Succeeded", "evidence": "synthetic"}

    def op_targets(self, params):
        return {"protocols": [], "devices": [], "evidence": "synthetic"}

    def op_search_api(self, params):
        return {"module": [{"name": "ReplayController", "kind": "type", "doc": "synthetic"}],
                "controller_methods": [], "evidence": "synthetic"}

    def op_eval(self, params):
        raise OpError("unsupported_synthetic", "Mock backend never evaluates code")
