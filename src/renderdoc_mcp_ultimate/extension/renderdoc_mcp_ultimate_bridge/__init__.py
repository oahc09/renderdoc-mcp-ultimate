# -*- coding: utf-8 -*-
"""qrenderdoc extension: live bridge for renderdoc-mcp-ultimate.

Runs inside RenderDoc's embedded Python (3.8 in v1.46+). Publishes an
instance file with a random token, serves renderdoc_ops over loopback TCP
JSON-lines, and falls back to file IPC when sockets are unavailable.
renderdoc_ops.py and jsonable.py are copied next to this file by the installer.
"""
import json
import os
import secrets
import sys
import threading
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import renderdoc_ops  # noqa: E402

_ctx = None
_state = None
_server_thread = None
_instance_file = None


def _registry_dir():
    override = os.environ.get("RENDERDOC_MCP_REGISTRY")
    if override:
        return override
    return os.path.join(os.path.expanduser("~"), ".renderdoc-mcp-ultimate", "instances")


def _capture_name():
    try:
        return _ctx.GetCaptureFilename() or ""
    except Exception:
        return ""


def _dispatch(request):
    if request.get("token") != _dispatch.token:
        return {"id": request.get("id"), "ok": False,
                "error": {"code": "unauthorized", "message": "Bad bridge token"}}
    op = request.get("op")
    params = request.get("params") or {}
    try:
        if op == "open_capture":
            # Live mode: the capture is already open in the UI. Report it
            # instead of opening a second replay of the same file.
            result = _live_status()
        elif op == "capture_status":
            result = _live_status()
        elif op == "live_ui":
            result = _live_ui(params)
        else:
            _ensure_session()
            result = renderdoc_ops.dispatch(_state, op, params)
        return {"id": request.get("id"), "ok": True, "result": result}
    except renderdoc_ops.OpError as exc:
        return {"id": request.get("id"), "ok": False, "error": exc.to_dict()}
    except Exception as exc:
        traceback.print_exc()
        return {"id": request.get("id"), "ok": False,
                "error": {"code": "internal", "message": str(exc)}}


def _ensure_session():
    """Bind renderdoc_ops state to the UI's blocking replay controller."""
    if "live" in _state.sessions:
        return
    controller = _ctx.GetBlockingController()
    if controller is None:
        raise renderdoc_ops.OpError("no_capture",
                            "No capture is loaded in qrenderdoc yet.",
                            "Open a .rdc in RenderDoc, then retry.")
    session = renderdoc_ops.Session("live", _capture_name(), None, controller)
    _state.sessions["live"] = session


def _live_status():
    try:
        _ensure_session()
        summary = renderdoc_ops._capture_summary(_state, _state.sessions["live"])
    except renderdoc_ops.OpError:
        summary = {"capture_id": "live", "path": _capture_name(),
                   "open": False}
    summary["live"] = True
    summary["window_id"] = os.getpid()
    return summary


def _live_ui(params):
    action = params.get("action") or "status"
    if action == "status":
        return _live_status()
    if action == "goto_event":
        _ctx.SetEventID([], int(params["event_id"]), int(params["event_id"]), True)
        return {"current_event": int(params["event_id"])}
    if action == "view_texture":
        # Best-effort: texture viewer APIs vary by version; report honestly.
        _ensure_session()
        try:
            import renderdoc as rd
            rid = renderdoc_ops._resource_id(rd, params["resource_id"],
                                             _state.sessions.get("live"))
            viewer = _ctx.GetTextureViewer()
            if viewer is not None and hasattr(viewer, "ViewTexture"):
                # v1.47 signature: (ResourceId, CompType, bool focus);
                # SWIG rejects plain ints for the enum/bool arguments.
                viewer.ViewTexture(rid, rd.CompType.Typeless, True)
                return {"viewing": str(rid)}
        except Exception as exc:
            raise renderdoc_ops.OpError("unsupported_frontend",
                                "Texture viewer navigation unavailable: %s" % exc)
        raise renderdoc_ops.OpError("unsupported_frontend",
                            "This qrenderdoc build exposes no ViewTexture API")
    raise renderdoc_ops.OpError("bad_params", "action must be status|goto_event|view_texture")


def _serve_tcp(port_holder):
    try:
        import socket
    except Exception:
        return False
    try:
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        # Windows SO_REUSEADDR lets a second process bind a port already in
        # LISTEN state, so two bridges would claim the same port and clients
        # would reach the wrong window (bad token). Exclusive bind makes the
        # port scan below actually skip occupied ports.
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            server.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        for port in range(19876, 19976):
            try:
                server.bind(("127.0.0.1", port))
                break
            except OSError:
                continue
        else:
            return False
        server.listen(8)
        port_holder["port"] = server.getsockname()[1]
        port_holder["ready"].set()
        while True:
            conn, _addr = server.accept()
            threading.Thread(target=_handle_conn, args=(conn,), daemon=True).start()
    except Exception:
        traceback.print_exc()
        return False


def _handle_conn(conn):
    try:
        buffer = b""
        while b"\n" not in buffer:
            chunk = conn.recv(65536)
            if not chunk:
                return
            buffer += chunk
        request = json.loads(buffer.split(b"\n")[0].decode("utf-8"))
        response = _dispatch(request)
        conn.sendall((json.dumps(response) + "\n").encode("utf-8"))
    except Exception:
        traceback.print_exc()
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _serve_file_ipc(ipc_dir):
    while True:
        try:
            names = [n for n in os.listdir(ipc_dir)
                     if n.startswith("req-") and n.endswith(".json")]
        except OSError:
            names = []
        for name in names:
            req_path = os.path.join(ipc_dir, name)
            try:
                with open(req_path, "r", encoding="utf-8") as fh:
                    request = json.load(fh)
                os.remove(req_path)
            except Exception:
                continue
            response = _dispatch(request)
            resp_path = os.path.join(ipc_dir, "resp-%s.json" % request.get("id"))
            tmp_path = resp_path + ".tmp"
            with open(tmp_path, "w", encoding="utf-8") as fh:
                json.dump(response, fh)
            os.replace(tmp_path, resp_path)
        time.sleep(0.05)


def register(version, ctx):
    global _ctx, _state, _server_thread, _instance_file
    _ctx = ctx
    try:
        import renderdoc as rd
    except Exception:
        rd = None
    _state = renderdoc_ops.State(rd=rd, live_context=ctx)
    _dispatch.token = secrets.token_hex(16)
    registry = _registry_dir()
    if not os.path.isdir(registry):
        os.makedirs(registry)
    ipc_dir = os.path.join(registry, "ipc-%d" % os.getpid())
    if not os.path.isdir(ipc_dir):
        os.makedirs(ipc_dir)
    port_holder = {"port": None, "ready": threading.Event()}
    _server_thread = threading.Thread(target=_serve_tcp, args=(port_holder,),
                                      daemon=True)
    _server_thread.start()
    port_holder["ready"].wait(timeout=2.0)
    if not port_holder["port"]:
        threading.Thread(target=_serve_file_ipc, args=(ipc_dir,), daemon=True).start()
    info = {"window_id": os.getpid(), "pid": os.getpid(),
            "port": port_holder["port"], "ipc_dir": ipc_dir,
            "token": _dispatch.token, "capture": _capture_name(),
            "started_at": time.time(), "bridge": "renderdoc-mcp-ultimate"}
    _instance_file = os.path.join(registry, "%d.json" % os.getpid())
    with open(_instance_file, "w", encoding="utf-8") as fh:
        json.dump(info, fh)
    try:
        os.chmod(_instance_file, 0o600)
    except OSError:
        pass
    print("renderdoc-mcp-ultimate bridge listening (port=%s, ipc=%s)"
          % (port_holder["port"], ipc_dir))


def unregister():
    if _instance_file and os.path.isfile(_instance_file):
        try:
            os.remove(_instance_file)
        except OSError:
            pass
