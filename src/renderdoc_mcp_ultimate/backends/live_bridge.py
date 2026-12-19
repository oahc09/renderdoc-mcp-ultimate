"""Live backend: talk to the qrenderdoc extension bridge.

Instances publish {port, token, pid, capture} JSON files in the registry
directory. Transport is TCP JSON-lines on loopback with a per-instance
token; file IPC is the fallback when sockets are unavailable inside
RenderDoc's embedded Python (observed on Windows builds).
"""
import glob
import json
import os
import socket
import time
import uuid

from ..install_discovery import registry_dir
from ..renderdoc_ops import OpError


def list_instances():
    instances = []
    for path in sorted(glob.glob(os.path.join(registry_dir(), "*.json"))):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                info = json.load(fh)
        except Exception:
            continue
        info["registry_file"] = path
        info["alive"] = _alive(info)
        instances.append(info)
    return instances


def public_instances():
    """Live instances safe to show clients (bridge token stripped)."""
    return [{k: v for k, v in info.items() if k != "token"}
            for info in list_instances()]


def _alive(info):
    port = info.get("port")
    if port:
        try:
            with socket.create_connection(("127.0.0.1", int(port)), timeout=1.0):
                return True
        except OSError:
            return False
    return os.path.isdir(info.get("ipc_dir") or "")


class LiveBridgeBackend:
    name = "live"

    def __init__(self, window_id=None, timeout=120):
        self.window_id = window_id or os.environ.get("RENDERDOC_MCP_WINDOW_ID")
        self.timeout = timeout
        self.instance = None

    def _select(self):
        instances = [i for i in list_instances() if i.get("alive")]
        if self.window_id:
            for info in instances:
                if str(info.get("window_id")) == str(self.window_id):
                    return info
            raise OpError("window_not_found",
                          "No live qrenderdoc window %r. Live: %s"
                          % (self.window_id, [i.get("window_id") for i in instances]))
        if not instances:
            raise OpError("no_live_window",
                          "No live qrenderdoc bridge found.",
                          "Install the extension (renderdoc-mcp-ultimate install-extension), "
                          "enable it in Tools > Manage Extensions, and open a capture. "
                          "Or use the headless backend with open_capture.")
        if len(instances) > 1:
            raise OpError("ambiguous_window",
                          "%d live qrenderdoc windows; pass window_id. Windows: %s"
                          % (len(instances),
                             [{"window_id": i.get("window_id"),
                               "capture": i.get("capture")} for i in instances]))
        return instances[0]

    def call(self, op, params):
        if self.instance is None:
            self.instance = self._select()
        info = self.instance
        request = {"id": uuid.uuid4().hex, "op": op, "params": params or {},
                   "token": info.get("token")}
        if info.get("port"):
            response = self._call_tcp(info, request)
        else:
            response = self._call_file(info, request)
        if response.get("ok"):
            return response.get("result")
        error = response.get("error") or {}
        raise OpError(error.get("code", "internal"),
                      error.get("message", "bridge error"), error.get("hint"))

    def _call_tcp(self, info, request):
        try:
            with socket.create_connection(("127.0.0.1", int(info["port"])),
                                          timeout=self.timeout) as sock:
                sock.sendall((json.dumps(request) + "\n").encode("utf-8"))
                buffer = b""
                while b"\n" not in buffer:
                    chunk = sock.recv(65536)
                    if not chunk:
                        break
                    buffer += chunk
        except OSError as exc:
            self.instance = None
            raise OpError("bridge_unreachable", "Live bridge unreachable: %s" % exc)
        if not buffer:
            self.instance = None
            raise OpError("bridge_unreachable", "Live bridge closed without replying")
        return json.loads(buffer.split(b"\n")[0].decode("utf-8"))

    def _call_file(self, info, request):
        ipc_dir = info.get("ipc_dir")
        req_path = os.path.join(ipc_dir, "req-%s.json" % request["id"])
        resp_path = os.path.join(ipc_dir, "resp-%s.json" % request["id"])
        tmp_path = req_path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(request, fh)
        os.replace(tmp_path, req_path)
        deadline = time.time() + self.timeout
        while time.time() < deadline:
            if os.path.isfile(resp_path):
                with open(resp_path, "r", encoding="utf-8") as fh:
                    response = json.load(fh)
                try:
                    os.remove(resp_path)
                except OSError:
                    pass
                return response
            time.sleep(0.05)
        raise OpError("bridge_timeout", "Live bridge did not answer within %ss" % self.timeout)
