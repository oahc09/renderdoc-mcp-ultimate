"""Headless backend: renderdoc_ops in a subprocess with a matching interpreter.

Isolates the server from RenderDoc module ABI mismatches and replay crashes.
"""
import json
import os
import subprocess
import sys
import threading

from ..install_discovery import find_renderdoc
from ..renderdoc_ops import OpError


class HeadlessBackend:
    name = "headless"

    def __init__(self, python=None, module_dir=None, timeout=300):
        found = find_renderdoc()
        self.python = python or found.get("python") or sys.executable
        self.module_dir = module_dir or found.get("module_dir")
        self.timeout = timeout
        self.proc = None
        self.lock = threading.Lock()
        self.next_id = 0
        self.found = found

    def _start(self):
        worker = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                              "headless_worker.py")
        env = dict(os.environ)
        if self.module_dir:
            env["PYTHONPATH"] = self.module_dir + os.pathsep + env.get("PYTHONPATH", "")
        self.proc = subprocess.Popen(
            [self.python, worker, self.module_dir or ""],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, env=env)

    def call(self, op, params):
        with self.lock:
            if self.proc is None or self.proc.poll() is not None:
                self._start()
            self.next_id += 1
            req_id = self.next_id
            try:
                self.proc.stdin.write(json.dumps(
                    {"id": req_id, "op": op, "params": params or {}}) + "\n")
                self.proc.stdin.flush()
            except (BrokenPipeError, OSError) as exc:
                self.proc = None
                raise OpError("worker_died", "Headless worker died: %s" % exc,
                              "Check RENDERDOC_PYTHON matches the renderdoc module ABI "
                              "(RenderDoc v1.46+ bundles Python 3.8). Run doctor.")
            line = self._readline_with_timeout()
            if line is None:
                self._kill()
                raise OpError("worker_timeout",
                              "Headless worker did not answer op %r within %ss"
                              % (op, self.timeout))
            try:
                response = json.loads(line)
            except Exception:
                raise OpError("worker_protocol", "Worker sent non-JSON: %r" % line[:200])
            if response.get("ok"):
                return response.get("result")
            error = response.get("error") or {}
            raise OpError(error.get("code", "internal"),
                          error.get("message", "worker error"), error.get("hint"))

    def _readline_with_timeout(self):
        result = {}

        def reader():
            try:
                result["line"] = self.proc.stdout.readline()
            except Exception:
                result["line"] = None

        thread = threading.Thread(target=reader, daemon=True)
        thread.start()
        thread.join(self.timeout)
        if thread.is_alive():
            return None
        return result.get("line") or None

    def _kill(self):
        proc, self.proc = self.proc, None
        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                proc.wait(timeout=5)
            except Exception:
                pass
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                try:
                    if stream:
                        stream.close()
                except Exception:
                    pass

    def close(self):
        self._kill()
