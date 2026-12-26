"""Derived diagnostics, capture diff, assertions and reports.

Everything here consumes op results (measured data) and labels its output
derived/estimated/heuristic with the inputs used. Heuristics never present
as measurements.
"""
import html
import json


def analyze(overview, events, checks=None):
    checks = checks or ["performance", "vram", "draws", "mobile"]
    findings = []
    counts = overview.get("counts") or {}
    memory = overview.get("memory") or {}
    passes = overview.get("passes") or []
    draws = [e for e in events if "Drawcall" in (e.get("flags") or [])
             or "Dispatch" in (e.get("flags") or [])]

    if "performance" in checks:
        total_tri = sum(p.get("triangles_estimate") or 0 for p in passes)
        findings.append({
            "check": "performance", "evidence": "derived",
            "summary": "%d draws/dispatches, ~%d triangles across %d passes"
                       % (counts.get("draws", len(draws)), total_tri, len(passes)),
            "inputs": {"draws": counts.get("draws"), "passes": len(passes)},
        })
        for p in sorted(passes, key=lambda p: -(p.get("triangles_estimate") or 0))[:3]:
            findings.append({
                "check": "pass_cost", "evidence": "estimated",
                "summary": "Pass %s: %d draws, ~%d triangles"
                           % (p.get("name"), p.get("draws", 0),
                              p.get("triangles_estimate", 0)),
                "inputs": {"pass": p.get("name")},
                "hint": "Use action_timings (EventGPUDuration) for measured GPU time.",
            })
    if "draws" in checks:
        small = [d for d in draws if 0 < (d.get("num_indices") or 0) < 300]
        if small:
            findings.append({
                "check": "small_draws", "evidence": "heuristic",
                "summary": "%d draws under 100 triangles; batching/instancing candidates"
                           % len(small),
                "inputs": {"threshold_indices": 300},
                "examples": [d.get("event_id") for d in small[:10]],
            })
        instanced = [d for d in draws if (d.get("num_instances") or 1) > 1]
        findings.append({
            "check": "instancing", "evidence": "derived",
            "summary": "%d of %d draws are instanced" % (len(instanced), len(draws)),
            "inputs": {},
        })
    if "vram" in checks:
        tex_bytes = memory.get("texture_bytes") or 0
        buf_bytes = memory.get("buffer_bytes") or 0
        findings.append({
            "check": "vram", "evidence": "derived",
            "summary": "Textures %.1f MiB, buffers %.1f MiB (alive in capture)"
                       % (tex_bytes / 1048576.0, buf_bytes / 1048576.0),
            "inputs": {"texture_bytes": tex_bytes, "buffer_bytes": buf_bytes},
        })
        for tex in memory.get("largest_textures") or []:
            fmt = str(tex.get("format") or "")
            if (tex.get("bytes") or 0) >= 16 * 1048576 and "BC" not in fmt \
                    and "ASTC" not in fmt and "ETC" not in fmt:
                findings.append({
                    "check": "uncompressed_texture", "evidence": "heuristic",
                    "summary": "%s is %.1f MiB uncompressed (%s); consider BC7/ASTC"
                               % (tex.get("name") or tex.get("resource_id"),
                                  tex["bytes"] / 1048576.0, fmt),
                    "inputs": {"resource_id": tex.get("resource_id"), "format": fmt},
                })
    if "mobile" in checks:
        api = overview.get("api") or {}
        vendor = str(api.get("vendor") or "")
        findings.append({
            "check": "mobile_risks", "evidence": "heuristic",
            "summary": "Tile-based GPU checklist for vendor %s: avoid mid-pass RT "
                       "readback, prefer load/store ops that keep tiles on-chip, "
                       "watch bandwidth of full-screen passes (%d passes)"
                       % (vendor or "unknown", len(passes)),
            "inputs": {"vendor": vendor, "passes": len(passes)},
            "hint": "Confirm with counters (bandwidth) on the target device; "
                    "desktop replay does not reproduce tile behaviour.",
        })
    if "state_changes" in checks:
        findings.append({
            "check": "state_changes", "evidence": "estimated",
            "summary": "Marker regions: %d; sort draws by pipeline/material within "
                       "passes to cut state changes (exact count needs pipeline "
                       "objects per draw via pipeline_state sampling)"
                       % len(passes),
            "inputs": {"passes": len(passes)},
        })
    return {"findings": findings, "checks_run": checks,
            "evidence": "derived",
            "note": "Findings labelled heuristic/estimated are starting points; "
                    "verify with counters, timings and pixel tools."}


def diff_overviews(a, b):
    def counts(o):
        return o.get("counts") or {}
    def passes(o):
        return {p.get("name"): p for p in o.get("passes") or []}
    pa, pb = passes(a), passes(b)
    pass_diff = []
    for name in sorted(set(pa) | set(pb)):
        if name not in pa:
            pass_diff.append({"pass": name, "change": "added"})
        elif name not in pb:
            pass_diff.append({"pass": name, "change": "removed"})
        else:
            delta = {}
            for key in ("draws", "triangles_estimate"):
                if pa[name].get(key) != pb[name].get(key):
                    delta[key] = {"a": pa[name].get(key), "b": pb[name].get(key)}
            if delta:
                pass_diff.append({"pass": name, "change": "modified", "delta": delta})
    return {
        "counts": {"a": counts(a), "b": counts(b),
                   "delta": {k: (counts(b).get(k) or 0) - (counts(a).get(k) or 0)
                             for k in set(counts(a)) | set(counts(b))}},
        "memory_bytes": {
            "a": (a.get("memory") or {}).get("texture_bytes"),
            "b": (b.get("memory") or {}).get("texture_bytes")},
        "pass_diff": pass_diff,
        "evidence": "derived",
        "alignment": "passes aligned by marker name; draws by marker path + order",
    }


def diff_events(events_a, events_b):
    def key(e):
        return (tuple(e.get("marker_path") or []), e.get("name"))
    map_a, map_b = {}, {}
    for e in events_a:
        map_a.setdefault(key(e), []).append(e)
    for e in events_b:
        map_b.setdefault(key(e), []).append(e)
    added, removed, modified = [], [], []
    for k in sorted(set(map_a) | set(map_b), key=str):
        la, lb = map_a.get(k, []), map_b.get(k, [])
        for i in range(max(len(la), len(lb))):
            if i >= len(la):
                added.append(lb[i])
            elif i >= len(lb):
                removed.append(la[i])
            elif la[i].get("num_indices") != lb[i].get("num_indices") or \
                    la[i].get("num_instances") != lb[i].get("num_instances"):
                modified.append({"name": k[1], "marker_path": list(k[0]),
                                 "a": {"event_id": la[i].get("event_id"),
                                       "num_indices": la[i].get("num_indices"),
                                       "num_instances": la[i].get("num_instances")},
                                 "b": {"event_id": lb[i].get("event_id"),
                                       "num_indices": lb[i].get("num_indices"),
                                       "num_instances": lb[i].get("num_instances")}})
    return {"added": added[:100], "removed": removed[:100],
            "modified": modified[:100],
            "totals": {"added": len(added), "removed": len(removed),
                       "modified": len(modified)},
            "evidence": "derived"}


def run_assertions(spec, context):
    """spec: list of {kind, ...}; context: measured values gathered by caller."""
    results = []
    for item in spec or []:
        kind = item.get("kind")
        if kind == "count":
            actual = (context.get("counts") or {}).get(item.get("field"))
            expected = item.get("expected")
            op = item.get("op") or "eq"
            passed = _compare(actual, expected, op)
            results.append({"kind": kind, "field": item.get("field"), "op": op,
                            "expected": expected, "actual": actual, "passed": passed})
        elif kind == "pixel":
            actual = context.get("pixels", {}).get(item.get("id"))
            expected = item.get("expected") or []
            tol = float(item.get("tolerance") or 0.01)
            passed = actual is not None and len(actual) == len(expected) and \
                all(abs(float(a) - float(e)) <= tol for a, e in zip(actual, expected))
            results.append({"kind": kind, "id": item.get("id"), "expected": expected,
                            "actual": actual, "tolerance": tol, "passed": bool(passed)})
        elif kind == "clean":
            messages = context.get("debug_messages") or []
            errors = [m for m in messages
                      if "error" in json.dumps(m).lower()]
            results.append({"kind": kind, "errors": len(errors),
                            "passed": len(errors) == 0})
        elif kind == "state":
            actual = context.get("state", {}).get(item.get("path"))
            results.append({"kind": kind, "path": item.get("path"),
                            "expected": item.get("expected"), "actual": actual,
                            "passed": actual == item.get("expected")})
        elif kind == "pass":
            passes = context.get("passes") or []
            match = [p for p in passes
                     if str(item.get("name") or "").lower()
                     in str(p.get("name") or "").lower()]
            passed = bool(match)
            if passed and item.get("min_draws") is not None:
                passed = match[0].get("draws", 0) >= int(item["min_draws"])
            if passed and item.get("max_draws") is not None:
                passed = match[0].get("draws", 0) <= int(item["max_draws"])
            results.append({"kind": kind, "name": item.get("name"),
                            "found": [p.get("name") for p in match],
                            "draws": match[0].get("draws") if match else None,
                            "passed": passed})
        else:
            results.append({"kind": kind, "passed": False,
                            "error": "unknown assertion kind"})
    return {"passed": all(r.get("passed") for r in results),
            "results": results, "evidence": "measured"}


def _compare(actual, expected, op):
    if actual is None or expected is None:
        return False
    return {"eq": actual == expected, "ne": actual != expected,
            "lt": actual < expected, "le": actual <= expected,
            "gt": actual > expected, "ge": actual >= expected}.get(op, False)


def render_report(overview, analysis, fmt="markdown"):
    if fmt == "html":
        return _report_html(overview, analysis)
    lines = ["# RenderDoc capture report", "",
             "- Capture: `%s`" % overview.get("path"),
             "- API: %s" % json.dumps(overview.get("api") or {}),
             "- Counts: %s" % json.dumps(overview.get("counts") or {}),
             "- Evidence: %s" % overview.get("evidence"), "",
             "## Passes", ""]
    for p in overview.get("passes") or []:
        lines.append("- **%s** events %s–%s, %d draws, ~%d triangles"
                     % (p.get("name"), p.get("first_event"), p.get("last_event"),
                        p.get("draws", 0), p.get("triangles_estimate", 0)))
    lines += ["", "## Findings", ""]
    for f in (analysis or {}).get("findings") or []:
        lines.append("- [%s/%s] %s" % (f.get("check"), f.get("evidence"),
                                       f.get("summary")))
        if f.get("hint"):
            lines.append("  - %s" % f["hint"])
    lines += ["", "_Generated by renderdoc-mcp-ultimate. Heuristic findings "
              "must be verified with measured counters/timings._"]
    return "\n".join(lines) + "\n"


def _report_html(overview, analysis):
    md = render_report(overview, analysis, "markdown")
    body = html.escape(md)
    return ("<!doctype html><html><head><meta charset='utf-8'>"
            "<title>RenderDoc capture report</title>"
            "<style>body{font-family:system-ui;margin:2rem;max-width:60rem}"
            "pre{white-space:pre-wrap}</style></head><body><pre>%s</pre>"
            "</body></html>") % body
