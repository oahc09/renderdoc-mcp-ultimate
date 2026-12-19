# -*- coding: utf-8 -*-
"""Headless worker: runs renderdoc_ops under the interpreter that can import the
renderdoc module. JSON-lines on stdin/stdout; logs to stderr only.
Python 3.8 compatible. Invoked as: <python> headless_worker.py [module_dir]
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main():
    if len(sys.argv) > 1 and sys.argv[1]:
        sys.path.insert(0, sys.argv[1])
        if hasattr(os, "add_dll_directory"):
            try:
                os.add_dll_directory(sys.argv[1])
            except Exception:
                pass
    import renderdoc_ops
    state = renderdoc_ops.State()
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except Exception:
            continue
        req_id = request.get("id")
        try:
            result = renderdoc_ops.dispatch(state, request.get("op"), request.get("params") or {})
            response = {"id": req_id, "ok": True, "result": result}
        except renderdoc_ops.OpError as exc:
            response = {"id": req_id, "ok": False, "error": exc.to_dict()}
        except Exception as exc:  # keep worker alive across op failures
            import traceback
            traceback.print_exc(file=sys.stderr)
            response = {"id": req_id, "ok": False,
                        "error": {"code": "internal", "message": str(exc)}}
        out.write(json.dumps(response) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
