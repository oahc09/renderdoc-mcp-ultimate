"""MCP wire protocol: legacy (1.0) handshake revisions and modern (2.0)
stateless revision 2026-07-28, served from one endpoint, era per request.

Legacy: 2024-11-05, 2025-03-26, 2025-06-18, 2025-11-25 (initialize).
Modern: 2026-07-28 (server/discover + per-request _meta, no session).
Zero dependencies; transport (stdio/HTTP) lives in transports.py.
"""
import json

from . import __version__
from .renderdoc_ops import OpError
from .tool_registry import tools_for_profile, tool_by_name

LEGACY_VERSIONS = ["2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"]
MODERN_VERSIONS = ["2026-07-28"]
SUPPORTED_VERSIONS = LEGACY_VERSIONS + MODERN_VERSIONS
META_PROTOCOL = "io.modelcontextprotocol/protocolVersion"
META_CLIENT_CAPS = "io.modelcontextprotocol/clientCapabilities"
META_CLIENT_INFO = "io.modelcontextprotocol/clientInfo"
META_SERVER_INFO = "io.modelcontextprotocol/serverInfo"

SERVER_INFO = {"name": "renderdoc-mcp-ultimate", "version": __version__,
               "title": "RenderDoc MCP Ultimate"}
INSTRUCTIONS = (
    "Graphics frame debugging over RenderDoc. Start with doctor if unsure, "
    "open_capture (path for headless .rdc, no path to attach to qrenderdoc), "
    "then frame_overview -> list_passes/list_events -> pipeline_state/"
    "get_shader/pick_pixel/pixel_history/debug_shader. Results are "
    "summary-first and paginated; pass capture_id explicitly. Evidence "
    "labels distinguish measured data from heuristics."
)

PROMPTS = [
    {"name": "debug_black_screen", "description": "Why is the frame black/wrong?",
     "arguments": [{"name": "capture_path", "required": False}]},
    {"name": "analyze_performance", "description": "Find the frame's GPU cost drivers.",
     "arguments": [{"name": "capture_path", "required": False}]},
    {"name": "why_pixel_wrong", "description": "Trace one wrong pixel to its draw/shader.",
     "arguments": [{"name": "x", "required": True}, {"name": "y", "required": True}]},
    {"name": "compare_captures", "description": "Diff two captures for regressions.",
     "arguments": [{"name": "capture_a", "required": True},
                   {"name": "capture_b", "required": True}]},
    {"name": "mobile_gpu_check", "description": "Tile-based GPU risk review.",
     "arguments": [{"name": "capture_path", "required": False}]},
    {"name": "visualize_variable",
     "description": "Show a shader intermediate value as colour.",
     "arguments": [{"name": "expression", "required": True},
                   {"name": "event_id", "required": False}]},
]

PROMPT_TEXT = {
    "debug_black_screen": "Open the capture {capture_path}, run frame_overview, "
        "check debug_messages, then walk passes from last to first: pick_pixel "
        "on each pass output, pixel_history where it turns black, then "
        "pipeline_state + get_shader + cbuffer_contents at that draw. Report "
        "the first event where the image goes wrong, with evidence.",
    "analyze_performance": "Open {capture_path}, frame_overview + analyze "
        "(performance, vram, draws), action_timings for measured GPU time, "
        "counters for bandwidth/occupancy. Rank cost drivers with numbers; "
        "label estimates as estimates.",
    "why_pixel_wrong": "At pixel ({x},{y}): pick_pixel on the backbuffer, "
        "pixel_history to find writing draws, debug_shader kind=pixel at the "
        "last writing draw, inspect its bindings/cbuffers. Explain the value.",
    "compare_captures": "Open {capture_a} and {capture_b}, diff_captures "
        "summary then draws, then pipeline/framebuffer at the first "
        "diverging draw. Report regressions with event ids.",
    "mobile_gpu_check": "Open {capture_path}, analyze checks=[mobile,vram,"
        "performance], inspect pass structure for mid-pass readbacks and "
        "full-screen bandwidth, check largest textures for compression. "
        "Separate measured facts from tile-GPU heuristics.",
    "visualize_variable": "At event {event_id}, visualize_shader with "
        "expression '{expression}' (apply=false first, review the injected "
        "source, then apply=true), pick_pixel/sample_texture_region on the "
        "output to read values back, then shader_edit mode=restore. Scale "
        "the expression into [0,1] if values clip.",
}


class McpProtocol:
    def __init__(self, router, profile="core"):
        self.router = router
        self.profile = profile
        self.legacy_version = None
        self.client_info = None

    # -- helpers -----------------------------------------------------------
    def capabilities(self):
        return {"tools": {"listChanged": False},
                "resources": {"listChanged": False, "subscribe": False},
                "prompts": {"listChanged": False},
                "logging": {}}

    def _result(self, req_id, result, era):
        if era == "modern":
            result = dict(result)
            result.setdefault("resultType", "complete")
            meta = dict(result.get("_meta") or {})
            meta[META_SERVER_INFO] = SERVER_INFO
            result["_meta"] = meta
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    def _error(self, req_id, code, message, data=None):
        error = {"code": code, "message": message}
        if data is not None:
            error["data"] = data
        return {"jsonrpc": "2.0", "id": req_id, "error": error}

    def _cacheable(self, result, era):
        if era == "modern":
            result = dict(result)
            result["ttlMs"] = 60000
            result["cacheScope"] = "private"
        return result

    # -- main entry ----------------------------------------------------------
    def handle(self, message):
        """Return a response dict, or None for notifications."""
        if not isinstance(message, dict):
            return self._error(None, -32600, "Invalid Request")
        method = message.get("method")
        req_id = message.get("id")
        params = message.get("params") or {}
        if method is None:
            return None  # response from client; nothing to do
        is_notification = "id" not in message
        meta = params.get("_meta") or {}
        requested = meta.get(META_PROTOCOL)
        era = "legacy"
        if requested is not None or method == "server/discover":
            era = "modern"
            if requested is not None and requested not in MODERN_VERSIONS:
                return self._error(
                    req_id, -32022, "Unsupported protocol version",
                    {"supported": SUPPORTED_VERSIONS, "requested": requested})
            if method != "server/discover" and requested is None:
                return self._error(
                    req_id, -32602,
                    "Modern requests must carry %s in _meta" % META_PROTOCOL,
                    {"supported": SUPPORTED_VERSIONS})
        try:
            result = self._dispatch(method, params, era)
        except OpError as exc:
            if method == "tools/call":
                return self._result(req_id, self._tool_error(exc), era)
            return self._error(req_id, -32000, exc.message, exc.to_dict())
        except KeyError as exc:
            if method == "tools/call":
                return self._result(req_id, self._tool_error(OpError(
                    "bad_params", "Missing required argument %s" % exc)), era)
            return self._error(req_id, -32602, "Missing parameter %s" % exc)
        except Exception as exc:  # never crash the transport on one request
            if method == "tools/call":
                return self._result(req_id, self._tool_error(OpError(
                    "internal", str(exc))), era)
            return self._error(req_id, -32603, "Internal error: %s" % exc)
        if is_notification or result is None:
            return None
        return self._result(req_id, result, era)

    def _tool_error(self, exc):
        payload = {"error": exc.to_dict()}
        return {"content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
                "structuredContent": payload, "isError": True}

    def _dispatch(self, method, params, era):
        if method == "server/discover":
            return self._cacheable({
                "supportedVersions": SUPPORTED_VERSIONS,
                "capabilities": self.capabilities(),
                "serverInfo": SERVER_INFO,
                "instructions": INSTRUCTIONS,
            }, era)
        if method == "initialize":
            requested = params.get("protocolVersion")
            # Handshake never negotiates a modern version; counter-offer latest legacy.
            negotiated = requested if requested in LEGACY_VERSIONS else LEGACY_VERSIONS[-1]
            self.legacy_version = negotiated
            self.client_info = params.get("clientInfo")
            return {"protocolVersion": negotiated,
                    "capabilities": self.capabilities(),
                    "serverInfo": SERVER_INFO,
                    "instructions": INSTRUCTIONS}
        if method in ("notifications/initialized", "notifications/cancelled",
                      "notifications/progress"):
            return None
        if method == "ping":
            return {}
        if method == "logging/setLevel":
            return {}
        if method == "subscriptions/listen":
            # Modern replacement for resources/subscribe + GET stream. This
            # server has no list-changed notifications to push; acknowledge
            # with the supported set so clients can proceed statelessly.
            return {"subscriptionId": "sub-static",
                    "supportedNotifications": [],
                    "note": "Tool/resource lists are static for this server profile."}
        if method == "tools/list":
            tools = [t.to_mcp() for t in tools_for_profile(self.profile)]
            return self._cacheable({"tools": tools}, era)
        if method == "tools/call":
            return self._call_tool(params, era)
        if method == "resources/list":
            return self._cacheable({"resources": self._resources()}, era)
        if method == "resources/templates/list":
            return self._cacheable({"resourceTemplates": [
                {"uriTemplate": "renderdoc://capture/{capture_id}/summary",
                 "name": "Capture summary", "mimeType": "application/json"},
                {"uriTemplate": "renderdoc://capture/{capture_id}/overview",
                 "name": "Frame overview", "mimeType": "application/json"},
            ]}, era)
        if method == "resources/read":
            return self._cacheable(self._read_resource(params.get("uri") or ""), era)
        if method == "prompts/list":
            return self._cacheable({"prompts": PROMPTS}, era)
        if method == "prompts/get":
            return self._get_prompt(params)
        if method == "completion/complete":
            return {"completion": {"values": [], "hasMore": False}}
        raise OpError("method_not_found", "Method not found: %s" % method)

    def _call_tool(self, params, era):
        name = params.get("name")
        arguments = params.get("arguments") or {}
        tool = tool_by_name(name)
        if tool is None:
            raise OpError("unknown_tool", "Unknown tool %r" % name,
                          "Call tools/list. Profile is %s." % self.profile)
        if tool not in tools_for_profile(self.profile):
            raise OpError("tool_not_in_profile",
                          "Tool %s needs profile %s (server profile: %s)"
                          % (name, tool.profile, self.profile),
                          "Restart with --profile %s" % tool.profile)
        import os as _os
        if _os.environ.get("RENDERDOC_MCP_READONLY") and not tool.read_only:
            raise OpError("read_only_mode",
                          "Server is in read-only mode "
                          "(RENDERDOC_MCP_READONLY); %s is a write tool" % name,
                          "Restart without the env var to allow writes.")
        result = tool.handler(self.router, arguments)
        if not isinstance(result, dict):
            result = {"result": result}
        content = [{"type": "text", "text": json.dumps(result, indent=2, default=str)}]
        out = {"content": content, "isError": False}
        # structuredContent exists from 2025-06-18; omit for older legacy.
        if era == "modern" or (self.legacy_version or "9999") >= "2025-06-18":
            out["structuredContent"] = result
        return out

    def _resources(self):
        resources = [
            {"uri": "renderdoc://doctor", "name": "Environment doctor",
             "mimeType": "application/json"},
            {"uri": "renderdoc://tools", "name": "Tool catalog (this profile)",
             "mimeType": "application/json"},
            {"uri": "renderdoc://instances", "name": "Live windows and captures",
             "mimeType": "application/json"},
        ]
        for cid in sorted(self.router.backends):
            resources.append({
                "uri": "renderdoc://capture/%s/summary" % cid,
                "name": "Capture %s summary" % cid,
                "mimeType": "application/json"})
        return resources

    def _read_resource(self, uri):
        if uri == "renderdoc://doctor":
            data = self.router.doctor()
        elif uri == "renderdoc://tools":
            data = {"profile": self.profile,
                    "tools": [t.to_mcp() for t in tools_for_profile(self.profile)]}
        elif uri == "renderdoc://instances":
            from .backends.live_bridge import public_instances
            data = {"live_windows": public_instances(),
                    "open_captures": sorted(self.router.backends)}
        elif uri.startswith("renderdoc://capture/"):
            parts = [p for p in uri.split("/") if p]
            # renderdoc://capture/{cid}[/overview|/passes|/graph|/worklist
            #                          |/draws/{event}/pipeline|bindings]
            cid = parts[2] if len(parts) > 2 else ""
            rest = parts[3:]
            if not rest or rest == ["summary"]:
                data = self.router.call("capture_status", {"capture_id": cid})
            elif rest == ["overview"]:
                data = self.router.call("frame_overview", {"capture_id": cid})
            elif rest == ["passes"]:
                data = self.router.call("list_passes", {"capture_id": cid})
            elif rest == ["graph"]:
                from .tool_registry import tool_by_name as _tbn
                data = _tbn("frame_graph").handler(
                    self.router, {"capture_id": cid})
            elif rest == ["worklist"]:
                from .tool_registry import tool_by_name as _tbn
                data = _tbn("analysis_worklist").handler(
                    self.router, {"capture_id": cid})
            elif len(rest) == 3 and rest[0] == "draws" and rest[2] in (
                    "pipeline", "bindings", "dossier"):
                event_id = int(rest[1])
                if rest[2] == "dossier":
                    from .tool_registry import tool_by_name as _tbn
                    data = _tbn("event_dossier").handler(
                        self.router, {"capture_id": cid, "event_id": event_id})
                else:
                    op = ("pipeline_state" if rest[2] == "pipeline"
                          else "bindings")
                    data = self.router.call(op, {"capture_id": cid,
                                                 "event_id": event_id})
            else:
                raise OpError("not_found", "Unknown resource path %r" % uri)
        else:
            raise OpError("not_found", "Unknown resource %r" % uri)
        return {"contents": [{"uri": uri, "mimeType": "application/json",
                              "text": json.dumps(data, indent=2, default=str)}]}

    def _get_prompt(self, params):
        name = params.get("name")
        arguments = params.get("arguments") or {}
        template = PROMPT_TEXT.get(name)
        if template is None:
            raise OpError("not_found", "Unknown prompt %r" % name)
        text = template
        for key in ("capture_path", "capture_a", "capture_b", "x", "y"):
            text = text.replace("{%s}" % key, str(arguments.get(key) or "the capture"))
        return {"description": name,
                "messages": [{"role": "user",
                              "content": {"type": "text", "text": text}}]}
