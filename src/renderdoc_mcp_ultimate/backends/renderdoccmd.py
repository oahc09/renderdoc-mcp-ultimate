"""renderdoccmd backend: capture/inject/convert/thumb/embed/extract/version.

Used for operations that are process-level rather than replay-level.
Commands are built as argv lists (never shell strings).
"""
import os
import subprocess

from ..install_discovery import find_renderdoc
from ..renderdoc_ops import OpError


class RenderdocCmdBackend:
    name = "renderdoccmd"

    def __init__(self, renderdoccmd=None, timeout=600):
        self.renderdoccmd = renderdoccmd or find_renderdoc().get("renderdoccmd")
        self.timeout = timeout

    def available(self):
        return bool(self.renderdoccmd and os.path.isfile(self.renderdoccmd))

    def _run(self, args, timeout=None):
        if not self.available():
            raise OpError("renderdoccmd_missing",
                          "renderdoccmd not found.",
                          "Install RenderDoc or set RENDERDOC_CMD / RENDERDOC_PATH. Run doctor.")
        proc = subprocess.run([self.renderdoccmd] + args, capture_output=True,
                              text=True, timeout=timeout or self.timeout)
        return {"argv": [self.renderdoccmd] + args, "exit_code": proc.returncode,
                "stdout": proc.stdout[-8000:], "stderr": proc.stderr[-8000:],
                "evidence": "measured"}

    def version(self):
        result = self._run(["version"], timeout=30)
        result["version_text"] = (result["stdout"] + result["stderr"]).strip()
        return result

    def capture(self, params):
        executable = params.get("executable")
        if not executable:
            raise OpError("bad_params", "executable is required for capture")
        args = ["capture"]
        if params.get("working_dir"):
            args += ["-w", "-d", params["working_dir"]]
        if params.get("capture_file"):
            args += ["-c", params["capture_file"]]
        if params.get("options"):
            args += list(params["options"])
        args.append(executable)
        args += list(params.get("args") or [])
        result = self._run(args, timeout=params.get("timeout"))
        result["note"] = ("Capture triggers via the in-app API / hotkey; renderdoccmd "
                          "capture launches hooked. Use wait_for_capture to find the .rdc.")
        return result

    def inject(self, params):
        pid = params.get("pid")
        if pid is None:
            raise OpError("bad_params", "pid is required for inject")
        args = ["inject", "--PID=%s" % pid]
        if params.get("capture_file"):
            args += ["-c", params["capture_file"]]
        return self._run(args, timeout=params.get("timeout"))

    def convert(self, params):
        args = ["convert", "-f", params["path"], "-o", params["output_path"],
                "-c", params.get("format") or "rdc"]
        return self._run(args)

    def thumb(self, params):
        args = ["thumb", "--out=%s" % params["output_path"]]
        if params.get("format"):
            args += ["--format=%s" % params["format"]]
        args.append(params["path"])
        result = self._run(args)
        if os.path.isfile(params["output_path"]):
            result["saved"] = os.path.abspath(params["output_path"])
            result["size_bytes"] = os.path.getsize(params["output_path"])
        return result

    def extract(self, params):
        args = ["extract", "--section=%s" % params["section"],
                "--file=%s" % params["output_path"], params["path"]]
        return self._run(args)

    def embed(self, params):
        args = ["embed", "--section=%s" % params["section"],
                "--file=%s" % params["input_path"], params["path"]]
        return self._run(args)
