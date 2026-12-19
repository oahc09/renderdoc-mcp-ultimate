import json
import os
import sys
import tempfile
import unittest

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


if __name__ == "__main__":
    unittest.main()
