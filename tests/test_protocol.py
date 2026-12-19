import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from renderdoc_mcp_ultimate.mcp_protocol import McpProtocol, META_PROTOCOL
from renderdoc_mcp_ultimate.backend_router import BackendRouter


def modern(method, params=None, req_id=1):
    params = dict(params or {})
    meta = dict(params.get("_meta") or {})
    meta[META_PROTOCOL] = "2026-07-28"
    meta["io.modelcontextprotocol/clientCapabilities"] = {}
    params["_meta"] = meta
    return {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}


class LegacyTest(unittest.TestCase):
    def setUp(self):
        self.proto = McpProtocol(BackendRouter(mock=True), "full")

    def test_initialize_negotiates_legacy(self):
        resp = self.proto.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                  "params": {"protocolVersion": "2025-06-18",
                                             "capabilities": {},
                                             "clientInfo": {"name": "t", "version": "1"}}})
        self.assertEqual(resp["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(resp["result"]["serverInfo"]["name"], "renderdoc-mcp-ultimate")

    def test_initialize_counter_offers_for_modern(self):
        resp = self.proto.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                  "params": {"protocolVersion": "2026-07-28",
                                             "capabilities": {},
                                             "clientInfo": {"name": "t", "version": "1"}}})
        self.assertEqual(resp["result"]["protocolVersion"], "2025-11-25")

    def test_old_legacy_omits_structured_content(self):
        self.proto.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                           "params": {"protocolVersion": "2024-11-05",
                                      "capabilities": {},
                                      "clientInfo": {"name": "t", "version": "1"}}})
        resp = self.proto.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                  "params": {"name": "doctor", "arguments": {}}})
        self.assertNotIn("structuredContent", resp["result"])
        self.assertFalse(resp["result"]["isError"])

    def test_notification_no_response(self):
        self.assertIsNone(self.proto.handle(
            {"jsonrpc": "2.0", "method": "notifications/initialized"}))


class ModernTest(unittest.TestCase):
    def setUp(self):
        self.proto = McpProtocol(BackendRouter(mock=True), "full")

    def test_discover(self):
        resp = self.proto.handle(modern("server/discover"))
        result = resp["result"]
        self.assertIn("2026-07-28", result["supportedVersions"])
        self.assertIn("2025-11-25", result["supportedVersions"])
        self.assertEqual(result["resultType"], "complete")
        self.assertIn("ttlMs", result)
        self.assertIn("io.modelcontextprotocol/serverInfo", result["_meta"])

    def test_stateless_tool_call_no_handshake(self):
        resp = self.proto.handle(modern("tools/call",
                                        {"name": "open_capture",
                                         "arguments": {"path": "synthetic.rdc"}}))
        self.assertFalse(resp["result"]["isError"])
        self.assertEqual(resp["result"]["structuredContent"]["evidence"], "synthetic")

    def test_unsupported_version_error(self):
        msg = modern("tools/list")
        msg["params"]["_meta"][META_PROTOCOL] = "2099-01-01"
        resp = self.proto.handle(msg)
        self.assertEqual(resp["error"]["code"], -32022)
        self.assertIn("2026-07-28", resp["error"]["data"]["supported"])

    def test_tools_list_cacheable(self):
        resp = self.proto.handle(modern("tools/list"))
        self.assertEqual(resp["result"]["cacheScope"], "private")
        names = [t["name"] for t in resp["result"]["tools"]]
        self.assertIn("frame_overview", names)
        self.assertNotIn("eval_python", names)  # full profile excludes expert


class ProfileTest(unittest.TestCase):
    def test_core_is_smaller_than_full(self):
        core = McpProtocol(BackendRouter(mock=True), "core").handle(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
        full = McpProtocol(BackendRouter(mock=True), "full").handle(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
        self.assertLess(len(core), len(full))
        self.assertEqual(len(core), 28)

    def test_tool_outside_profile_is_tool_error(self):
        proto = McpProtocol(BackendRouter(mock=True), "core")
        resp = proto.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                             "params": {"name": "eval_python",
                                        "arguments": {"code": "1"}}})
        self.assertTrue(resp["result"]["isError"])

    def test_unknown_tool_is_tool_error(self):
        proto = McpProtocol(BackendRouter(mock=True), "full")
        resp = proto.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                             "params": {"name": "nope", "arguments": {}}})
        self.assertTrue(resp["result"]["isError"])


class ResourcesPromptsTest(unittest.TestCase):
    def setUp(self):
        self.proto = McpProtocol(BackendRouter(mock=True), "full")

    def test_resources_and_read(self):
        listed = self.proto.handle({"jsonrpc": "2.0", "id": 1,
                                    "method": "resources/list"})["result"]["resources"]
        self.assertTrue(any(r["uri"] == "renderdoc://doctor" for r in listed))
        read = self.proto.handle({"jsonrpc": "2.0", "id": 2, "method": "resources/read",
                                  "params": {"uri": "renderdoc://tools"}})
        self.assertIn("contents", read["result"])

    def test_prompts(self):
        listed = self.proto.handle({"jsonrpc": "2.0", "id": 1,
                                    "method": "prompts/list"})["result"]["prompts"]
        self.assertGreaterEqual(len(listed), 5)
        got = self.proto.handle({"jsonrpc": "2.0", "id": 2, "method": "prompts/get",
                                 "params": {"name": "why_pixel_wrong",
                                            "arguments": {"x": 10, "y": 20}}})
        text = got["result"]["messages"][0]["content"]["text"]
        self.assertIn("10", text)


if __name__ == "__main__":
    unittest.main()
