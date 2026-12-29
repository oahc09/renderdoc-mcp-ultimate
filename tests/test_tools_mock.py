import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from renderdoc_mcp_ultimate.backend_router import BackendRouter
from renderdoc_mcp_ultimate.tool_registry import tool_by_name, TOOLS
from renderdoc_mcp_ultimate.renderdoc_ops import OpError


def call(router, name, args=None):
    return tool_by_name(name).handler(router, args or {})


class MockEndToEndTest(unittest.TestCase):
    def setUp(self):
        self.router = BackendRouter(mock=True)
        self.opened = call(self.router, "open_capture", {"path": "synthetic.rdc"})
        self.cid = self.opened["capture_id"]

    def test_open_labels_synthetic(self):
        self.assertEqual(self.opened["evidence"], "synthetic")
        self.assertEqual(self.opened["backend"], "synthetic")

    def test_overview_passes_events(self):
        overview = call(self.router, "frame_overview", {"capture_id": self.cid})
        self.assertEqual(overview["counts"]["draws"], 5)
        passes = call(self.router, "list_passes", {"capture_id": self.cid})["passes"]
        self.assertEqual([p["name"] for p in passes],
                         ["ShadowPass", "GBufferPass", "LightingPass"])
        events = call(self.router, "list_events",
                      {"capture_id": self.cid, "kind": "draws"})["events"]
        self.assertTrue(all("Drawcall" in e["flags"] or "Dispatch" in e["flags"]
                            for e in events))

    def test_pipeline_pixel_debug(self):
        state = call(self.router, "pipeline_state",
                     {"capture_id": self.cid, "event_id": 30})
        self.assertIn("Pixel", state["shaders"])
        pixel = call(self.router, "pick_pixel",
                     {"capture_id": self.cid, "resource_id": "ResourceId::104",
                      "x": 1, "y": 2})
        self.assertEqual(pixel["value"]["floatValue"][0], 0.5)
        history = call(self.router, "pixel_history",
                       {"capture_id": self.cid, "x": 1, "y": 2})
        self.assertEqual(len(history["modifications"]), 1)
        trace = call(self.router, "debug_shader",
                     {"capture_id": self.cid, "kind": "pixel", "x": 1, "y": 2})
        self.assertEqual(trace["states_returned"], 2)

    def test_analyze_labels_heuristics(self):
        result = call(self.router, "analyze",
                      {"capture_id": self.cid,
                       "checks": ["performance", "vram", "draws", "mobile"]})
        labels = {f["evidence"] for f in result["findings"]}
        self.assertIn("heuristic", labels)
        self.assertIn("derived", labels)

    def test_diff_and_assert(self):
        other = call(self.router, "open_capture",
                     {"path": "synthetic2.rdc", "capture_id": "b"})
        diff = call(self.router, "diff_captures",
                    {"capture_id_a": self.cid, "capture_id_b": "b",
                     "mode": "summary"})
        self.assertEqual(diff["counts"]["delta"]["draws"], 0)
        verdict = call(self.router, "assert_check",
                       {"capture_id": self.cid, "assertions": [
                           {"kind": "count", "field": "draws", "op": "eq",
                            "expected": 5},
                           {"kind": "pixel", "id": "p", "x": 0, "y": 0,
                            "resource_id": "ResourceId::104",
                            "expected": [0.5, 0.25, 0.125, 1.0],
                            "tolerance": 0.001},
                           {"kind": "clean"}]})
        self.assertTrue(verdict["passed"], verdict)
        self.assertEqual(verdict["evidence"], "synthetic")

    def test_export_and_report_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle = os.path.join(tmp, "bundle.json")
            call(self.router, "export", {"capture_id": self.cid, "mode": "bundle",
                                         "output_path": bundle, "event_id": 30})
            with open(bundle) as fh:
                data = json.load(fh)
            self.assertIn("overview", data)
            report = os.path.join(tmp, "report.md")
            call(self.router, "generate_report",
                 {"capture_id": self.cid, "output_path": report})
            with open(report) as fh:
                self.assertIn("RenderDoc capture report", fh.read())

    def test_eval_gated_by_default(self):
        with self.assertRaises(OpError) as ctx:
            call(self.router, "eval_python", {"code": "1+1"})
        self.assertEqual(ctx.exception.code, "eval_disabled")

    def test_close_then_status(self):
        call(self.router, "close_capture", {"capture_id": self.cid})
        status = call(self.router, "capture_status", {})
        self.assertEqual(status["open_captures"], [])


class BreadMechanismsTest(unittest.TestCase):
    """frame_graph / cbuffer_edit / visualize_shader (renderdocBread)."""

    def setUp(self):
        self.router = BackendRouter(mock=True)
        self.cid = call(self.router, "open_capture",
                        {"path": "synthetic.rdc"})["capture_id"]

    def test_frame_graph_edges_and_mermaid(self):
        graph = call(self.router, "frame_graph", {"capture_id": self.cid})
        self.assertEqual(graph["evidence"], "derived")
        self.assertEqual([p["name"] for p in graph["passes"]],
                         ["ShadowPass", "GBufferPass", "LightingPass"])
        pairs = {(e["from_pass"], e["to_pass"]) for e in graph["edges"]}
        # Synthetic usage: written at event 30 (GBuffer), read at 50 (Lighting).
        self.assertIn(("GBufferPass", "LightingPass"), pairs)
        self.assertTrue(graph["mermaid"].startswith("flowchart LR"))
        self.assertIn("-->", graph["mermaid"])

    def test_cbuffer_edit_preview_diff(self):
        import base64 as b64
        import struct
        result = call(self.router, "cbuffer_edit", {
            "capture_id": self.cid, "mode": "preview", "slot": 0,
            "edits": [{"name": "exposure", "offset": 16, "type": "float",
                       "values": [2.5]},
                      {"offset": 32, "type": "float3",
                       "values": [1.0, 0.5, 0.25]}]})
        self.assertEqual(len(result["diff"]), 2)
        patched = b64.b64decode(result["patched_base64"])
        self.assertEqual(struct.unpack_from("<f", patched, 16)[0], 2.5)
        self.assertEqual(struct.unpack_from("<3f", patched, 32),
                         (1.0, 0.5, 0.25))
        with self.assertRaises(OpError):
            call(self.router, "cbuffer_edit", {
                "capture_id": self.cid, "mode": "preview",
                "edits": [{"offset": 9999, "type": "float", "values": [1.0]}]})

    def test_cbuffer_edit_apply_and_restore_synthetic(self):
        applied = call(self.router, "cbuffer_edit", {
            "capture_id": self.cid, "mode": "apply",
            "edits": [{"offset": 0, "type": "uint", "values": [7]}]})
        self.assertTrue(applied["applied"])
        restored = call(self.router, "cbuffer_edit", {
            "capture_id": self.cid, "mode": "restore",
            "resource_id": "ResourceId::202"})
        self.assertEqual(restored["restored"], "ResourceId::202")

    def test_visualize_shader_injection(self):
        result = call(self.router, "visualize_shader", {
            "capture_id": self.cid, "expression": "albedo"})
        self.assertFalse(result["applied"])
        self.assertIn("outColor = vec4(vec3(albedo), 1.0)",
                      result["injected_source"])
        hlsl = call(self.router, "visualize_shader", {
            "capture_id": self.cid, "expression": "normal * 0.5 + 0.5",
            "source": "float4 main() : SV_Target { return float4(c, 1); }"})
        self.assertIn("return float4(float3(normal * 0.5 + 0.5), 1.0)",
                      hlsl["injected_source"])
        unknown = call(self.router, "visualize_shader", {
            "capture_id": self.cid, "expression": "x",
            "source": "void main() { }"})
        self.assertIn("guidance", unknown)



class V12IterationTest(unittest.TestCase):
    """Named cbuffer edits, region_query, injection forms, pass assert."""

    def setUp(self):
        self.router = BackendRouter(mock=True)
        self.cid = call(self.router, "open_capture",
                        {"path": "synthetic.rdc"})["capture_id"]

    def test_cbuffer_edit_by_name(self):
        import base64 as b64
        import struct
        result = call(self.router, "cbuffer_edit", {
            "capture_id": self.cid, "mode": "preview", "slot": 0,
            "edits": [{"name": "exposure", "values": [2.5]},
                      {"name": "sunDir", "values": [0.0, 1.0, 0.0]}]})
        patched = b64.b64decode(result["patched_base64"])
        self.assertEqual(struct.unpack_from("<f", patched, 64)[0], 2.5)
        self.assertEqual(struct.unpack_from("<3f", patched, 80), (0.0, 1.0, 0.0))
        self.assertEqual([d["offset"] for d in result["diff"]], [64, 80])
        with self.assertRaises(OpError):
            call(self.router, "cbuffer_edit", {
                "capture_id": self.cid, "mode": "preview",
                "edits": [{"name": "nope", "values": [1.0]}]})

    def test_region_query_ranks_writers(self):
        result = call(self.router, "region_query", {
            "capture_id": self.cid, "x": 900, "y": 500,
            "width": 120, "height": 80, "grid": 3})
        self.assertEqual(result["evidence"], "derived")
        self.assertEqual(len(result["samples"]), 9)
        self.assertEqual(result["writers"][0]["event_id"], 30)
        self.assertEqual(result["writers"][0]["passed_samples"], 9)

    def test_visualize_declared_out_any_name(self):
        result = call(self.router, "visualize_shader", {
            "capture_id": self.cid, "expression": "roughness",
            "source": "#version 450\nlayout(location=0) out vec4 frag;\n"
                      "void main() { frag = vec4(1.0); }"})
        self.assertIn("frag = vec4(vec3(roughness), 1.0)",
                      result["injected_source"])
        self.assertEqual(result["pattern"], "declared_out")

    def test_visualize_hlsl_struct_field(self):
        result = call(self.router, "visualize_shader", {
            "capture_id": self.cid, "expression": "nDotL",
            "source": "struct PSOut { float4 color : SV_Target; };\n"
                      "PSOut main() { PSOut o; o.color = float4(c, 1); "
                      "return o; }"})
        self.assertIn("o.color = float4(float3(nDotL), 1.0)",
                      result["injected_source"])

    def test_frame_graph_intra_and_resource_detail(self):
        graph = call(self.router, "frame_graph", {
            "capture_id": self.cid, "detail": "resources"})
        self.assertIn("intra_pass", graph)
        self.assertIn("ResourceId", graph["mermaid"])

    def test_assert_pass_kind(self):
        result = call(self.router, "assert_check", {
            "capture_id": self.cid,
            "assertions": [{"kind": "pass", "name": "GBuffer", "min_draws": 2},
                           {"kind": "pass", "name": "Nope"}]})
        self.assertFalse(result["passed"])
        self.assertTrue(result["results"][0]["passed"])
        self.assertFalse(result["results"][1]["passed"])



class V13AbsorptionTest(unittest.TestCase):
    """dossier/worklist/probe/compare/investigation (GitHub exploration)."""

    def setUp(self):
        self.router = BackendRouter(mock=True)
        self.cid = call(self.router, "open_capture",
                        {"path": "synthetic.rdc"})["capture_id"]

    def test_event_dossier(self):
        dossier = call(self.router, "event_dossier",
                       {"capture_id": self.cid, "event_id": 30})
        self.assertEqual(dossier["pass"]["name"], "GBufferPass")
        self.assertIn("pipeline", dossier)
        self.assertIn("bindings", dossier)

    def test_analysis_worklist(self):
        result = call(self.router, "analysis_worklist",
                      {"capture_id": self.cid, "focus": "performance"})
        self.assertTrue(result["worklist"])
        kinds = {i["kind"] for i in result["worklist"]}
        self.assertIn("finding", kinds)
        self.assertIn("hot_draw", kinds)

    def test_probe_texture_regions(self):
        result = call(self.router, "probe_texture_regions", {
            "capture_id": self.cid, "width": 4, "height": 4,
            "channel_mode": "luma", "threshold": 0.1})
        self.assertEqual(result["total_hits"], 16)
        self.assertEqual(result["evidence"], "synthetic")
        clean = call(self.router, "probe_texture_regions", {
            "capture_id": self.cid, "width": 4, "height": 4,
            "channel_mode": "nan_inf"})
        self.assertEqual(clean["total_hits"], 0)

    def test_compare_events(self):
        result = call(self.router, "compare_events", {
            "capture_id": self.cid, "event_id_a": 30, "event_id_b": 30})
        self.assertEqual(result["total_diffs"], 0)

    def test_investigation_lifecycle(self):
        call(self.router, "investigation", {
            "action": "create", "investigation_id": "case1",
            "title": "black frame", "capture_id": self.cid})
        pinned = call(self.router, "investigation", {
            "action": "pin", "investigation_id": "case1",
            "tool": "region_query", "event_id": 30,
            "note": "GBuffer draw writes the black region"})
        self.assertEqual(pinned["pinned"], 1)
        summary = call(self.router, "investigation", {
            "action": "summary", "investigation_id": "case1"})
        self.assertEqual(summary["evidence_count"], 1)
        self.assertEqual(summary["entries"][0]["note"], "GBuffer draw writes the black region")
        self.assertEqual(summary["evidence"], "derived")
        self.assertIn("case1", call(self.router, "investigation", {"action": "list"})["investigations"])
        self.assertEqual(summary["title"], "black frame")
        call(self.router, "investigation",
             {"action": "close", "investigation_id": "case1"})
        with self.assertRaises(OpError):
            call(self.router, "investigation",
                 {"action": "summary", "investigation_id": "case1"})



class V14IterationTest(unittest.TestCase):
    """capture_context sidecar, path URIs, readonly gate, dossier budget."""

    def setUp(self):
        self.router = BackendRouter(mock=True)
        self.cid = call(self.router, "open_capture",
                        {"path": "synthetic.rdc"})["capture_id"]
        self.tmp = tempfile.mkdtemp()
        os.environ["RENDERDOC_MCP_REGISTRY"] = self.tmp

    def tearDown(self):
        os.environ.pop("RENDERDOC_MCP_REGISTRY", None)
        os.environ.pop("RENDERDOC_MCP_READONLY", None)

    def test_capture_context_alias_and_note_persist(self):
        call(self.router, "capture_context", {
            "path": "synthetic.rdc", "action": "set_alias",
            "alias": "hero_albedo", "target": "ResourceId::103"})
        call(self.router, "capture_context", {
            "path": "synthetic.rdc", "action": "note",
            "note": "uncompressed 64MiB", "event_id": 30})
        got = call(self.router, "capture_context",
                   {"path": "synthetic.rdc", "action": "get"})
        self.assertEqual(got["aliases"]["hero_albedo"], "ResourceId::103")
        self.assertEqual(len(got["notes"]), 1)
        self.assertTrue(os.path.isfile(got["sidecar"]))

    def test_path_addressed_resources(self):
        from renderdoc_mcp_ultimate.mcp_protocol import McpProtocol
        proto = McpProtocol(self.router, "full")
        for uri in ("renderdoc://capture/%s/passes" % self.cid,
                    "renderdoc://capture/%s/graph" % self.cid,
                    "renderdoc://capture/%s/draws/30/pipeline" % self.cid,
                    "renderdoc://capture/%s/draws/30/dossier" % self.cid):
            resp = proto.handle({"jsonrpc": "2.0", "id": 1,
                                 "method": "resources/read",
                                 "params": {"uri": uri}})
            self.assertIn("result", resp, uri)
            self.assertIn("contents", resp["result"])

    def test_readonly_mode_blocks_writes(self):
        from renderdoc_mcp_ultimate.mcp_protocol import McpProtocol
        os.environ["RENDERDOC_MCP_READONLY"] = "1"
        proto = McpProtocol(self.router, "full")
        resp = proto.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                             "params": {"name": "capture_context",
                                        "arguments": {"action": "clear"}}})
        self.assertTrue(resp["result"]["isError"])
        ok = proto.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                           "params": {"name": "frame_overview",
                                      "arguments": {"capture_id": self.cid}}})
        self.assertFalse(ok["result"].get("isError", False))

    def test_readonly_allows_inline_results_only(self):
        with patch.dict(os.environ, RENDERDOC_MCP_READONLY="1"), tempfile.TemporaryDirectory() as tmp:
            for name, key in (("generate_report", "output_path"), ("read_texture", "save_path"),
                              ("profile_report", "output")):
                self.assertFalse(tool_by_name(name).read_only)
                args = {"capture_id": self.cid, "resource_id": "104"}
                self.assertTrue(call(self.router, name, args))
                with self.assertRaises(OpError) as err:
                    call(self.router, name, dict(args, **{key: os.path.join(tmp, "out")}))
                self.assertEqual(err.exception.code, "read_only_mode")
            with self.assertRaises(OpError) as err:
                call(self.router, "replay_control", {"action": "clear_cache"})
            self.assertEqual(err.exception.code, "read_only_mode")
            self.assertFalse(os.listdir(tmp))

    def test_dossier_budget_truncates_bindings(self):
        dossier = call(self.router, "event_dossier", {
            "capture_id": self.cid, "event_id": 30, "max_chars": 10})
        self.assertTrue(dossier["bindings"]["truncated"])



class V15IterationTest(unittest.TestCase):
    """trace_bad_pixel + shader_debug_session composites."""

    def setUp(self):
        self.router = BackendRouter(mock=True)
        self.cid = call(self.router, "open_capture",
                        {"path": "synthetic.rdc"})["capture_id"]

    def test_trace_bad_pixel_finds_writer_and_dossier(self):
        result = call(self.router, "trace_bad_pixel",
                      {"capture_id": self.cid, "x": 10, "y": 10})
        self.assertEqual(result["last_writer_event"], 30)
        self.assertIn("dossier", result)
        self.assertIn("probe_nan_inf", result)
        self.assertTrue(result["next_steps"])

    def test_failed_fragment_and_nonfinite_pixel(self):
        history = {"modifications": [{"eventId": 30, "passed": True},
                                     {"eventId": 31, "passed": False}]}
        sample = {"pixels": [[{"floatValue": ["NaN", 0, 0, 1]}]], "evidence": "synthetic"}
        args = {"capture_id": self.cid, "x": 1, "y": 1}
        with patch.object(self.router._mock, "op_pixel_history", return_value=history), \
                patch.object(self.router._mock, "op_sample_region", return_value=sample):
            trace = call(self.router, "trace_bad_pixel", args)
            region = call(self.router, "region_query", args)
        self.assertEqual(trace["last_writer_event"], 30)
        self.assertEqual([w["event_id"] for w in region["writers"]], [30])
        self.assertEqual(trace["probe_nan_inf"]["total_hits"], 1)
        self.assertEqual(trace["probe_local_outlier"]["channel_mode"], "local_outlier")
        self.assertIn("NaN/Inf", trace["next_steps"][-1])
        json.dumps(trace, allow_nan=False)

    def test_debug_ids_survive_out_of_order_close(self):
        def start():
            return call(self.router, "shader_debug_session",
                        {"event_id": 30, "x": 1, "y": 1})["session_id"]
        first, second = start(), start()
        call(self.router, "shader_debug_session", {"action": "close", "session_id": first})
        self.assertNotEqual(start(), second)

    def test_shader_debug_session_steps(self):
        started = call(self.router, "shader_debug_session", {
            "capture_id": self.cid, "event_id": 30, "x": 1, "y": 1})
        self.assertEqual(started["states"], 2)
        sid = started["session_id"]
        stepped = call(self.router, "shader_debug_session",
                       {"action": "step", "session_id": sid})
        self.assertEqual(stepped["cursor"], 1)
        self.assertTrue(stepped["at_end"])
        back = call(self.router, "shader_debug_session",
                    {"action": "back", "session_id": sid})
        self.assertEqual(back["cursor"], 0)
        closed = call(self.router, "shader_debug_session",
                      {"action": "close", "session_id": sid})
        self.assertTrue(closed["closed"])



class RemoteAndProfileTest(unittest.TestCase):
    """Split-client remote backend over loopback HTTP + profile report."""

    def test_remote_auth_is_bound_to_configured_endpoint(self):
        from renderdoc_mcp_ultimate.backends.remote import RemoteBackend
        url = "http://127.0.0.1:9000/mcp"
        with patch.dict(os.environ, RENDERDOC_MCP_TOKEN="local",
                        RENDERDOC_MCP_REMOTE="", RENDERDOC_MCP_REMOTE_TOKEN="outgoing"):
            self.assertIsNone(RemoteBackend(url).token)
            with self.assertRaises(OpError):
                RemoteBackend("https://unconfigured.invalid/mcp")
            os.environ["RENDERDOC_MCP_REMOTE"] = url
            self.assertEqual(RemoteBackend().token, "outgoing")
            with self.assertRaises(OpError):
                RemoteBackend(url + "/other")

    def test_remote_backend_round_trip(self):
        import threading
        from http.server import ThreadingHTTPServer
        from renderdoc_mcp_ultimate import transports
        server_router = BackendRouter(mock=True)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), transports._Handler)
        httpd.router = server_router
        httpd.profile = "full"
        httpd.token = "outgoing"
        httpd.debug = False
        httpd.sessions = {}
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            url = "http://127.0.0.1:%d/mcp" % httpd.server_address[1]
            env = patch.dict(os.environ, RENDERDOC_MCP_REMOTE=url,
                             RENDERDOC_MCP_REMOTE_TOKEN="outgoing", RENDERDOC_MCP_TOKEN="local")
            env.start()
            self.addCleanup(env.stop)
            router = BackendRouter()
            opened = call(router, "open_capture",
                          {"path": "synthetic.rdc", "backend": "remote",
                           "remote_url": url})
            cid = opened["capture_id"]
            overview = call(router, "frame_overview", {"capture_id": cid})
            self.assertIn("api", overview)
            for name in ("get_bindings", "disassemble_shader", "cbuffer_contents",
                         "sample_texture_region", "post_vs_data", "mesh_info"):
                result = call(router, name, {"capture_id": cid, "event_id": 30})
                self.assertEqual(result["evidence"], "synthetic", name)
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_profile_report_rows_and_csv(self):
        router = BackendRouter(mock=True)
        cid = call(router, "open_capture",
                   {"path": "synthetic.rdc"})["capture_id"]
        report = call(router, "profile_report", {"capture_id": cid})
        self.assertTrue(report["rows"])
        self.assertIn("share_pct", report["rows"][0])
        self.assertEqual(report["rows"][0]["draws"], 2)
        self.assertEqual(report["evidence"], "synthetic")
        self.assertEqual(report["total_ms"], 3.3)
        pages = [{"timings": [{"event_id": 11, "duration": 0.001}],
                  "page": {"offset": 0, "returned": 1, "has_more": True}},
                 {"timings": [{"event_id": 30, "duration": 0.002}]}]
        with patch.object(router._mock, "op_action_timings", side_effect=pages):
            self.assertEqual(call(router, "profile_report")["total_ms"], 3.0)



class RegistryTest(unittest.TestCase):
    def test_tool_names_unique_and_schemas_valid(self):
        names = [t.name for t in TOOLS]
        self.assertEqual(len(names), len(set(names)))
        for tool in TOOLS:
            self.assertEqual(tool.schema["type"], "object")
            self.assertTrue(tool.description)
            mcp = tool.to_mcp()
            self.assertIn("readOnlyHint", mcp["annotations"])

    def test_no_renderdoc_doctor_degrades(self):
        router = BackendRouter()
        doctor = call(router, "doctor", {})
        self.assertIn("checks", doctor)
        # Without RenderDoc, headless open must fail with a clear code, not crash.
        with tempfile.NamedTemporaryFile(suffix=".rdc", delete=False) as fh:
            fh.write(b"not a capture")
            path = fh.name
        try:
            with self.assertRaises(OpError):
                router.call("open_capture", {"path": path})
        finally:
            os.unlink(path)
            router.close()


    def test_visualize_shader_apply_honest_on_synthetic(self):
        # The synthetic backend answers encodings for every shader_edit mode;
        # visualize_shader must not claim a hot-replace that did not happen.
        # mock=True keeps the test hermetic even when a live bridge runs here.
        router = BackendRouter(mock=True)
        try:
            cid = call(router, "open_capture", {})["capture_id"]
            out = call(router, "visualize_shader", {
                "capture_id": cid, "event_id": 10, "expression": "albedo",
                "apply": True})
            self.assertTrue(out["injected_source"])
            self.assertFalse(out["applied"])
            self.assertIn("no replacement", out["note"])
        finally:
            router.close()


if __name__ == "__main__":
    unittest.main()
