"""Split-client remote replay backend.

Forwards ops to another renderdoc-mcp-ultimate instance over its HTTP
MCP endpoint (e.g. the GPU workstation replays, the laptop asks).
Uses the modern stateless revision; falls back to parsing the text
content when structuredContent is absent. Zero dependencies.
"""
import json
import os
import urllib.request

from ..renderdoc_ops import OpError


class RemoteBackend:
    name = "remote"

    def __init__(self, url=None, token=None, timeout=120):
        self.url = url or os.environ.get("RENDERDOC_MCP_REMOTE")
        self.token = token or os.environ.get("RENDERDOC_MCP_TOKEN")
        self.timeout = timeout
        self._id = 0

    def call(self, op, params):
        if not self.url:
            raise OpError(
                "remote_not_configured",
                "No remote replay server configured.",
                "Pass remote_url to open_capture or set "
                "RENDERDOC_MCP_REMOTE=http://host:port/mcp and run "
                "`renderdoc-mcp-ultimate serve --http` on the GPU machine.")
        self._id += 1
        body = {
            "jsonrpc": "2.0", "id": self._id, "method": "tools/call",
            "params": {
                "name": op, "arguments": params or {},
                "_meta": {
                    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                    "io.modelcontextprotocol/clientCapabilities": {},
                },
            },
        }
        request = urllib.request.Request(
            self.url, data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json",
                     "MCP-Protocol-Version": "2026-07-28",
                     "Mcp-Method": "tools/call", "Mcp-Name": op})
        if self.token:
            request.add_header("Authorization", "Bearer " + self.token)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            raise OpError("remote_unreachable",
                          "Remote replay server unreachable: %s" % exc,
                          "Check the URL and that serve --http is running.")
        if "error" in payload:
            err = payload["error"]
            raise OpError("remote_error",
                          err.get("message") or "remote error",
                          json.dumps(err.get("data") or {}))
        result = payload.get("result") or {}
        if result.get("isError"):
            structured = result.get("structuredContent") or {}
            error = structured.get("error") or {}
            raise OpError(error.get("code") or "remote_tool_error",
                          error.get("message") or "remote tool error",
                          error.get("hint"))
        if "structuredContent" in result:
            return result["structuredContent"]
        for item in result.get("content") or []:
            if item.get("type") == "text":
                try:
                    return json.loads(item["text"])
                except Exception:
                    return {"text": item["text"]}
        return result
