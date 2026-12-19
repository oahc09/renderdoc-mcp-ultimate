"""Locate a RenderDoc installation, its Python module and renderdoccmd.

Search order: explicit env (RENDERDOC_PATH, RENDERDOC_MODULE_PATH,
RENDERDOC_CMD, RENDERDOC_PYTHON), PATH, then well-known install dirs.
Nothing is downloaded and no binaries are bundled.
"""
import glob
import os
import shutil
import sys

COMMON_DIRS = [
    r"C:\Program Files\RenderDoc",
    r"C:\Program Files (x86)\RenderDoc",
    "/usr/lib/renderdoc",
    "/usr/local/lib/renderdoc",
    "/opt/renderdoc",
    os.path.expanduser("~/renderdoc"),
]


def _exe_names():
    if sys.platform.startswith("win"):
        return ["renderdoccmd.exe", "qrenderdoc.exe"]
    return ["renderdoccmd", "qrenderdoc"]


def find_renderdoc():
    """Return dict with install_dir, module_dir, renderdoccmd, qrenderdoc."""
    result = {"install_dir": None, "module_dir": None,
              "renderdoccmd": os.environ.get("RENDERDOC_CMD"),
              "qrenderdoc": None, "python": os.environ.get("RENDERDOC_PYTHON"),
              "searched": []}
    candidates = []
    for env in ("RENDERDOC_PATH", "RENDERDOC_MODULE_PATH"):
        if os.environ.get(env):
            candidates.append(os.environ[env])
    cmd = shutil.which(_exe_names()[0])
    if cmd:
        candidates.append(os.path.dirname(os.path.abspath(cmd)))
        result["renderdoccmd"] = result["renderdoccmd"] or cmd
    candidates.extend(COMMON_DIRS)
    # versioned dirs like /opt/renderdoc-1.47 or ~/RenderDoc_1.47
    for pattern in ("/opt/renderdoc*", os.path.expanduser("~/renderdoc*"),
                    os.path.expanduser("~/RenderDoc*")):
        candidates.extend(sorted(glob.glob(pattern), reverse=True))
    seen = set()
    for cand in candidates:
        if not cand or cand in seen:
            continue
        seen.add(cand)
        result["searched"].append(cand)
        if not os.path.isdir(cand):
            continue
        module = _module_in(cand)
        cmd_path = _exe_in(cand, _exe_names()[0])
        if module or cmd_path:
            result["install_dir"] = cand
            result["module_dir"] = module
            result["renderdoccmd"] = result["renderdoccmd"] or cmd_path
            result["qrenderdoc"] = _exe_in(cand, _exe_names()[1])
            break
    if result["renderdoccmd"] and not result["install_dir"]:
        result["install_dir"] = os.path.dirname(os.path.abspath(result["renderdoccmd"]))
        result["module_dir"] = _module_in(result["install_dir"])
    return result


def _module_in(directory):
    for name in ("renderdoc.pyd", "renderdoc.so"):
        if os.path.isfile(os.path.join(directory, name)):
            return directory
    for sub in ("pymodules", "lib", "python"):
        path = os.path.join(directory, sub)
        if os.path.isdir(path):
            for name in ("renderdoc.pyd", "renderdoc.so"):
                if os.path.isfile(os.path.join(path, name)):
                    return path
    # renderdoc.cpython-38-x86_64-linux-gnu.so style
    for path in glob.glob(os.path.join(directory, "renderdoc*.so")) + \
            glob.glob(os.path.join(directory, "renderdoc*.pyd")):
        return directory
    return None


def _exe_in(directory, name):
    path = os.path.join(directory, name)
    return path if os.path.isfile(path) else None


def extension_dir():
    """qrenderdoc user extensions directory for this OS."""
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or os.path.expanduser("~/AppData/Roaming")
        return os.path.join(base, "qrenderdoc", "extensions")
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/qrenderdoc/extensions")
    xdg = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(xdg, "qrenderdoc", "extensions")


def registry_dir():
    """Where live bridge instances publish themselves (token files, 0600)."""
    override = os.environ.get("RENDERDOC_MCP_REGISTRY")
    if override:
        return override
    return os.path.join(os.path.expanduser("~"), ".renderdoc-mcp-ultimate", "instances")
