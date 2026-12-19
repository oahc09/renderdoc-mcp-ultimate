"""Command line: serve / doctor / print-config / install-extension / call / demo."""
import argparse
import json
import os
import shutil
import sys

from . import __version__
from .install_discovery import extension_dir
from .renderdoc_ops import OpError
from .backend_router import BackendRouter
from .transports import serve_stdio, serve_http
from .tool_registry import tools_for_profile, tool_by_name


def _router(args):
    return BackendRouter(mock=getattr(args, "mock", False),
                  enable_eval=getattr(args, "enable_eval", False))


def _add_common(parser):
    parser.add_argument("--profile", default="core",
                        choices=["core", "full", "expert"],
                        help="Tool profile (default core, 28 tools)")
    parser.add_argument("--mock", action="store_true",
                        help="Synthetic backend (no RenderDoc needed; labelled synthetic)")
    parser.add_argument("--enable-eval", action="store_true",
                        help="Enable gated eval_python (expert profile). "
                             "Executes arbitrary Python in the replay process.")


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="renderdoc-mcp-ultimate",
        description="MCP 1.0 + 2.0 server for RenderDoc frame debugging. "
                    "Default: serve over stdio.")
    parser.add_argument("--version", action="version",
                        version="renderdoc-mcp-ultimate " + __version__)
    _add_common(parser)
    sub = parser.add_subparsers(dest="command")

    serve = sub.add_parser("serve", help="Serve MCP (stdio default, or HTTP)")
    _add_common(serve)
    serve.add_argument("--http", action="store_true", help="Streamable HTTP transport")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--token", default=os.environ.get("RENDERDOC_MCP_TOKEN"),
                       help="Require this bearer token on HTTP (env RENDERDOC_MCP_TOKEN)")

    sub.add_parser("doctor", help="Check RenderDoc install, module, bridge windows")

    config = sub.add_parser("print-config", help="Print MCP client configuration")
    _add_common(config)
    config.add_argument("--client", default="generic",
                        choices=["generic", "claude", "codex", "cursor", "vscode"])

    install = sub.add_parser("install-extension",
                             help="Install the qrenderdoc live bridge extension")
    install.add_argument("--dest", default=None,
                         help="Extensions directory (default: qrenderdoc user dir)")

    tools = sub.add_parser("tools", help="List tools in a profile")
    tools.add_argument("--profile", default="full",
                       choices=["core", "full", "expert"])

    call = sub.add_parser("call", help="Call one tool directly (CI / scripting)")
    _add_common(call)
    call.add_argument("tool")
    call.add_argument("--args", default="{}", help="JSON object of arguments")
    call.add_argument("--capture", default=None,
                      help="Open this .rdc first and inject capture_id")

    demo = sub.add_parser("demo", help="Run the synthetic end-to-end demo")
    demo.add_argument("--profile", default="full",
                      choices=["core", "full", "expert"])

    args = parser.parse_args(argv)
    command = args.command or "serve"

    if command == "serve":
        router = _router(args)
        if getattr(args, "http", False):
            serve_http(router, args.profile, args.host, args.port, args.token)
        else:
            serve_stdio(router, args.profile)
        return 0

    if command == "doctor":
        router = BackendRouter()
        print(json.dumps(router.doctor(), indent=2, default=str))
        return 0

    if command == "print-config":
        print(_client_config(args))
        return 0

    if command == "install-extension":
        dest = install_extension(args.dest)
        print("Installed live bridge extension to %s" % dest)
        print("Restart qrenderdoc, enable 'RenderDoc MCP Ultimate Bridge' in "
              "Tools > Manage Extensions, then open a capture.")
        return 0

    if command == "tools":
        selected = tools_for_profile(args.profile)
        for tool in selected:
            print("%-24s [%s] %s" % (tool.name, tool.profile,
                                     tool.description.split(". ")[0]))
        print("\n%d tools in profile %s" % (len(selected), args.profile))
        return 0

    if command == "call":
        router = _router(args)
        arguments = json.loads(args.args)
        tool = tool_by_name(args.tool)
        if tool is None:
            print(json.dumps({"error": {"code": "unknown_tool",
                                        "message": args.tool}}))
            return 2
        try:
            if args.capture:
                opened = router.call("open_capture", {"path": args.capture})
                arguments.setdefault("capture_id", opened["capture_id"])
            result = tool.handler(router, arguments)
        except OpError as exc:
            print(json.dumps({"error": exc.to_dict()}, indent=2))
            return 1
        print(json.dumps(result, indent=2, default=str))
        if args.tool == "assert_check" and not result.get("passed", True):
            return 1
        return 0

    if command == "demo":
        return _demo(args.profile)

    parser.print_help()
    return 2


def _client_config(args):
    command = [sys.executable, "-m", "renderdoc_mcp_ultimate",
               "--profile", args.profile]
    if getattr(args, "mock", False):
        command.append("--mock")
    if args.client == "codex":
        lines = ["[mcp_servers.renderdoc]",
                 "command = %s" % json.dumps(command[0]),
                 "args = %s" % json.dumps(command[1:])]
        return "\n".join(lines)
    key = "servers" if args.client == "vscode" else "mcpServers"
    return json.dumps({key: {"renderdoc": {"command": command[0],
                                           "args": command[1:]}}}, indent=2)


def install_extension(dest=None):
    here = os.path.dirname(os.path.abspath(__file__))
    package_root = os.path.dirname(os.path.dirname(here))
    candidates = [
        os.path.join(here, "extension", "renderdoc_mcp_ultimate_bridge"),
        os.path.join(package_root, "extension", "renderdoc_mcp_ultimate_bridge"),
    ]
    source = next((c for c in candidates if os.path.isdir(c)), None)
    if source is None:
        raise SystemExit("Extension source not found (looked in %s)" % candidates)
    target_root = dest or extension_dir()
    target = os.path.join(target_root, "renderdoc_mcp_ultimate_bridge")
    os.makedirs(target, exist_ok=True)
    for name in os.listdir(source):
        src = os.path.join(source, name)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(target, name))
    # renderdoc_ops + jsonable are shared verbatim with the headless worker.
    for name in ("renderdoc_ops.py", "jsonable.py"):
        shutil.copy2(os.path.join(here, name), os.path.join(target, name))
    return target


def _demo(profile):
    router = BackendRouter(mock=True)
    steps = [
        ("doctor", {}),
        ("open_capture", {"path": "synthetic.rdc"}),
        ("frame_overview", {}),
        ("list_passes", {}),
        ("list_events", {"kind": "draws", "limit": 5}),
        ("pipeline_state", {"event_id": 30}),
        ("pick_pixel", {"resource_id": "ResourceId::104", "x": 960, "y": 540}),
        ("analyze", {"checks": ["performance", "vram", "draws", "mobile"]}),
        ("assert_check", {"assertions": [
            {"kind": "count", "field": "draws", "op": "ge", "expected": 1},
            {"kind": "clean"}]}),
    ]
    capture_id = None
    for name, arguments in steps:
        tool = tool_by_name(name)
        if capture_id and name not in ("doctor", "open_capture"):
            arguments.setdefault("capture_id", capture_id)
        result = tool.handler(router, arguments)
        if name == "open_capture":
            capture_id = result["capture_id"]
        print("== %s ==" % name)
        print(json.dumps(result, indent=2, default=str)[:1600])
    print("\nDemo complete (synthetic backend; evidence labels say so).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
