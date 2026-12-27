"""Backend routing: one capture_id -> one backend instance.

open_capture picks headless (path) or live (attach) unless overridden;
subsequent ops route by capture_id so diff across backends works and
MCP 2.0 stateless clients need no session affinity.
"""
import os

from .backends.live_bridge import LiveBridgeBackend, public_instances
from .backends.renderdoccmd import RenderdocCmdBackend
from .backends.synthetic import SyntheticBackend
from .backends.headless import HeadlessBackend
from .install_discovery import find_renderdoc, extension_dir, registry_dir
from .renderdoc_ops import OpError


class BackendRouter:
    def __init__(self, mock=False, enable_eval=False, roots=None):
        self.mock = mock
        self.enable_eval = enable_eval
        self.roots = roots or _env_roots()
        self.backends = {}       # capture_id -> backend
        self._worker = None
        self._mock = SyntheticBackend() if mock else None
        self.cli = RenderdocCmdBackend()

    # -- backend factories -------------------------------------------------
    def worker(self):
        if self.mock:
            return self._mock
        if self._worker is None:
            self._worker = HeadlessBackend()
        return self._worker

    def bridge(self, window_id=None):
        if self.mock:
            return self._mock
        return LiveBridgeBackend(window_id=window_id)

    # -- path confinement ----------------------------------------------------
    def check_path(self, path, write=False):
        if not path:
            return path
        absolute = os.path.abspath(path)
        if self.roots:
            if not any(absolute == root or absolute.startswith(root + os.sep)
                       for root in self.roots):
                raise OpError("path_outside_roots",
                              "Path %s is outside RENDERDOC_MCP_ROOTS %s"
                              % (absolute, self.roots))
        return absolute

    # -- routing -------------------------------------------------------------
    def backend_for(self, params):
        cid = (params or {}).get("capture_id")
        if cid and cid in self.backends:
            return self.backends[cid]
        if len(self.backends) == 1:
            return next(iter(self.backends.values()))
        if self.mock:
            return self._mock
        # Default to headless worker; it errors clearly if RenderDoc is absent.
        return self.worker()

    def call(self, op, params):
        params = dict(params or {})
        if op == "eval" and not self.enable_eval:
            raise OpError("eval_disabled",
                          "eval_python is disabled by default.",
                          "Restart with --enable-eval (expert profile) if you "
                          "understand it executes arbitrary Python in the replay process.")
        if op == "open_capture":
            return self._open(params)
        if op == "close_capture":
            backend = self.backend_for(params)
            result = backend.call(op, params)
            cid = result.get("closed") or params.get("capture_id")
            self.backends.pop(cid, None)
            return result
        return self.backend_for(params).call(op, params)

    def _open(self, params):
        backend_kind = params.pop("backend", None) or "auto"
        window_id = params.pop("window_id", None)
        if params.get("path"):
            params["path"] = self.check_path(params["path"])
        if backend_kind == "live" or (backend_kind == "auto" and not params.get("path")):
            backend = self.bridge(window_id)
        elif backend_kind in ("headless", "auto"):
            backend = self.worker()
        elif backend_kind == "remote":
            from .backends.remote import RemoteBackend
            backend = RemoteBackend(url=params.pop("remote_url", None))
        elif backend_kind in ("synthetic", "mock"):  # mock = legacy alias
            if self._mock is None:
                self._mock = SyntheticBackend()
            backend = self._mock
        else:
            raise OpError("bad_params",
                          "backend must be auto|headless|live|synthetic|remote")
        result = backend.call("open_capture", params)
        cid = result.get("capture_id")
        if cid:
            self.backends[cid] = backend
        result["backend"] = backend.name
        return result

    def doctor(self):
        found = find_renderdoc()
        instances = []
        try:
            instances = public_instances()
        except Exception as exc:
            instances = [{"error": str(exc)}]
        checks = []
        checks.append({"name": "renderdoc_install",
                       "ok": bool(found.get("install_dir")),
                       "detail": found.get("install_dir")})
        checks.append({"name": "renderdoc_python_module",
                       "ok": bool(found.get("module_dir")),
                       "detail": found.get("module_dir")})
        checks.append({"name": "renderdoccmd", "ok": self.cli.available(),
                       "detail": self.cli.renderdoccmd})
        checks.append({"name": "live_bridge_instances",
                       "ok": any(i.get("alive") for i in instances if isinstance(i, dict)),
                       "detail": instances})
        checks.append({"name": "mock_mode", "ok": self.mock,
                       "detail": "synthetic backend" if self.mock else "off"})
        version = None
        if self.cli.available():
            try:
                version = self.cli.version().get("version_text")
            except Exception as exc:
                version = "error: %s" % exc
        return {
            "checks": checks,
            "renderdoc": found,
            "renderdoccmd_version": version,
            "extension_dir": extension_dir(),
            "registry_dir": registry_dir(),
            "open_captures": sorted(self.backends),
            "eval_enabled": self.enable_eval,
            "roots": self.roots,
            "target_renderdoc": "v1.47 (works with older installs; "
                                "search_api introspects the running module)",
            "evidence": "measured",
        }


    def close(self):
        if self._worker is not None:
            self._worker.close()
            self._worker = None
        self.backends.clear()


def _env_roots():
    raw = os.environ.get("RENDERDOC_MCP_ROOTS") or ""
    return [os.path.abspath(p) for p in raw.split(os.pathsep) if p.strip()]
