import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request
import urllib.error
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from renderdoc_mcp_ultimate.cli import install_extension, _client_config
from renderdoc_mcp_ultimate.backend_router import BackendRouter
from renderdoc_mcp_ultimate.jsonable import to_jsonable
from renderdoc_mcp_ultimate.transports import _Handler


class JsonableTest(unittest.TestCase):
    def test_caps_and_special_values(self):
        self.assertEqual(to_jsonable(float("nan")), "NaN")
        big = to_jsonable(b"x" * 1000000)
        self.assertTrue(big["truncated"])
        long_text = to_jsonable("a" * 50000)
        self.assertTrue(long_text["truncated"])
        many = to_jsonable(list(range(1000)))
        self.assertTrue(many["truncated"])
        self.assertEqual(many["total"], 1000)

    def test_struct_like(self):
        class Fake:
            width = 1920
            height = 1080
        self.assertEqual(to_jsonable(Fake()), {"width": 1920, "height": 1080})


class HttpTest(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.server.router = BackendRouter(mock=True)
        self.server.profile = "core"
        self.server.token = None
        self.server.debug = False
        self.server.sessions = {}
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = "http://127.0.0.1:%d/mcp" % self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def post(self, payload, headers=None):
        req = urllib.request.Request(
            self.url, data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", **(headers or {})})
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, dict(resp.headers), json.loads(resp.read() or b"{}")

    def test_legacy_initialize_gets_session(self):
        status, headers, body = self.post(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                        "clientInfo": {"name": "t", "version": "1"}}})
        self.assertEqual(status, 200)
        self.assertIn("Mcp-Session-Id", headers)
        self.assertEqual(body["result"]["protocolVersion"], "2025-11-25")

    def test_modern_discover_and_header_mismatch(self):
        payload = {"jsonrpc": "2.0", "id": 1, "method": "server/discover",
                   "params": {"_meta": {
                       "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                       "io.modelcontextprotocol/clientCapabilities": {}}}}
        status, _, body = self.post(payload, {
            "MCP-McpProtocol-Version": "2026-07-28", "Mcp-Method": "server/discover"})
        self.assertEqual(body["result"]["resultType"], "complete")
        _, _, body = self.post(payload, {"MCP-McpProtocol-Version": "2025-11-25"})
        self.assertEqual(body["error"]["code"], -32020)

    def test_token_auth(self):
        self.server.token = "secret"
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.post({"jsonrpc": "2.0", "id": 1, "method": "ping"})
        ctx.exception.close()
        self.assertEqual(ctx.exception.code, 401)
        status, _, _ = self.post({"jsonrpc": "2.0", "id": 1, "method": "ping"},
                                 {"Authorization": "Bearer secret"})
        self.assertEqual(status, 200)


class CliTest(unittest.TestCase):
    def test_print_config_generic_and_codex(self):
        class Args:
            profile = "full"
            mock = False
            client = "generic"
        config = json.loads(_client_config(Args()))
        self.assertIn("renderdoc", config["mcpServers"])
        Args.client = "codex"
        self.assertIn("[mcp_servers.renderdoc]", _client_config(Args()))

    def test_extension_copies_do_not_drift(self):
        root = os.path.join(os.path.dirname(__file__), "..")
        for name in ("__init__.py", "extension.json"):
            with open(os.path.join(root, "extension",
                                   "renderdoc_mcp_ultimate_bridge", name), "rb") as fh:
                top = fh.read()
            with open(os.path.join(root, "src", "renderdoc_mcp_ultimate",
                                   "extension", "renderdoc_mcp_ultimate_bridge",
                                   name), "rb") as fh:
                packaged = fh.read()
            self.assertEqual(top, packaged, name)

    def test_install_extension_copies_shared_modules(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = install_extension(tmp)
            for name in ("__init__.py", "extension.json", "renderdoc_ops.py", "jsonable.py"):
                self.assertTrue(os.path.isfile(os.path.join(dest, name)), name)


class BridgePortTest(unittest.TestCase):
    def test_second_bridge_skips_occupied_port(self):
        # Windows SO_REUSEADDR lets a second process bind a port already in
        # LISTEN state; two bridges would then claim the same port and
        # clients would reach the wrong window. The port scan must skip it.
        import importlib.util
        import socket
        # The repo extension dir carries only __init__.py + manifest; the
        # installer copies renderdoc_ops/jsonable next to it, so load from
        # a fresh install like qrenderdoc would.
        with tempfile.TemporaryDirectory() as tmp:
            dest = install_extension(tmp)
            path = os.path.join(dest, "__init__.py")
            spec = importlib.util.spec_from_file_location("rd_bridge_ext", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            blocker.bind(("127.0.0.1", 19876))
        except OSError:
            blocker.close()
            self.skipTest("port 19876 already busy")
        blocker.listen(1)
        holder = {"port": None, "ready": threading.Event()}
        threading.Thread(target=mod._serve_tcp, args=(holder,),
                         daemon=True).start()
        try:
            self.assertTrue(holder["ready"].wait(5))
            self.assertIsNotNone(holder["port"])
            self.assertNotEqual(holder["port"], 19876)
        finally:
            blocker.close()


if __name__ == "__main__":
    unittest.main()
