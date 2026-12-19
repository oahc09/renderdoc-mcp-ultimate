"""Transports: stdio NDJSON and Streamable HTTP (legacy + modern eras)."""
import json
import sys
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from .mcp_protocol import McpProtocol, META_PROTOCOL


def serve_stdio(router, profile="core", stdin=None, stdout=None):
    protocol = McpProtocol(router, profile)
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except Exception:
            response = {"jsonrpc": "2.0", "id": None,
                        "error": {"code": -32700, "message": "Parse error"}}
            stdout.write(json.dumps(response) + "\n")
            stdout.flush()
            continue
        # Legacy batching (2025-03-26 only): accept arrays, answer each.
        messages = message if isinstance(message, list) else [message]
        for msg in messages:
            response = protocol.handle(msg)
            if response is not None:
                try:
                    stdout.write(json.dumps(response, default=str) + "\n")
                    stdout.flush()
                except BrokenPipeError:
                    return


class _Handler(BaseHTTPRequestHandler):
    server_version = "renderdoc-mcp-ultimate/1.0"
    protocol_version = "HTTP/1.1"

    # -- plumbing ---------------------------------------------------------
    def log_message(self, fmt, *args):  # keep stderr clean unless debug
        if getattr(self.server, "debug", False):
            sys.stderr.write("[http] " + (fmt % args) + "\n")

    def _send_json(self, status, payload, extra_headers=None):
        body = json.dumps(payload, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _check_origin_and_auth(self):
        origin = self.headers.get("Origin")
        if origin:
            host = urlparse(origin).hostname or ""
            if host not in ("localhost", "127.0.0.1", "::1"):
                self._send_json(403, {"error": "Origin not allowed"})
                return False
        token = getattr(self.server, "token", None)
        if token:
            auth = self.headers.get("Authorization") or ""
            supplied = auth[7:] if auth.lower().startswith("bearer ") else \
                self.headers.get("X-MCP-Token") or ""
            if supplied != token:
                self._send_json(401, {"error": "Unauthorized"})
                return False
        return True

    # -- verbs --------------------------------------------------------------
    def do_POST(self):
        if urlparse(self.path).path not in ("/mcp", "/"):
            return self._send_json(404, {"error": "POST to /mcp"})
        if not self._check_origin_and_auth():
            return
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            message = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            return self._send_json(400, {"jsonrpc": "2.0", "id": None,
                                         "error": {"code": -32700,
                                                   "message": "Parse error"}})
        messages = message if isinstance(message, list) else [message]
        responses = []
        session_id = self.headers.get("Mcp-Session-Id")
        for msg in messages:
            protocol, new_session = self._protocol_for(msg, session_id)
            if new_session:
                session_id = new_session
            header_error = self._validate_modern_headers(msg)
            if header_error is not None:
                responses.append(header_error)
                continue
            response = protocol.handle(msg)
            if response is not None:
                responses.append(response)
        headers = {}
        if session_id:
            headers["Mcp-Session-Id"] = session_id
        if not responses:
            self.send_response(202)
            self.send_header("Content-Length", "0")
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            return
        payload = responses[0] if len(responses) == 1 else responses
        self._send_json(200, payload, headers)

    def do_GET(self):
        if urlparse(self.path).path not in ("/mcp", "/"):
            return self._send_json(404, {"error": "GET /mcp"})
        if not self._check_origin_and_auth():
            return
        # Legacy server-to-client SSE stream. Modern era removed it; this
        # server pushes no notifications, so send a comment + keepalive once
        # and close cleanly for clients that probe.
        accept = self.headers.get("Accept") or ""
        if "text/event-stream" not in accept:
            return self._send_json(405, {"error": "Use POST /mcp, or GET with "
                                                   "Accept: text/event-stream (legacy)"})
        body = b": renderdoc-mcp-ultimate legacy stream (no pending notifications)\n\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_DELETE(self):
        session_id = self.headers.get("Mcp-Session-Id")
        if session_id:
            self.server.sessions.pop(session_id, None)
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.end_headers()

    # -- era handling ---------------------------------------------------------
    def _protocol_for(self, msg, session_id):
        params = (msg or {}).get("params") or {}
        meta = params.get("_meta") or {}
        modern = META_PROTOCOL in meta or (msg or {}).get("method") == "server/discover"
        if modern:
            return McpProtocol(self.server.router, self.server.profile), None
        if (msg or {}).get("method") == "initialize":
            session_id = uuid.uuid4().hex
            protocol = McpProtocol(self.server.router, self.server.profile)
            self.server.sessions[session_id] = protocol
            return protocol, session_id
        if session_id and session_id in self.server.sessions:
            return self.server.sessions[session_id], None
        # Lenient legacy without session (some clients skip it on stdio-like HTTP)
        return McpProtocol(self.server.router, self.server.profile), session_id

    def _validate_modern_headers(self, msg):
        params = (msg or {}).get("params") or {}
        meta = params.get("_meta") or {}
        requested = meta.get(META_PROTOCOL)
        if requested is None:
            return None
        req_id = (msg or {}).get("id")
        header_version = self.headers.get("MCP-McpProtocol-Version")
        if header_version and header_version != requested:
            return {"jsonrpc": "2.0", "id": req_id,
                    "error": {"code": -32020,
                              "message": "Header mismatch: MCP-McpProtocol-Version "
                                         "%r != _meta %r" % (header_version, requested)}}
        header_method = self.headers.get("Mcp-Method")
        if header_method and header_method != (msg or {}).get("method"):
            return {"jsonrpc": "2.0", "id": req_id,
                    "error": {"code": -32020,
                              "message": "Header mismatch: Mcp-Method %r != %r"
                                         % (header_method, (msg or {}).get("method"))}}
        header_name = self.headers.get("Mcp-Name")
        if header_name:
            expected = params.get("name") or params.get("uri")
            if expected and header_name != expected:
                return {"jsonrpc": "2.0", "id": req_id,
                        "error": {"code": -32020,
                                  "message": "Header mismatch: Mcp-Name %r != %r"
                                             % (header_name, expected)}}
        return None


def serve_http(router, profile="core", host="127.0.0.1", port=8765,
               token=None, debug=False):
    server = ThreadingHTTPServer((host, port), _Handler)
    server.router = router
    server.profile = profile
    server.token = token
    server.debug = debug
    server.sessions = {}
    sys.stderr.write("renderdoc-mcp-ultimate HTTP on http://%s:%d/mcp "
                     "(profile=%s, MCP 1.0 legacy + 2.0 stateless)\n"
                     % (host, server.server_address[1], profile))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return server
