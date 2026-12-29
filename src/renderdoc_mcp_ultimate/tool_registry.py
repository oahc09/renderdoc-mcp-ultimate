"""Tool registry: profiles core/full/expert, schemas, annotations, handlers."""
import base64
import glob
import json
import os
import time
import uuid

from . import diagnostics
from .backends.live_bridge import public_instances
from .renderdoc_ops import OpError, _paginate


def _obj(properties, required=None):
    schema = {"type": "object", "properties": properties,
              "additionalProperties": False}
    if required:
        schema["required"] = required
    return schema


def _s(desc):
    return {"type": "string", "description": desc}


def _i(desc):
    return {"type": "integer", "description": desc}


def _b(desc):
    return {"type": "boolean", "description": desc}


CAP = {"capture_id": _s("Capture handle from open_capture. Optional if only one is open.")}
EVENT = {"event_id": _i("Event id to move replay cursor to before querying.")}
PAGE = {"limit": _i("Max items to return (default 100)."),
        "offset": _i("Items to skip for pagination.")}
RES = {"resource_id": _s("ResourceId string, e.g. ResourceId::123."),
       "resource_name": _s("Resource name substring (alternative to resource_id).")}


class Tool:
    def __init__(self, name, description, schema, handler, profile="full",
                 read_only=True, destructive=False):
        self.name = name
        self.description = description
        self.schema = schema
        self._handler = handler
        self.profile = profile
        self.read_only = read_only
        self.destructive = destructive

    def handler(self, router, args):
        # Keep MCP annotations conservative but allow in-memory reports/reads.
        output_arg = {"generate_report": "output_path", "profile_report": "output",
                      "read_texture": "save_path"}.get(self.name)
        writes = bool(args.get(output_arg)) if output_arg else not self.read_only
        if self.name == "replay_control":
            writes = (args.get("action") or "status") != "status"
        if os.environ.get("RENDERDOC_MCP_READONLY") and writes:
            raise OpError("read_only_mode", "RENDERDOC_MCP_READONLY blocks writes by %s"
                          % self.name)
        if self.name == "read_texture" and writes:
            args = dict(args, save_path=router.check_path(args["save_path"], write=True))
        return self._handler(router, args)

    def to_mcp(self):
        return {"name": self.name, "description": self.description,
                "inputSchema": self.schema,
                "annotations": {"readOnlyHint": self.read_only,
                                "destructiveHint": self.destructive,
                                "openWorldHint": False}}


def _op(op):
    def handler(router, args):
        return router.call(op, args)
    return handler


# -- composite handlers ----------------------------------------------------

def _doctor(router, args):
    return router.doctor()


def _list_instances(router, args):
    instances = public_instances()
    return {"live_windows": instances,
            "open_captures": sorted(router.backends),
            "backends": ["headless", "live", "renderdoccmd"] + (["synthetic"] if router.mock else []),
            "evidence": "measured"}


def _list_captures(router, args):
    directory = router.check_path(args.get("directory") or ".")
    pattern = args.get("pattern") or "*.rdc"
    files = []
    for path in sorted(glob.glob(os.path.join(directory, pattern))):
        if os.path.isfile(path):
            files.append({"path": os.path.abspath(path),
                          "size_bytes": os.path.getsize(path),
                          "modified": os.path.getmtime(path)})
    files.sort(key=lambda f: -f["modified"])
    limit = int(args.get("limit") or 50)
    return {"captures": files[:limit], "total": len(files), "evidence": "measured"}


def _overview_and_draws(router, capture_id):
    """Frame overview + draw events: the input pair diagnostics consume."""
    overview = router.call("frame_overview", {"capture_id": capture_id})
    events = router.call("list_events", {"capture_id": capture_id,
                                         "kind": "draws", "limit": 1000})["events"]
    return overview, events


def _analyze(router, args):
    overview, events = _overview_and_draws(router, args.get("capture_id"))
    result = diagnostics.analyze(overview, events, args.get("checks"))
    result["capture_id"] = overview.get("capture_id")
    if "timings" in (args.get("checks") or []):
        try:
            result["top_timings"] = router.call(
                "action_timings", {"capture_id": args.get("capture_id"),
                                   "limit": 10})["timings"]
        except OpError as exc:
            result["timings_error"] = exc.to_dict()
    return result


def _diff(router, args):
    mode = args.get("mode") or "summary"
    a_id, b_id = args.get("capture_id_a"), args.get("capture_id_b")
    if not a_id or not b_id:
        raise OpError("bad_params", "capture_id_a and capture_id_b are required "
                      "(open both captures first)")
    if mode == "summary":
        return diagnostics.diff_overviews(
            router.call("frame_overview", {"capture_id": a_id}),
            router.call("frame_overview", {"capture_id": b_id}))
    if mode == "draws":
        ea = router.call("list_events", {"capture_id": a_id, "kind": "draws",
                                         "limit": 1000})["events"]
        eb = router.call("list_events", {"capture_id": b_id, "kind": "draws",
                                         "limit": 1000})["events"]
        return diagnostics.diff_events(ea, eb)
    if mode == "pipeline":
        event_a = args.get("event_id_a")
        event_b = args.get("event_id_b") or event_a
        pa = router.call("pipeline_state", {"capture_id": a_id, "event_id": event_a})
        pb = router.call("pipeline_state", {"capture_id": b_id, "event_id": event_b})
        return {"a": pa, "b": pb,
                "shaders_equal": pa.get("shaders") == pb.get("shaders"),
                "evidence": "synthetic" if "synthetic" in (pa.get("evidence"), pb.get("evidence"))
                else "derived"}
    if mode == "resources":
        ra = router.call("list_resources", {"capture_id": a_id, "limit": 1000})["resources"]
        rb = router.call("list_resources", {"capture_id": b_id, "limit": 1000})["resources"]
        names_a = {r.get("name") for r in ra}
        names_b = {r.get("name") for r in rb}
        return {"added_names": sorted(n for n in names_b - names_a if n),
                "removed_names": sorted(n for n in names_a - names_b if n),
                "counts": {"a": len(ra), "b": len(rb)}, "evidence": "derived"}
    if mode == "framebuffer":
        stats = {}
        for label, cid in (("a", a_id), ("b", b_id)):
            stats[label] = router.call("texture_stats", {
                "capture_id": cid, "resource_id": args.get("resource_id"),
                "resource_name": args.get("resource_name"),
                "event_id": args.get("event_id_" + label)})
        return {"a": stats["a"], "b": stats["b"],
                "minmax_equal": stats["a"].get("min") == stats["b"].get("min")
                and stats["a"].get("max") == stats["b"].get("max"),
                "evidence": "synthetic" if any(s.get("evidence") == "synthetic"
                                                for s in stats.values()) else "derived"}
    raise OpError("bad_params", "mode must be summary|draws|pipeline|resources|framebuffer")


def _assert(router, args):
    cid = args.get("capture_id")
    spec = args.get("assertions") or []
    context = {"counts": {}, "pixels": {}, "debug_messages": [], "state": {}}
    kinds = {item.get("kind") for item in spec}

    sources = set()

    def query(op, params):
        result = router.call(op, params)
        sources.add(result.get("evidence"))
        return result

    if "count" in kinds:
        overview = query("frame_overview", {"capture_id": cid})
        context["counts"] = overview.get("counts") or {}
    if "pass" in kinds:
        context["passes"] = query(
            "list_passes", {"capture_id": cid}).get("passes") or []
    if "clean" in kinds:
        context["debug_messages"] = query(
            "debug_messages", {"capture_id": cid}).get("messages") or []
    for item in spec:
        if item.get("kind") == "pixel":
            picked = query("pick_pixel", {
                "capture_id": cid, "resource_id": item.get("resource_id"),
                "resource_name": item.get("resource_name"),
                "x": item["x"], "y": item["y"], "event_id": item.get("event_id")})
            value = picked.get("value") or {}
            for key in ("floatValue", "uintValue", "intValue"):
                if value.get(key):
                    context["pixels"][item.get("id")] = list(value[key])
                    break
        if item.get("kind") == "state":
            state = query("pipeline_state", {
                "capture_id": cid, "event_id": item.get("event_id")})
            node = state
            for part in str(item.get("path") or "").split("."):
                node = node.get(part) if isinstance(node, dict) else None
            context["state"][item.get("path")] = node
    verdict = diagnostics.run_assertions(spec, context)
    if "synthetic" in sources:
        verdict["evidence"] = "synthetic"
    elif sources != {"measured"}:
        verdict["evidence"] = "derived"
    return verdict


def _export(router, args):
    mode = args.get("mode") or "texture"
    cid = args.get("capture_id")
    output = router.check_path(args["output_path"], write=True)
    if mode in ("texture", "render_target"):
        params = {k: args.get(k) for k in
                  ("capture_id", "event_id", "resource_id", "resource_name",
                   "mip", "slice", "sample", "format") if args.get(k) is not None}
        params["save_path"] = output
        return router.call("read_texture", params)
    if mode == "buffer":
        result = router.call("read_buffer", {
            "capture_id": cid, "event_id": args.get("event_id"),
            "resource_id": args.get("resource_id"),
            "resource_name": args.get("resource_name"),
            "offset": args.get("offset") or 0, "length": args.get("length") or 0,
            "max_bytes": 64 * 1024 * 1024})
        data = base64.b64decode((result.get("data") or {}).get("base64") or "")
        _write_bytes(output, data)
        return {"saved": output, "size_bytes": len(data),
                "evidence": result.get("evidence", "derived")}
    if mode == "mesh":
        result = router.call("post_vs", {
            "capture_id": cid, "event_id": args.get("event_id"),
            "stage": args.get("stage") or "VSOut", "include_data": True,
            "instance": args.get("instance") or 0, "view": args.get("view") or 0})
        _write_text(output, json.dumps(result, indent=2))
        return {"saved": output, "format": result.get("format"),
                "note": "Post-VS mesh format + raw vertex/index data (base64) as JSON.",
                "evidence": result.get("evidence", "derived")}
    if mode in ("snapshot", "bundle", "unity"):
        overview = router.call("frame_overview", {"capture_id": cid})
        bundle = {"overview": overview,
                  "passes": router.call("list_passes", {"capture_id": cid}),
                  "exported_at": time.time(), "mode": mode}
        if mode in ("bundle", "unity"):
            bundle["resources"] = router.call(
                "list_resources", {"capture_id": cid, "limit": 1000})
            bundle["shaders"] = router.call("list_shaders", {"capture_id": cid})
            if args.get("event_id"):
                bundle["pipeline"] = router.call("pipeline_state", {
                    "capture_id": cid, "event_id": args["event_id"]})
                bundle["shader_pixel"] = router.call("get_shader", {
                    "capture_id": cid, "event_id": args["event_id"], "stage": "Pixel"})
        if mode == "unity":
            bundle["unity_import"] = {
                "note": "Import-ready manifest: export textures/meshes with "
                        "mode=texture/mesh, then map names to Unity assets. "
                        "No fake .unitypackage is produced.",
                "textures": [r for r in bundle["resources"]["resources"]
                             if "Texture" in str(r.get("type"))][:200],
                "shaders": bundle.get("shaders", {}).get("shaders", [])[:200],
                "passes": [p.get("name") for p in
                           bundle.get("passes", {}).get("passes", [])],
                "import_steps": [
                    "Export hero textures (mode=texture) and meshes "
                    "(mode=mesh) at the events that write them.",
                    "Recreate materials from shader names + cbuffer "
                    "contents (cbuffer_contents by slot).",
                    "Rebuild pass order from the passes list; verify "
                    "against frame_graph edges.",
                    "Compare with diff_captures after re-capturing the "
                    "Unity frame."]}
        _write_text(output, json.dumps(bundle, indent=2, default=str))
        return {"saved": output, "mode": mode, "evidence": overview.get("evidence", "derived")}
    raise OpError("bad_params", "mode must be texture|render_target|buffer|mesh|snapshot|bundle|unity")


def _write_bytes(path, data):
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


def _write_text(path, text):
    _write_bytes(path, text.encode("utf-8"))


def _report(router, args):
    overview, events = _overview_and_draws(router, args.get("capture_id"))
    result = diagnostics.analyze(overview, events, args.get("checks"))
    fmt = args.get("format") or "markdown"
    text = diagnostics.render_report(overview, result, fmt)
    if args.get("output_path"):
        output = router.check_path(args["output_path"], write=True)
        _write_text(output, text)
        return {"saved": output, "format": fmt, "evidence": "derived"}
    return {"report": text, "format": fmt, "evidence": "derived"}


def _batch(router, args):
    directory = router.check_path(args.get("directory") or ".")
    captures = _list_captures(router, {"directory": directory,
                                       "limit": int(args.get("limit") or 20)})["captures"]
    results = []
    for cap in captures:
        try:
            opened = router.call("open_capture", {"path": cap["path"]})
            cid = opened["capture_id"]
            try:
                overview, events = _overview_and_draws(router, cid)
                results.append({"path": cap["path"], "counts": overview.get("counts"),
                                "analysis": diagnostics.analyze(overview, events)})
            finally:
                router.call("close_capture", {"capture_id": cid})
        except OpError as exc:
            results.append({"path": cap["path"], "error": exc.to_dict()})
    return {"results": results, "total": len(results), "evidence": "derived"}


def _capture_frame(router, args):
    mode = args.get("mode") or "launch"
    if mode == "launch":
        return router.cli.capture(args)
    if mode == "inject":
        return router.cli.inject(args)
    if mode == "wait":
        directory = router.check_path(args.get("directory") or ".")
        deadline = time.time() + float(args.get("timeout") or 60)
        seen = {c["path"] for c in _list_captures(
            router, {"directory": directory, "limit": 1000})["captures"]}
        while time.time() < deadline:
            time.sleep(0.5)
            now = _list_captures(router, {"directory": directory,
                                          "limit": 1000})["captures"]
            fresh = [c for c in now if c["path"] not in seen]
            if fresh:
                return {"capture": fresh[0], "evidence": "measured"}
        raise OpError("timeout", "No new .rdc appeared in %s" % directory)
    raise OpError("bad_params", "mode must be launch|inject|wait")


def _thumbnail(router, args):
    output = router.check_path(args["output_path"], write=True)
    return router.cli.thumb({"path": router.check_path(args["path"]),
                             "output_path": output, "format": args.get("format")})


def _convert(router, args):
    params = dict(args)
    params["path"] = router.check_path(params["path"])
    params["output_path"] = router.check_path(params["output_path"], write=True)
    try:
        return router.call("convert", params)
    except OpError:
        return router.cli.convert(params)


def _sections(router, args):
    params = dict(args)
    if params.get("path"):
        params["path"] = router.check_path(params["path"])
    if params.get("output_path"):
        params["output_path"] = router.check_path(params["output_path"], write=True)
    return router.call("sections", params)


def _live_ui(router, args):
    backend = router.bridge(args.get("window_id"))
    return backend.call("live_ui", args)


# -- frame graph + shader visualization (mechanisms from renderdocBread) ---

_WRITE_USAGES = ("colortarget", "colourtarget", "depthstenciltarget", "uav",
                 "copydest", "resolvedest", "clear", "discard")
_READ_USAGES = ("resource", "vertexbuffer", "indexbuffer", "constantbuffer",
                "indirect", "copysource", "resolvesource", "streamout")


def _usage_kind(usage):
    text = str(usage).lower().replace("_", "").replace(" ", "")
    if any(w in text for w in _WRITE_USAGES):
        return "write"
    if any(r in text for r in _READ_USAGES):
        return "read"
    return "other"


def _frame_graph(router, args):
    """Pass nodes + resource producer/consumer edges (derived)."""
    cid = args.get("capture_id")
    passes = router.call("list_passes", {"capture_id": cid})["passes"]
    kind = (args.get("kind") or "textures").lower()
    limit = min(int(args.get("limit") or 64), 256)
    resources = router.call("list_resources", {
        "capture_id": cid, "kind": kind, "limit": limit})["resources"]

    def pass_of(event_id):
        for p in passes:
            if p["first_event"] <= event_id <= p["last_event"]:
                return p["name"]
        return None

    edges = {}
    unresolved = []
    intra = []
    for res in resources:
        rid = res.get("resource_id") or res.get("resourceId")
        if not rid:
            continue
        try:
            usage = router.call("resource_usage", {
                "capture_id": cid, "resource_id": rid, "limit": 1000})["usage"]
        except OpError as exc:
            unresolved.append({"resource_id": rid, "error": exc.code})
            continue
        writers = sorted({pass_of(u["event_id"]) for u in usage
                          if _usage_kind(u.get("usage")) == "write"} - {None})
        readers = sorted({pass_of(u["event_id"]) for u in usage
                          if _usage_kind(u.get("usage")) == "read"} - {None})
        for writer in writers:
            for reader in readers:
                if writer == reader:
                    intra.append({"pass": writer, "resource_id": rid,
                                  "resource_name": res.get("name")})
                    continue
                key = (writer, reader, rid)
                edges[key] = {"from_pass": writer, "to_pass": reader,
                              "resource_id": rid,
                              "resource_name": res.get("name")}
    edge_list = [edges[k] for k in sorted(edges)]
    lines = ["flowchart LR"]
    for p in passes:
        lines.append('    %s["%s<br/>%d draws"]'
                     % (_mermaid_id(p["name"]), p["name"], p.get("draws", 0)))
    for e in edge_list:
        label = e["resource_name"] or e["resource_id"]
        lines.append('    %s -->|"%s"| %s' % (
            _mermaid_id(e["from_pass"]), label, _mermaid_id(e["to_pass"])))
    if (args.get("detail") or "passes") == "resources":
        for e in edge_list:
            lines.append('    %s --> %s["%s"] --> %s' % (
                _mermaid_id(e["from_pass"]), _mermaid_id(e["resource_id"]),
                e["resource_name"] or e["resource_id"],
                _mermaid_id(e["to_pass"])))
    return {"passes": passes, "edges": edge_list, "intra_pass": intra,
            "mermaid": "\n".join(lines),
            "resources_checked": len(resources),
            "unresolved": unresolved,
            "evidence": "derived",
            "note": "Edges derived from resource usage events mapped to "
                    "marker-derived passes; resources written and read in "
                    "the same pass produce no edge."}


def _mermaid_id(name):
    cleaned = "".join(ch if ch.isalnum() else "_" for ch in str(name))
    return cleaned or "pass"


_INJECT_PATTERNS = (
    # HLSL struct field: output.color = ...; / o.target0 = ...;
    (r"(\b\w+\.(?:[Cc]olor|[Cc]olour|target\w*)\s*=\s*)([^;]+)(;)", "field"),
    # GLSL: outColor = ...;  /  gl_FragColor = ...;
    (r"(\b\w*(?:[Cc]olor|[Cc]olour)\w*\s*=\s*)([^;]+)(;)", "assign"),
    (r"(\bgl_FragColor\s*=\s*)([^;]+)(;)", "assign"),
    # HLSL/GLSL: return float4(...); / return vec4(...);
    (r"(\breturn\s+)(?:float4|vec4)\s*\([^;]*\)(\s*;)", "return"),
)


def _ctor_for(source):
    return ("float4", "float3") if "float4" in source else ("vec4", "vec3")


def _inject_visualization(source, expression):
    """Rewrite the final colour output to show `expression` instead.

    Declaration-aware first: a GLSL `out vec4 NAME;` (any name) gets its
    last assignment rewritten, or an assignment inserted before main's
    closing brace when never assigned. Then generic patterns. Returns
    (new_source, pattern_name) or (None, None) - never guesses blindly.
    """
    import re
    ctor, vec = _ctor_for(source)
    value = "%s(%s(%s), 1.0)" % (ctor, vec, expression)
    decls = re.findall(r"\bout\s+(?:vec4|float4)\s+(\w+)\s*;", source)
    for name in decls:
        assigns = list(re.finditer(r"(\b%s\s*=\s*)([^;]+)(;)" % re.escape(name),
                                   source))
        if assigns:
            m = assigns[-1]
            return (source[:m.start()] + m.group(1) + value + m.group(3)
                    + source[m.end():]), "declared_out"
    if decls:
        brace = source.rfind("}")
        if brace > 0:
            return (source[:brace] + "    %s = %s;\n" % (decls[0], value)
                    + source[brace:]), "declared_out_insert"
    for pattern, kind in _INJECT_PATTERNS:
        matches = list(re.finditer(pattern, source))
        if not matches:
            continue
        m = matches[-1]
        if kind in ("assign", "field"):
            replacement = "%s%s%s" % (m.group(1), value, m.group(3))
        else:
            replacement = "%s%s%s" % (m.group(1), value, m.group(2))
        return source[:m.start()] + replacement + source[m.end():], kind
    return None, None


def _visualize_shader(router, args):
    """Show a shader intermediate value as colour (Bread-style debug view)."""
    cid = args.get("capture_id")
    expression = args.get("expression")
    if not expression:
        raise OpError("bad_params", "expression is required, e.g. 'albedo' "
                      "or 'normal * 0.5 + 0.5'")
    source = args.get("source")
    stage = args.get("stage") or "Pixel"
    if not source:
        shader = router.call("get_shader", {
            "capture_id": cid, "event_id": args.get("event_id"),
            "stage": stage})
        sources = shader.get("sources") or []
        source = sources[0].get("contents") if sources else None
        if not source:
            raise OpError("no_source",
                          "Bound shader has no readable source; pass source "
                          "explicitly or use disassemble_shader + debug_shader.")
    injected, pattern = _inject_visualization(source, expression)
    if injected is None:
        return {"applied": False, "expression": expression,
                "evidence": "heuristic",
                "guidance": "No known colour-output pattern matched. Edit "
                            "the source so the final output is "
                            "vec4(vec3(%s), 1.0) (GLSL) or "
                            "float4(float3(%s), 1.0) (HLSL), then call "
                            "shader_edit mode=replace." % (expression, expression),
                "source_chars": len(source)}
    out = {"applied": False, "expression": expression, "pattern": pattern,
           "injected_source": injected, "evidence": "derived",
           "note": "Scalar/vec3 expressions are broadcast to RGB; scale "
                   "values outside [0,1] yourself (e.g. 'x * 0.1')."}
    if args.get("apply"):
        result = router.call("shader_edit", {
            "capture_id": cid, "event_id": args.get("event_id"),
            "stage": stage, "mode": "replace",
            "encoding": args.get("encoding") or "GLSL",
            "entry_point": args.get("entry_point") or "main",
            "source": injected})
        out["shader_edit"] = result
        # Only claim applied when the backend actually registered a
        # replacement; the synthetic backend answers encodings for every
        # mode and must not be reported as a hot-replace.
        out["applied"] = bool(result.get("replaced"))
        if out["applied"]:
            out["note"] += " Restore with shader_edit mode=restore."
        else:
            out["note"] += (" Backend registered no replacement (see shader_edit "
                            "result); injected source is return-only.")
    return out



def _pages(router, op, params, first):
    page = first
    offset = 0
    while True:
        yield page
        meta = page.get("page") or {}
        if not meta.get("has_more"):
            break
        if meta.get("offset") != offset or not meta.get("returned"):
            raise OpError("invalid_page", "No pagination progress for %s" % op)
        offset += meta["returned"]
        page = router.call(op, dict(params, offset=offset, limit=1000))


def _pixel_writers(router, args, x, y):
    params = {k: args.get(k) for k in
              ("capture_id", "resource_id", "resource_name", "event_id")}
    params.update(x=x, y=y, limit=100)
    history = router.call("pixel_history", params)
    writers = []
    for page in _pages(router, "pixel_history", params, history):
        for mod in page.get("modifications") or []:
            if isinstance(mod, dict) and mod.get("passed") is True:
                event = mod.get("eventId", mod.get("event_id"))
                if event is not None:
                    writers.append(event)
    return history, writers


def _region_query(router, args):
    """Which draws wrote this screen region? (Bread RT-annotation, agent form)

    Samples pixel_history on a bounded grid over the region and aggregates
    writing events. Derived: grid sampling can miss thin geometry between
    samples; increase grid for denser coverage (cap 8x8 histories).
    """
    x0, y0 = int(args.get("x") or 0), int(args.get("y") or 0)
    width = max(1, int(args.get("width") or 1))
    height = max(1, int(args.get("height") or 1))
    grid = max(1, min(int(args.get("grid") or 3), 8))
    writers = {}
    samples = []
    for gy in range(grid):
        for gx in range(grid):
            x = x0 + (width - 1) * gx // max(1, grid - 1) if grid > 1 else x0
            y = y0 + (height - 1) * gy // max(1, grid - 1) if grid > 1 else y0
            history, events = _pixel_writers(router, args, x, y)
            for event_id in set(events):
                entry = writers.setdefault(event_id, {
                    "event_id": event_id, "samples_hit": 0,
                    "passed_samples": 0})
                entry["samples_hit"] += 1
                entry["passed_samples"] += 1
            count = (history.get("page") or {}).get("total", len(history["modifications"]))
            samples.append({"x": x, "y": y, "modifications": count,
                            "last_writer": events[-1] if events else None})
    ranked = sorted(writers.values(),
                    key=lambda w: (-w["passed_samples"], w["event_id"]))
    return {"region": {"x": x0, "y": y0, "width": width, "height": height},
            "grid": grid, "samples": samples, "writers": ranked,
            "evidence": "derived",
            "note": "Grid-sampled pixel histories; thin geometry between "
                    "samples can be missed. Follow up with pixel_history "
                    "at a specific point or debug_shader at a writer event."}


# -- v1.3 composites distilled from scarletfantasy/renderdoc-mcp,
#    BANANASJIM/rdc-cli, EdenLabs/agentic-renderdoc (mechanisms only) ------

def _event_dossier(router, args):
    """One bounded call: event + pass + pipeline + bindings + shaders."""
    cid, event_id = args.get("capture_id"), args.get("event_id")
    if event_id is None:
        raise OpError("bad_params", "event_id is required")
    dossier = {"event_id": event_id}
    dossier["event"] = router.call("get_event", {
        "capture_id": cid, "event_id": event_id})
    passes = router.call("list_passes", {"capture_id": cid})["passes"]
    dossier["evidence"] = dossier["event"].get("evidence", "derived")
    dossier["pass"] = next(
        (p for p in passes
         if p["first_event"] <= event_id <= p["last_event"]), None)
    dossier["pipeline"] = router.call("pipeline_state", {
        "capture_id": cid, "event_id": event_id})
    budget = int(args.get("max_chars") or 0)
    try:
        dossier["bindings"] = router.call("bindings", {
            "capture_id": cid, "event_id": event_id})
    except OpError as exc:
        dossier["bindings_error"] = exc.code
    if budget:
        text = json.dumps(dossier, default=str)
        if len(text) > budget:
            dossier["bindings"] = {"truncated": True,
                                   "note": "bindings dropped to fit "
                                           "max_chars=%d" % budget}
            dossier["budget_applied"] = budget
    return dossier


def _analysis_worklist(router, args):
    """Ranked next investigation steps from overview + diagnostics."""
    cid = args.get("capture_id")
    focus = (args.get("focus") or "performance").lower()
    limit = max(1, min(int(args.get("limit") or 10), 50))
    overview, events = _overview_and_draws(router, cid)
    checks = (["performance", "vram", "draws"] if focus == "performance"
              else ["mobile", "vram", "draws"])
    analysis = diagnostics.analyze(overview, events, checks)
    items = []
    for finding in analysis.get("findings") or []:
        items.append({"kind": "finding", "severity": finding.get("severity"),
                      "check": finding.get("check"),
                      "summary": finding.get("summary"),
                      "hint": finding.get("hint"),
                      "evidence": finding.get("evidence", "heuristic")})
    for draw in (overview.get("top_draws_by_indices") or [])[:5]:
        items.append({"kind": "hot_draw", "event_id": draw.get("event_id"),
                      "name": draw.get("name"),
                      "triangles_estimate": draw.get("num_indices", 0) // 3,
                      "next": "event_dossier, then action_timings",
                      "evidence": "derived"})
    for tex in ((overview.get("memory") or {}).get("largest_textures") or [])[:3]:
        items.append({"kind": "large_texture",
                      "resource_id": tex.get("resource_id"),
                      "name": tex.get("name"), "bytes": tex.get("bytes"),
                      "next": "texture_stats + resource_usage",
                      "evidence": overview.get("evidence", "derived")})
    order = {"high": 0, "medium": 1, "low": 2}
    items.sort(key=lambda i: order.get(str(i.get("severity")).lower(), 1))
    return {"focus": focus, "worklist": items[:limit],
            "total_candidates": len(items), "evidence": "derived",
            "note": "Ranking is a heuristic starting point, not a verdict; "
                    "verify with measured timings/pixels."}


def _probe_texture_regions(router, args):
    """Find sparse/active/bad areas in a texture without exporting it."""
    import math
    cid = args.get("capture_id")
    width = max(1, min(int(args.get("width") or 64), 64))
    height = max(1, min(int(args.get("height") or 64), 64))
    mode = (args.get("channel_mode") or "luma").lower()
    threshold = float(args.get("threshold", 0.5))
    region = router.call("sample_region", {
        "capture_id": cid, "resource_id": args.get("resource_id"),
        "resource_name": args.get("resource_name"),
        "x": int(args.get("x") or 0), "y": int(args.get("y") or 0),
        "width": width, "height": height,
        "event_id": args.get("event_id")})
    rows = region.get("pixels") or []
    values = []
    for row in rows:
        vals = []
        for pixel in row:
            comps = []
            if isinstance(pixel, dict):
                for key in ("floatValue", "uintValue", "intValue"):
                    if pixel.get(key):
                        comps = [float(c) for c in pixel[key]]
                        break
            vals.append(comps)
        values.append(vals)
    hits = []
    flat = [c for row in values for px in row for c in px[:3] if math.isfinite(c)]
    mean = sum(flat) / len(flat) if flat else 0.0
    for y, row in enumerate(values):
        for x, comps in enumerate(row):
            if not comps:
                continue
            rgb = (comps + [0.0, 0.0, 0.0])[:3]
            luma = 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]
            score = None
            if mode == "luma" and luma > threshold:
                score = luma
            elif mode == "max_rgb" and max(rgb) > threshold:
                score = max(rgb)
            elif mode == "alpha" and len(comps) > 3 and comps[3] > threshold:
                score = comps[3]
            elif mode == "nan_inf" and any(
                    math.isnan(c) or math.isinf(c) for c in comps):
                score = 1.0
            elif mode == "local_outlier" and abs(luma - mean) > threshold:
                score = abs(luma - mean)
            elif mode == "gradient" and x + 1 < len(row) and row[x + 1]:
                nxt = (row[x + 1] + [0.0, 0.0, 0.0])[:3]
                grad = max(abs(a - b) for a, b in zip(rgb, nxt))
                if grad > threshold:
                    score = grad
            if score is not None and math.isfinite(score):
                comps = [c if math.isfinite(c) else str(c) for c in comps]
                hits.append({"x": int(args.get("x") or 0) + x,
                             "y": int(args.get("y") or 0) + y,
                             "value": comps, "score": score})
    hits.sort(key=lambda h: -h["score"])
    return {"channel_mode": mode, "threshold": threshold,
            "region": {"x": int(args.get("x") or 0), "y": int(args.get("y") or 0),
                       "width": width, "height": height},
            "mean_rgb": mean, "hits": hits[:100], "total_hits": len(hits),
            "evidence": region.get("evidence", "derived"),
            "note": "Sampled via PickPixel grid; follow up hits with "
                    "pixel_history / region_query."}


def _compare_events(router, args):
    """Diff pipeline state between two events in one capture."""
    cid = args.get("capture_id")
    a_id, b_id = args.get("event_id_a"), args.get("event_id_b")
    if a_id is None or b_id is None:
        raise OpError("bad_params", "event_id_a and event_id_b are required")
    state_a = router.call("pipeline_state", {"capture_id": cid, "event_id": a_id})
    state_b = router.call("pipeline_state", {"capture_id": cid, "event_id": b_id})
    diffs = []

    def walk(path, va, vb):
        if isinstance(va, dict) and isinstance(vb, dict):
            for key in sorted(set(va) | set(vb)):
                if key in ("event_id", "evidence"):
                    continue
                walk("%s.%s" % (path, key) if path else key,
                     va.get(key), vb.get(key))
        elif va != vb:
            diffs.append({"path": path, "a": va, "b": vb})

    walk("", state_a, state_b)
    return {"event_id_a": a_id, "event_id_b": b_id, "diffs": diffs[:200],
            "total_diffs": len(diffs), "evidence": state_a.get("evidence", "derived")}


def _investigation(router, args):
    """Pin evidence during a debugging session; summarize later.

    Server-side workspace keyed by investigation_id. Evidence entries are
    caller-supplied summaries (tool name + note + optional event/resource),
    never fabricated measurements.
    """
    store = getattr(router, "_investigations", None)
    if store is None:
        store = router._investigations = {}
    action = (args.get("action") or "summary").lower()
    inv_id = args.get("investigation_id") or "default"
    if action == "create":
        store[inv_id] = {"id": inv_id, "title": args.get("title"),
                         "capture_id": args.get("capture_id"),
                         "focus": args.get("focus"), "evidence": []}
        return {"created": inv_id, "evidence": "derived"}
    if action == "list":
        return {"investigations": sorted(store), "evidence": "derived"}
    inv = store.get(inv_id)
    if inv is None:
        raise OpError("not_found", "No investigation %r; action=create first"
                      % inv_id)
    if action == "pin":
        entry = {"tool": args.get("tool"), "note": args.get("note"),
                 "event_id": args.get("event_id"),
                 "resource_id": args.get("resource_id")}
        if not entry["note"]:
            raise OpError("bad_params", "pin needs a note (what this proves)")
        inv["evidence"].append(entry)
        return {"pinned": len(inv["evidence"]), "investigation_id": inv_id,
                "evidence": "derived"}
    if action == "focus":
        inv["focus"] = args.get("focus")
        return {"investigation_id": inv_id, "focus": inv["focus"],
                "evidence": "derived"}
    if action == "close":
        del store[inv_id]
        return {"closed": inv_id, "evidence": "derived"}
    if action == "summary":
        entries, page = _paginate(inv["evidence"], args)
        return dict(inv, evidence_count=page["total"], entries=entries,
                    page=page, evidence="derived")
    raise OpError("bad_params",
                  "action must be create|pin|focus|summary|list|close")


# -- v1.4: capture context sidecar (aliases/notes that survive sessions) ---

def _context_path(key):
    import hashlib
    base = os.environ.get("RENDERDOC_MCP_REGISTRY") or os.path.join(
        os.path.expanduser("~"), ".renderdoc-mcp-ultimate")
    digest = hashlib.sha256(str(key).encode("utf-8")).hexdigest()[:16]
    return os.path.join(base, "context", digest + ".json")


def _capture_context(router, args):
    """Persistent per-capture aliases and notes (sidecar JSON).

    Aliases give resources/parameters readable names across sessions
    (Bread's parameter-alias mechanism); notes record investigation
    conclusions next to the capture they belong to.
    """
    key = args.get("path") or args.get("capture_id") or "default"
    path = _context_path(key)
    context = {"key": key, "aliases": {}, "notes": []}
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                context.update(json.load(fh))
        except Exception:
            pass
    action = (args.get("action") or "get").lower()
    if action == "get":
        return dict(context, sidecar=path, evidence="derived")
    if action == "set_alias":
        if not args.get("alias") or not args.get("target"):
            raise OpError("bad_params", "set_alias needs alias and target")
        context["aliases"][args["alias"]] = args["target"]
    elif action == "note":
        if not args.get("note"):
            raise OpError("bad_params", "note action needs note text")
        context["notes"].append({"note": args["note"],
                                  "event_id": args.get("event_id"),
                                  "at": time.time()})
    elif action == "clear":
        context = {"key": key, "aliases": {}, "notes": []}
    else:
        raise OpError("bad_params", "action must be get|set_alias|note|clear")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(context, fh, indent=2)
    return dict(context, sidecar=path, saved=True, evidence="derived")


# -- v1.5 composites: bad-pixel trace + stepwise debug session -----------

def _trace_bad_pixel(router, args):
    """One call from a bad pixel to its writer, state and neighbourhood.

    pixel_history -> last writing event -> event_dossier -> probe the
    surrounding region for NaN/Inf and local outliers. Evidence stays
    labelled per section; the verdict is derived, never measured.
    """
    cid = args.get("capture_id")
    x, y = int(args["x"]), int(args["y"])
    history, writers = _pixel_writers(router, args, x, y)
    result = {"x": x, "y": y, "history": history,
              "writers": len(writers), "evidence": "derived"}
    if writers:
        event_id = writers[-1]
        result["last_writer_event"] = event_id
        try:
            result["dossier"] = _event_dossier(
                router, {"capture_id": cid, "event_id": event_id,
                         "max_chars": args.get("max_chars")})
        except OpError as exc:
            result["dossier_error"] = exc.code
    radius = int(args.get("radius") or 8)
    for mode in ("nan_inf", "local_outlier"):
        try:
            result["probe_" + mode] = _probe_texture_regions(router, {
                "capture_id": cid, "resource_id": args.get("resource_id"),
                "resource_name": args.get("resource_name"),
                "event_id": args.get("event_id"),
                "x": max(0, x - radius), "y": max(0, y - radius),
                "width": radius * 2 + 1, "height": radius * 2 + 1,
                "channel_mode": mode})
        except OpError as exc:
            result["probe_" + mode + "_error"] = exc.code
    steps = []
    if writers:
        steps.append("Inspect last writer event %s bindings/cbuffers "
                     "(dossier included)." % result["last_writer_event"])
        steps.append("debug_shader kind=pixel at (%d,%d) on that event "
                     "to see the computed colour." % (x, y))
    else:
        steps.append("No writer recorded: pixel may be cleared, culled, "
                     "or outside the bound target at this event.")
    if (result.get("probe_nan_inf") or {}).get("total_hits"):
        steps.append("NaN/Inf present nearby: check shader math "
                     "(normalize(0), pow(negative), divide by zero).")
    result["next_steps"] = steps
    return result


def _shader_debug_session(router, args):
    """Stepwise cursor over a debug_shader trace (scarletfantasy-style).

    action=start runs debug_shader once and stores states server-side;
    step/back/goto move the cursor; vars returns the state at cursor.
    """
    sessions = getattr(router, "_debug_sessions", None)
    if sessions is None:
        sessions = router._debug_sessions = {}
    action = (args.get("action") or "start").lower()
    if action == "start":
        trace = router.call("debug_shader", {
            k: args.get(k) for k in
            ("capture_id", "event_id", "kind", "x", "y", "vertex_id",
             "instance_id", "index", "group", "thread", "max_steps")
            if args.get(k) is not None})
        states = trace.get("states") or []
        sid = "dbg-" + uuid.uuid4().hex
        sessions[sid] = {"states": states, "cursor": 0,
                         "event_id": trace.get("event_id"),
                         "truncated": trace.get("truncated")}
        return {"session_id": sid, "states": len(states), "cursor": 0,
                "state": states[0] if states else None,
                "truncated": trace.get("truncated"),
                "evidence": trace.get("evidence", "measured")}
    sid = args.get("session_id")
    session = sessions.get(sid)
    if session is None:
        raise OpError("not_found", "Unknown debug session %r" % sid,
                      "action=start first.")
    states, cursor = session["states"], session["cursor"]
    if action == "step":
        cursor = min(len(states) - 1, cursor + int(args.get("count") or 1))
    elif action == "back":
        cursor = max(0, cursor - int(args.get("count") or 1))
    elif action == "goto":
        cursor = max(0, min(len(states) - 1, int(args.get("index") or 0)))
    elif action == "vars":
        pass
    elif action == "close":
        del sessions[sid]
        return {"session_id": sid, "closed": True}
    else:
        raise OpError("bad_params",
                      "action must be start|step|back|goto|vars|close")
    session["cursor"] = cursor
    return {"session_id": sid, "cursor": cursor, "states": len(states),
            "state": states[cursor] if states else None,
            "at_end": cursor >= len(states) - 1, "evidence": "derived"}


# -- profile report (RGP-style per-pass timing table) ---------------------

def _profile_report(router, args):
    """Per-pass GPU timing table with share-of-frame, RGP-style.

    Rows: pass, draws, duration_ms (when timings exist), share_pct.
    Optionally writes CSV. Durations are measured when the backend
    provides them; missing timings are reported, never invented.
    """
    cid = args.get("capture_id")
    listing = router.call("list_passes", {"capture_id": cid})
    timings, pass_ms = {}, {}
    evidence = listing.get("evidence")
    params = {"capture_id": cid, "by_pass": True, "limit": 1000}
    try:
        timing = router.call("action_timings", params)
        pass_ms = timing.get("pass_ms") or {}
        evidence = timing.get("evidence", evidence)
        # Older bridges return event pages.
        for page in _pages(router, "action_timings", params, timing):
            for row in page.get("timings") or page.get("events") or []:
                ms = row.get("duration_ms")
                if row.get("duration") is not None:
                    ms = row["duration"] * 1000
                if ms is not None and row.get("event_id") is not None:
                    timings[row["event_id"]] = ms
    except OpError:
        timings.clear()  # Never publish partial totals after a failed page.
    rows = []
    for p in listing.get("passes") or []:
        duration = pass_ms.get(p.get("name"))
        if duration is None:
            duration = p.get("duration_ms", p.get("ms"))
        if duration is None and timings:
            span = [ms for event, ms in timings.items()
                    if p["first_event"] <= event <= p["last_event"]]
            duration = sum(span) if span else None
        rows.append({"pass": p.get("name"), "draws": p.get("draws", p.get("draw_count")),
                     "first_event": p.get("first_event"),
                     "last_event": p.get("last_event"),
                     "duration_ms": duration})
    durations = [r["duration_ms"] for r in rows if r["duration_ms"] is not None]
    total = sum(durations)
    for row in rows:
        row["share_pct"] = (round(100.0 * row["duration_ms"] / total, 2)
                            if row["duration_ms"] is not None and total else None)
    rows.sort(key=lambda r: -(r["duration_ms"] or 0))
    result = {"rows": rows, "total_ms": round(total, 4) if durations else None,
              "timings_available": bool(durations),
              "evidence": evidence if durations and evidence else "derived",
              "note": None if durations else "No GPU durations from backend."}
    if args.get("output"):
        output = router.check_path(args["output"], write=True)
        lines = ["pass,draws,first_event,last_event,duration_ms,share_pct"]
        for row in rows:
            lines.append(",".join(str(row[k]) for k in
                                  ("pass", "draws", "first_event",
                                   "last_event", "duration_ms", "share_pct")))
        _write_text(output, "\n".join(lines) + "\n")
        result["saved_csv"] = output
    return result


TOOLS = [
    Tool("event_dossier", "One bounded call for an event: action, owning "
         "pass, pipeline state and bindings. Prefer over separate calls.",
         _obj({**CAP, **EVENT,
               "max_chars": _i("Token budget: drop bindings beyond this size.")},
              ["event_id"]), _event_dossier, "core"),
    Tool("analysis_worklist", "Ranked next investigation steps from "
         "overview + diagnostics (focus=performance|correctness). "
         "Heuristic starting point, verify with measured tools.",
         _obj({**CAP, "focus": _s("performance (default) | correctness."),
               "limit": _i("Max items (default 10, cap 50).")}),
         _analysis_worklist, "core"),
    Tool("probe_texture_regions", "Find sparse/active/bad areas in a "
         "texture region without exporting it: channel_mode luma|max_rgb|"
         "alpha|nan_inf|local_outlier|gradient with threshold.",
         _obj({**CAP, **EVENT, **RES,
               "x": _i("Region left."), "y": _i("Region top."),
               "width": _i("Width px (default 64, cap 64)."),
               "height": _i("Height px (default 64, cap 64)."),
               "channel_mode": _s("luma (default)|max_rgb|alpha|nan_inf|"
                                  "local_outlier|gradient."),
               "threshold": {"type": "number",
                             "description": "Hit threshold (default 0.5)."}}),
         _probe_texture_regions),
    Tool("compare_events", "Diff pipeline state between two events in one "
         "capture (what changed between these draws?).",
         _obj({**CAP, "event_id_a": _i("First event."),
               "event_id_b": _i("Second event.")},
              ["event_id_a", "event_id_b"]), _compare_events),
    Tool("investigation", "Debugging-session workspace: action=create|pin|"
         "focus|summary|list|close. Pin evidence notes as you go, "
         "summarize the case later.",
         _obj({**CAP, **PAGE, "action": _s("create|pin|focus|summary|list|close."),
               "investigation_id": _s("Workspace id (default 'default')."),
               "title": _s("Title (create)."), "focus": _s("Focus note."),
               "tool": _s("Tool that produced the evidence (pin)."),
               "note": _s("What this evidence proves (pin, required)."),
               "event_id": _i("Related event (pin)."),
               "resource_id": _s("Related resource (pin).")}),
         _investigation, "full", read_only=False),
    Tool("capture_context", "Persistent per-capture aliases and notes "
         "(sidecar JSON): action=get|set_alias|note|clear. Aliases give "
         "resources/parameters readable names across sessions.",
         _obj({**CAP, "path": _s("Capture path key (stable across sessions)."),
               "action": _s("get (default)|set_alias|note|clear."),
               "alias": _s("Alias name (set_alias)."),
               "target": _s("What the alias refers to (set_alias)."),
               "note": _s("Note text (note)."),
               "event_id": _i("Related event (note).")}),
         _capture_context, "full", read_only=False),
    Tool("trace_bad_pixel", "One call from a bad pixel to its last writer, "
         "that event's dossier, and a NaN/outlier probe of the neighbourhood, "
         "with derived next steps.",
         _obj({**CAP, **EVENT, "x": _i("Pixel X."), "y": _i("Pixel Y."),
               "resource_id": _s("Target resource (default: current RT)."),
               "radius": _i("Probe radius px (default 8)."),
               "max_chars": _i("Dossier token budget.")}, ["x", "y"]),
         _trace_bad_pixel, "full"),
    Tool("shader_debug_session", "Stepwise cursor over a debug_shader trace: "
         "action=start|step|back|goto|vars|close. States are fetched once "
         "and stepped server-side.",
         _obj({**CAP, **EVENT,
               "action": _s("start (default)|step|back|goto|vars|close."),
               "session_id": _s("Session from start."),
               "kind": _s("pixel|vertex|thread|mesh_thread (start)."),
               "x": _i("Pixel X (start)."), "y": _i("Pixel Y (start)."),
               "count": _i("Steps to move (step/back)."),
               "index": _i("State index (goto)."),
               "max_steps": _i("Cap states fetched at start.")}),
         _shader_debug_session, "full", read_only=False),
    Tool("profile_report", "RGP-style per-pass GPU timing table: pass, draws, "
         "duration_ms, share of frame; optional CSV output. Missing timings "
         "are reported, never invented.",
         _obj({**CAP, "output": _s("Optional CSV output path.")}),
         _profile_report, "full", read_only=False),
    Tool("doctor", "Diagnose the environment: RenderDoc install, Python module, "
         "renderdoccmd, live bridge windows, open captures. Start here when "
         "anything fails.", _obj({}), _doctor, "core"),
    Tool("list_instances", "List live qrenderdoc bridge windows and open capture handles.",
         _obj({}), _list_instances, "core"),
    Tool("open_capture", "Open a .rdc headless (path) or attach to the capture open "
         "in qrenderdoc (no path / backend=live). Returns a capture_id handle used "
         "by every other tool. Multiple captures can be open for diff.",
         _obj({"path": _s("Path to .rdc file. Omit to attach live."),
               "backend": {"type": "string", "enum": ["auto", "headless", "live", "synthetic", "remote"]},
               "remote_url": _s("Remote replay server URL (backend=remote; "
                              "loopback or exact RENDERDOC_MCP_REMOTE URL)."),
               "window_id": _i("Live window id when several qrenderdoc windows are open."),
               "capture_id": _s("Optional explicit handle name."),
               "api_validation": _b("Replay with API validation (debug messages)."),
               "optimisation": _s("Replay optimisation: NoOptimisation|Conservative|Balanced|Fastest."),
               "fake_markers": _b("Add fake marker regions from output bindings (immediately after load).")}),
         _op("open_capture"), "core", read_only=False),
    Tool("close_capture", "Close a capture handle and free its replay.",
         _obj(dict(CAP)), _op("close_capture"), "core", read_only=False),
    Tool("list_captures", "List .rdc files in a directory, newest first.",
         _obj({"directory": _s("Directory to scan (default cwd)."),
               "pattern": _s("Glob pattern (default *.rdc)."), **PAGE}),
         _list_captures, "core"),
    Tool("capture_info", "Cheap capture metadata without replay: driver, sections, "
         "dependencies, machine info. Accepts path or capture_id.",
         _obj({"path": _s("Path to .rdc (no replay started)."), **CAP}),
         _op("capture_info"), "core"),
    Tool("capture_status", "Summary of an open capture: API, frame, counts, fatal error.",
         _obj(dict(CAP)), _op("capture_status"), "core"),
    Tool("list_events", "List frame events/actions with marker paths. kind=draws|markers|all, "
         "filter by marker substring and event range. Paginated, summary-first.",
         _obj({**CAP, **PAGE, "kind": {"type": "string", "enum": ["all", "draws", "markers"]},
               "marker": _s("Marker/pass name substring."),
               "min_event": _i("Minimum event id."), "max_event": _i("Maximum event id.")}),
         _op("list_events"), "core"),
    Tool("get_event", "One event in detail, including the structured API call chunk.",
         _obj({**CAP, "event_id": _i("Event id.")}, ["event_id"]),
         _op("get_event")),
    Tool("find_events", "Find events by name/marker text, or reverse-lookup every event "
         "that uses a resource/shader/texture (resource_id or resource_name).",
         _obj({**CAP, **PAGE, **RES, "query": _s("Name/marker substring.")}),
         _op("find_events"), "core"),
    Tool("set_event", "Move the replay cursor to an event (state after that event).",
         _obj({**CAP, "event_id": _i("Event id."), "force": _b("Force re-replay.")},
              ["event_id"]), _op("set_event"), "core", read_only=False),
    Tool("frame_overview", "One-call frame summary: API, counts, passes, top draws, "
         "texture/buffer memory and largest textures.",
         _obj(dict(CAP)), _op("frame_overview"), "core"),
    Tool("list_passes", "Render passes derived from marker regions with draw/triangle counts.",
         _obj(dict(CAP)), _op("list_passes"), "core"),
    Tool("frame_graph", "Frame flow graph: passes as nodes, resources as "
         "producer->consumer edges, plus a Mermaid flowchart. Derived from "
         "resource usage mapped to marker passes.",
         _obj({**CAP, "kind": _s("textures (default) | buffers | all."),
               "limit": _i("Max resources to check (default 64, cap 256)."),
               "detail": _s("passes (default) | resources (resource nodes in Mermaid).")}),
         _frame_graph, "core"),
    Tool("get_pass", "One pass with output targets at its first/last event.",
         _obj({**CAP, "name": _s("Pass/marker name substring.")}), _op("get_pass")),
    Tool("pipeline_state", "Pipeline state at an event: common PipeState getters, bound "
         "shaders per stage; detail=full adds API-specific state (Vulkan/D3D11/D3D12/GL).",
         _obj({**CAP, **EVENT,
               "detail": {"type": "string", "enum": ["summary", "full"]}}),
         _op("pipeline_state"), "core"),
    Tool("get_bindings", "Shader bindings per stage (constant blocks, SRV/UAV, samplers) "
         "plus descriptor accesses at the event (bindless).",
         _obj({**CAP, **EVENT, "stage": _s("Shader stage, e.g. Pixel, Compute, Mesh.")}),
         _op("bindings"), "core"),
    Tool("descriptors", "Descriptor stores/access/contents/samplers/locations "
         "(D3D12 heaps, Vulkan descriptor sets, bindless).",
         _obj({**CAP, **EVENT, **RES,
               "mode": {"type": "string",
                        "enum": ["stores", "access", "contents", "samplers", "locations"]},
               "ranges": {"type": "array", "items": {"type": "object"},
                          "description": "Descriptor ranges [{offset,count}]."}}),
         _op("descriptors")),
    Tool("vertex_inputs", "Vertex buffers, index buffer, vertex input layout and topology at an event.",
         _obj({**CAP, **EVENT}), _op("vertex_inputs")),
    Tool("list_shaders", "All shader resources in the capture.",
         _obj({**CAP, **PAGE}), _op("list_shaders"), "core"),
    Tool("get_shader", "Shader reflection + source files for the shader bound at a stage "
         "(or resource_id). Includes entry points.",
         _obj({**CAP, **EVENT, **RES, "stage": _s("Stage (default Pixel)."),
               "entry_point": _s("Entry point name.")}),
         _op("get_shader"), "core"),
    Tool("disassemble_shader", "Disassembly for a bound shader; list available targets "
         "(native, SPIR-V, DXIL, ISA where supported).",
         _obj({**CAP, **EVENT, **RES, "stage": _s("Stage (default Pixel)."),
               "target": _s("Disassembly target name (empty = default)."),
               "max_chars": _i("Cap returned characters.")}),
         _op("disassemble")),
    Tool("search_shaders", "Search shader source across the capture for a substring; "
         "returns file/line hits.",
         _obj({**CAP, "query": _s("Substring to find."), **PAGE,
               "max_shaders": _i("Cap shaders scanned.")}, ["query"]),
         _op("search_shaders")),
    Tool("cbuffer_contents", "Constant blocks of a bound shader; pass slot to read "
         "variable values at the event.",
         _obj({**CAP, **EVENT, "stage": _s("Stage (default Pixel)."),
               "slot": _i("Constant block slot index."),
               "offset": _i("Byte offset override."), "length": _i("Byte length override.")}),
         _op("cbuffer"), "core"),
    Tool("cbuffer_edit", "Live-edit constant buffer parameters: "
         "mode=preview computes patched bytes + diff; mode=apply patches "
         "replay where the RenderDoc build exposes a buffer-override API "
         "(upstream Python has none - preview then bake via shader_edit); "
         "mode=restore undoes an apply.",
         _obj({**CAP, **EVENT, **RES,
               "mode": {"type": "string", "enum": ["preview", "apply", "restore"]},
               "stage": _s("Stage (default Pixel)."),
               "slot": _i("Constant block slot index (default 0)."),
               "edits": {"type": "array", "description":
                         "Typed edits: {name} alone resolves offset/type from reflection; or {offset, type: float|float2|"
                         "float3|float4|int*|uint*|bool, values:[...]} or "
                         "{offset, base64}. Offsets are within the bound "
                         "constant block (see cbuffer_contents).",
                         "items": {"type": "object"}}}),
         _op("cbuffer_edit"), "full", read_only=False, destructive=True),
    Tool("list_resources", "Resources/textures/buffers in the capture, filterable by kind and name.",
         _obj({**CAP, **PAGE, "kind": _s("all|textures|buffers|shader|..."),
               "query": _s("Name substring.")}),
         _op("list_resources"), "core"),
    Tool("resource_info", "Description plus texture/buffer details for one resource.",
         _obj({**CAP, **RES}), _op("resource_info"), "core"),
    Tool("resource_usage", "Every event that uses a resource, with usage kind.",
         _obj({**CAP, **RES, **PAGE}), _op("resource_usage"), "core"),
    Tool("texture_stats", "Texture min/max values and optional histogram at an event.",
         _obj({**CAP, **EVENT, **RES, "mip": _i("Mip level."), "slice": _i("Array slice."),
               "sample": _i("MSAA sample."), "type_cast": _s("CompType cast, e.g. Float."),
               "histogram": _b("Also return a histogram.")}),
         _op("texture_stats")),
    Tool("pick_pixel", "Read one pixel value from a texture at an event (top-left origin).",
         _obj({**CAP, **EVENT, **RES, "x": _i("X coordinate."), "y": _i("Y coordinate."),
               "mip": _i("Mip."), "slice": _i("Slice."), "sample": _i("Sample.")},
              ["x", "y"]), _op("pick_pixel"), "core"),
    Tool("sample_texture_region", "Read a small pixel region (max 64x64) from a texture.",
         _obj({**CAP, **EVENT, **RES, "x": _i("Left."), "y": _i("Top."),
               "width": _i("Width (<=64)."), "height": _i("Height (<=64)."),
               "mip": _i("Mip."), "slice": _i("Slice.")}),
         _op("sample_region")),
    Tool("read_buffer", "Read buffer bytes (base64, capped) at an event.",
         _obj({**CAP, **EVENT, **RES, "offset": _i("Byte offset."),
               "length": _i("Byte length (0 = rest)."),
               "max_bytes": _i("Cap returned bytes.")}),
         _op("read_buffer")),
    Tool("read_texture", "Read raw texture subresource bytes (capped), or save_path to "
         "write PNG/DDS/EXR/JPG via SaveTexture.",
         _obj({**CAP, **EVENT, **RES, "mip": _i("Mip."), "slice": _i("Slice."),
               "sample": _i("Sample."), "max_bytes": _i("Cap returned bytes."),
               "save_path": _s("Write image file instead of returning bytes."),
               "format": _s("png|dds|exr|jpg|hdr|bmp|tga.")}),
         _op("read_texture"), read_only=False),
    Tool("post_vs_data", "Post-transform mesh data (VSOut/GSOut/MeshOut...): format, "
         "optionally raw vertex/index bytes.",
         _obj({**CAP, **EVENT, "stage": _s("MeshDataStage, e.g. VSOut, MeshOut."),
               "instance": _i("Instance index."), "view": _i("Multiview view."),
               "include_data": _b("Include raw buffer bytes (capped).")}),
         _op("post_vs")),
    Tool("mesh_info", "Mesh summary at an event: post-VS format + vertex inputs.",
         _obj({**CAP, **EVENT, "stage": _s("MeshDataStage (default VSOut).")}),
         _op("post_vs")),
    Tool("pixel_history", "History of modifications to one pixel: which events wrote it, "
         "pre/post values, pass/fail reasons.",
         _obj({**CAP, **EVENT, **RES, "x": _i("X."), "y": _i("Y."), **PAGE},
              ["x", "y"]), _op("pixel_history"), "core"),
    Tool("region_query", "Which draws wrote this screen region? Grid-"
         "samples pixel_history over the region and ranks writing events "
         "(agent form of circling a spot on the render target).",
         _obj({**CAP, **EVENT, **RES,
               "x": _i("Region left (default 0)."), "y": _i("Region top (default 0)."),
               "width": _i("Region width px (default 1)."),
               "height": _i("Region height px (default 1)."),
               "grid": _i("Samples per axis, 1-8 (default 3).")}),
         _region_query),
    Tool("debug_shader", "Shader debugging trace: kind=pixel|vertex|thread|mesh_thread. "
         "Returns capped execution states (ContinueDebug paging).",
         _obj({**CAP, **EVENT,
               "kind": {"type": "string",
                        "enum": ["pixel", "vertex", "thread", "mesh_thread"]},
               "x": _i("Pixel X."), "y": _i("Pixel Y."),
               "vertex_id": _i("Vertex id."), "instance_id": _i("Instance id."),
               "index": _i("Index-buffer index."),
               "group": {"type": "array", "items": {"type": "integer"}},
               "thread": {"type": "array", "items": {"type": "integer"}},
               "max_steps": _i("Cap debug states returned (default 200).")}),
         _op("debug_shader"), "core"),
    Tool("debug_messages", "Drain replay/API-validation debug messages at an event.",
         _obj({**CAP, **EVENT}), _op("debug_messages")),
    Tool("structured_query", "Structured data chunks: list/search by name (API calls, "
         "annotations), or fetch one chunk's parameters by index.",
         _obj({**CAP, **PAGE, "query": _s("Chunk name substring."),
               "index": _i("Chunk index to fetch in detail.")}),
         _op("structured_query")),
    Tool("counters", "GPU counters: mode=list (available + descriptions) or fetch values.",
         _obj({**CAP, **PAGE, "mode": {"type": "string", "enum": ["list", "fetch"]},
               "counters": {"type": "array", "items": {"type": "string"},
                            "description": "Counter names to fetch (default all)."}}),
         _op("counters"), "core"),
    Tool("action_timings", "Per-event GPU duration (EventGPUDuration), slowest first.",
         _obj({**CAP, **PAGE, "by_pass": _b("Sum milliseconds per pass in one replay.")}),
         _op("action_timings")),
    Tool("analyze", "Derived diagnostics with evidence labels: performance, draws, "
         "vram, mobile, state_changes, timings. Heuristics say so.",
         _obj({**CAP, "checks": {"type": "array", "items": {"type": "string"}}}),
         _analyze, "core"),
    Tool("export", "Export texture/render_target image, buffer bytes, post-VS mesh JSON, "
         "snapshot/bundle JSON, or Unity import manifest to output_path.",
         _obj({**CAP, **EVENT, **RES,
               "mode": {"type": "string",
                        "enum": ["texture", "render_target", "buffer", "mesh",
                                 "snapshot", "bundle", "unity"]},
               "output_path": _s("Destination file path."),
               "format": _s("Image format for texture mode."),
               "mip": _i("Mip."), "slice": _i("Slice."), "stage": _s("Mesh stage.")},
              ["output_path"]), _export, "core", read_only=False),
    Tool("visualize_shader", "Visualize a shader intermediate value as "
         "colour: rewrites the bound (or supplied) shader's final output "
         "to vec4(vec3(expression),1); apply=true hot-replaces it via "
         "shader_edit. Restore with shader_edit mode=restore.",
         _obj({**CAP, **EVENT,
               "expression": _s("Expression to show, e.g. 'albedo' or "
                                "'normal * 0.5 + 0.5'."),
               "stage": _s("Stage (default Pixel)."),
               "source": _s("Shader source override; default reads the bound shader."),
               "encoding": _s("Encoding for apply (default GLSL)."),
               "entry_point": _s("Entry point (default main)."),
               "apply": _b("Hot-replace the shader (default false: return "
                           "injected source only).")}),
         _visualize_shader, "full", read_only=False, destructive=True),
    Tool("shader_edit", "Hot shader editing: mode=encodings|build|replace|restore|"
         "restore_all. Replace swaps the bound shader for subsequent replay.",
         _obj({**CAP, **EVENT, **RES,
               "mode": {"type": "string",
                        "enum": ["encodings", "build", "replace", "restore", "restore_all"]},
               "stage": _s("Stage."), "encoding": _s("HLSL|GLSL|SPIRV|DXBC|DXIL..."),
               "entry_point": _s("Entry point (default main)."),
               "source": _s("Shader source text."),
               "source_base64": _s("Shader source/binary as base64.")}),
         _op("shader_edit"), "full", read_only=False, destructive=True),
    Tool("diff_captures", "Compare two open captures: mode=summary|draws|pipeline|"
         "resources|framebuffer. Passes aligned by marker, draws by marker+name.",
         _obj({"capture_id_a": _s("First capture handle."),
               "capture_id_b": _s("Second capture handle."),
               "mode": {"type": "string",
                        "enum": ["summary", "draws", "pipeline", "resources", "framebuffer"]},
               "event_id_a": _i("Event in A (pipeline/framebuffer)."),
               "event_id_b": _i("Event in B."),
               **RES}, ["capture_id_a", "capture_id_b"]),
         _diff, "core"),
    Tool("assert_check", "CI assertions against a capture: count, pixel, state, pass, clean "
         "(no error debug messages). Returns pass/fail with evidence.",
         _obj({**CAP, "assertions": {"type": "array", "items": {"type": "object"},
                                     "description": "Assertion specs, see docs/TOOLS.md."}},
              ["assertions"]), _assert, "core"),
    Tool("capture_frame", "Launch an app hooked for capture, inject into a PID, or wait "
         "for a new .rdc to appear (renderdoccmd).",
         _obj({"mode": {"type": "string", "enum": ["launch", "inject", "wait"]},
               "executable": _s("App to launch (launch mode)."),
               "args": {"type": "array", "items": {"type": "string"}},
               "working_dir": _s("Working directory."),
               "capture_file": _s("Capture file template path."),
               "pid": _i("Process id (inject mode)."),
               "directory": _s("Directory to watch (wait mode)."),
               "timeout": _i("Timeout seconds.")}),
         _capture_frame, "full", read_only=False, destructive=True),
    Tool("list_targets", "Remote device protocols and devices (Android etc.) for "
         "remote capture/replay.",
         _obj({}), _op("targets")),
    Tool("convert_capture", "Convert a capture between formats (rdc/zip/xml...) via "
         "CaptureFile.Convert or renderdoccmd.",
         _obj({"path": _s("Input capture."), "output_path": _s("Output file."),
               "format": _s("Output format (default rdc).")},
              ["path", "output_path"]), _convert, "full", read_only=False),
    Tool("capture_sections", "Capture file sections and shader-debug dependencies: "
         "mode=list|extract|dependencies|embed_dependencies|remove_dependencies.",
         _obj({**CAP, "path": _s("Capture path (alternative to capture_id)."),
               "mode": {"type": "string",
                        "enum": ["list", "extract", "dependencies",
                                 "embed_dependencies", "remove_dependencies"]},
               "name": _s("Section name."), "index": _i("Section index."),
               "output_path": _s("Extract destination."),
               "max_bytes": _i("Cap returned bytes.")}),
         _sections, "full", read_only=False, destructive=True),
    Tool("thumbnail", "Extract the embedded capture thumbnail to an image file.",
         _obj({"path": _s("Capture path."), "output_path": _s("Image destination."),
               "format": _s("png|jpg|bmp.")}, ["path", "output_path"]),
         _thumbnail, "full", read_only=False),
    Tool("generate_report", "Markdown/HTML frame report (overview + findings); "
         "optionally written to output_path.",
         _obj({**CAP, "format": {"type": "string", "enum": ["markdown", "html"]},
               "output_path": _s("Write report here instead of returning it."),
               "checks": {"type": "array", "items": {"type": "string"}}}),
         _report, read_only=False),
    Tool("batch_analyze", "Open and analyze every .rdc in a directory; per-capture "
         "counts and findings. Failures are reported, not hidden.",
         _obj({"directory": _s("Directory of captures."), "limit": _i("Max captures.")}),
         _batch, read_only=False),
    Tool("live_ui", "Live qrenderdoc UI control: status, goto_event, view_texture. "
         "Requires the bridge extension.",
         _obj({"action": {"type": "string",
                          "enum": ["status", "goto_event", "view_texture"]},
               "event_id": _i("Event to jump to."), **RES,
               "remote_url": _s("Remote replay server URL (backend=remote; "
                              "or env RENDERDOC_MCP_REMOTE)."),
               "window_id": _i("Live window id.")}),
         _live_ui, "full", read_only=False),
    Tool("replay_control", "Replay housekeeping: status (fatal error), clear_cache, "
         "reload_debug_info, file_changed.",
         _obj({**CAP, "action": {"type": "string",
                                 "enum": ["status", "clear_cache",
                                          "reload_debug_info", "file_changed"]}}),
         _op("replay_control"), read_only=False),
    Tool("search_api", "Search the running renderdoc module + ReplayController methods "
         "by name; always matches the installed RenderDoc version.",
         _obj({"query": _s("Substring, e.g. Descriptor, Debug, Counter."),
               "limit": _i("Max hits per list.")}),
         _op("search_api"), "expert"),
    Tool("eval_python", "EXPERT, gated: execute Python in the replay process with "
         "rd/controller/session in scope. Disabled unless server started with "
         "--enable-eval. Prefer structured tools.",
         _obj({**CAP, "code": _s("Python expression or statements; set result=...")},
              ["code"]), _op("eval"), "expert", read_only=False, destructive=True),
]

PROFILES = {"core": {"core"}, "full": {"core", "full"},
            "expert": {"core", "full", "expert"}}


def tools_for_profile(profile):
    allowed = PROFILES.get(profile, PROFILES["full"])
    return [t for t in TOOLS if t.profile in allowed]


def tool_by_name(name):
    for tool in TOOLS:
        if tool.name == name:
            return tool
    return None
