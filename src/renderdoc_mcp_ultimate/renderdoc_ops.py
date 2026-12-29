# -*- coding: utf-8 -*-
"""RenderDoc replay operations shared by the headless worker and the
qrenderdoc extension. Python 3.8 compatible (RenderDoc bundled interpreter).

Every op takes (state, params) and returns JSON-able data via jsonable.py.
Ops raise OpError with a stable code; callers turn that into tool errors.
Original implementation against the public RenderDoc Python API (v1.47).
"""
import base64
import io
import os
import sys
import time
import traceback
import uuid

try:
    from jsonable import to_jsonable, flag_names
except ImportError:  # package import
    from .jsonable import to_jsonable, flag_names


class OpError(Exception):
    def __init__(self, code, message, hint=None):
        Exception.__init__(self, message)
        self.code = code
        self.message = message
        self.hint = hint

    def to_dict(self):
        d = {"code": self.code, "message": self.message}
        if self.hint:
            d["hint"] = self.hint
        return d


class Session(object):
    def __init__(self, capture_id, path, cap_file, controller):
        self.capture_id = capture_id
        self.path = path
        self.cap_file = cap_file
        self.controller = controller
        self.current_event = None
        # canonical original id str -> native replacement ResourceId.
        # Native ids are kept because BuildTargetShader results are not in
        # GetResources(), so string ids cannot be re-resolved on v1.47.
        self.replacements = {}
        self.opened_at = time.time()
        self._actions = None
        self._resources = None


class State(object):
    """Process-wide state for one worker / one qrenderdoc window."""

    def __init__(self, rd=None, live_context=None):
        self.rd = rd
        self.live_context = live_context  # qrenderdoc CaptureContext or None
        self.sessions = {}
        self.replay_initialised = False

    def require_rd(self):
        if self.rd is None:
            try:
                import renderdoc as rd
                self.rd = rd
            except Exception as exc:
                raise OpError("renderdoc_unavailable",
                              "renderdoc Python module is not importable: %s" % exc,
                              "Install RenderDoc and set RENDERDOC_PATH / RENDERDOC_PYTHON, "
                              "or use the live qrenderdoc bridge. Run the doctor tool.")
        return self.rd

    def ensure_replay(self):
        rd = self.require_rd()
        if not self.replay_initialised and self.live_context is None:
            rd.InitialiseReplay(rd.GlobalEnvironment(), [])
            self.replay_initialised = True
        return rd

    def session(self, params):
        cid = params.get("capture_id")
        if cid and cid in self.sessions:
            return self.sessions[cid]
        if not cid and len(self.sessions) == 1:
            return list(self.sessions.values())[0]
        if not self.sessions:
            raise OpError("no_capture", "No capture is open.",
                          "Call open_capture first (or attach to a live qrenderdoc window).")
        raise OpError("unknown_capture", "capture_id %r is not open. Open: %s"
                      % (cid, sorted(self.sessions)))


# ---------------------------------------------------------------- helpers

def _result_ok(result, rd):
    try:
        return bool(result.OK())
    except Exception:
        try:
            return result == rd.ResultCode.Succeeded
        except Exception:
            return str(result).lower().find("succeed") >= 0


def _result_msg(result):
    try:
        return str(result.Message())
    except Exception:
        return str(result)


def _enum_by_name(rd, enum_name, value, default=None):
    enum = getattr(rd, enum_name, None)
    if enum is None or value is None:
        return default
    if not isinstance(value, str):
        return value
    for cand in (value, value.capitalize(), value.upper()):
        if hasattr(enum, cand):
            return getattr(enum, cand)
    # case-insensitive scan
    for name in dir(enum):
        if name.lower() == value.lower():
            return getattr(enum, name)
    raise OpError("bad_enum", "%s has no value %r" % (enum_name, value),
                  "Use search_api to list values.")


def _resource_id(rd, value, session=None):
    if value is None:
        raise OpError("bad_params", "resource_id is required")
    if not isinstance(value, (str, int)):
        # Already a native ResourceId object from the backend.
        return value
    # Accept "ResourceId::123", "123", or a name resolved by caller.
    text = str(value).strip()
    if text.startswith("ResourceId::"):
        text = text[len("ResourceId::"):]
    if text.isdigit():
        text = str(int(text))  # canonical form: no leading zeros
    # RenderDoc v1.47 exposes no FromString/int constructor on ResourceId;
    # resolve numeric ids against the real resources enumerated by replay.
    if text.isdigit() and session is not None:
        want = "ResourceId::" + text
        for res in _resources(None, session):
            if str(res.resourceId) == want:
                return res.resourceId
    try:
        return rd.ResourceId.FromString("ResourceId::" + text)
    except Exception:
        pass
    try:
        return rd.ResourceId(int(text))
    except Exception:
        raise OpError("bad_resource_id", "Cannot parse resource id %r" % value,
                      "Pass an id listed by list_resources, or use resource_name.")


def _subresource(rd, params):
    sub = rd.Subresource()
    for field, key in (("mip", "mip"), ("slice", "slice"), ("sample", "sample")):
        if params.get(key) is not None:
            try:
                setattr(sub, field, int(params[key]))
            except Exception:
                pass
    return sub


def _actions(state, session):
    if session._actions is None:
        session._actions = _flatten_actions(state, session)
    return session._actions


def _action_name(state, session, action):
    for attr in ("customName", "name"):
        value = getattr(action, attr, None)
        if value:
            return str(value)
    try:
        events = action.events
        if events:
            sd = session.controller.GetStructuredFile()
            chunk = sd.chunks[events[0].chunkIndex]
            return str(chunk.name)
    except Exception:
        pass
    return ""


def _flatten_actions(state, session):
    out = []

    def walk(action, depth, marker_path):
        flags = flag_names(getattr(action, "flags", ""))
        name = _action_name(state, session, action)
        is_marker = any("Marker" in f for f in flags)
        entry = {
            "event_id": int(getattr(action, "eventId", 0)),
            "action_id": int(getattr(action, "actionId", 0)),
            "name": name,
            "flags": flags,
            "depth": depth,
            "marker_path": list(marker_path),
            "num_indices": int(getattr(action, "numIndices", 0) or 0),
            "num_instances": int(getattr(action, "numInstances", 0) or 0),
            "children": len(getattr(action, "children", []) or []),
        }
        for field in ("drawIndex", "indexOffset", "vertexOffset", "instanceOffset"):
            if hasattr(action, field):
                try:
                    entry[field] = int(getattr(action, field))
                except Exception:
                    pass
        for field in ("dispatchDimension", "dispatchThreadsDimension"):
            if hasattr(action, field):
                entry[field] = to_jsonable(getattr(action, field))
        out.append(entry)
        child_path = marker_path + [name] if (is_marker and name) else marker_path
        for child in getattr(action, "children", []) or []:
            walk(child, depth + 1, child_path)

    for root in session.controller.GetRootActions():
        walk(root, 0, [])
    return out


def _is_draw(entry):
    return any(f in entry["flags"] for f in ("Drawcall", "Dispatch", "MeshDispatch", "RayDispatch")) \
        or entry["num_indices"] > 0


def _paginate(items, params, default_limit=100, max_limit=1000):
    limit = int(params.get("limit") or default_limit)
    limit = max(1, min(limit, max_limit))
    offset = max(0, int(params.get("offset") or 0))
    page = items[offset:offset + limit]
    return page, {"total": len(items), "offset": offset, "limit": limit,
                  "returned": len(page), "has_more": offset + len(page) < len(items)}


def _set_event(state, session, event_id, force=False):
    if event_id is None:
        return session.current_event
    event_id = int(event_id)
    session.controller.SetFrameEvent(event_id, bool(force))
    session.current_event = event_id
    return event_id


def _resources(state, session):
    if session._resources is None:
        session._resources = session.controller.GetResources()
    return session._resources


def _resource_name(session, rid_str):
    for res in _resources(None, session):
        if str(res.resourceId) == rid_str:
            return str(getattr(res, "name", "") or "")
    return ""


def _resolve_resource(state, session, params):
    rd = state.require_rd()
    value = params.get("resource_id") or params.get("texture_id") or params.get("buffer_id")
    if value is None and params.get("resource_name"):
        needle = str(params["resource_name"]).lower()
        matches = [r for r in _resources(state, session)
                   if needle in str(getattr(r, "name", "")).lower()]
        if not matches:
            raise OpError("not_found", "No resource named like %r" % params["resource_name"])
        if len(matches) > 1:
            raise OpError("ambiguous", "%d resources match %r; pass resource_id. First: %s"
                          % (len(matches), params["resource_name"],
                             [str(m.resourceId) for m in matches[:8]]))
        return matches[0].resourceId
    return _resource_id(rd, value, session)


def _stage(rd, params, default="Pixel"):
    return _enum_by_name(rd, "ShaderStage", params.get("stage") or default)


def _pipeline_object_id(session):
    try:
        ps = session.controller.GetPipelineState()
        for method in ("GetGraphicsPipelineObject", "GetComputePipelineObject", "GetPipelineObject"):
            if hasattr(ps, method):
                rid = getattr(ps, method)()
                if rid is not None and str(rid) not in ("ResourceId::0", "0"):
                    return rid
    except Exception:
        pass
    return None


def _bound_shader(state, session, params):
    """Return (stage, shader_id, entry_point_name, reflection)."""
    rd = state.require_rd()
    stage = _stage(rd, params)
    ps = session.controller.GetPipelineState()
    shader_id = None
    entry = params.get("entry_point") or ""
    if params.get("resource_id"):
        shader_id = _resource_id(rd, params["resource_id"], session)
    else:
        try:
            shader_id = ps.GetShader(stage)
        except Exception as exc:
            raise OpError("no_shader", "No shader bound at stage %s: %s" % (stage, exc))
        if not entry:
            try:
                entry = str(ps.GetShaderEntryPoint(stage))
            except Exception:
                entry = ""
    if shader_id is None or str(shader_id) in ("ResourceId::0", "0"):
        raise OpError("no_shader", "No shader bound at stage %s at event %s"
                      % (stage, session.current_event))
    refl = None
    pipeline = _pipeline_object_id(session)
    entry_obj = None
    try:
        entry_obj = rd.ShaderEntryPoint(entry, stage)
    except Exception:
        entry_obj = entry
    for pipe in (pipeline, shader_id):
        try:
            refl = session.controller.GetShader(pipe, shader_id, entry_obj)
            if refl is not None:
                break
        except Exception:
            continue
    return stage, shader_id, entry, refl


# ---------------------------------------------------------------- ops

def op_info(state, params):
    rd = state.require_rd()
    version = None
    for attr in ("GetVersionString", "GetVersionNumber"):
        if hasattr(rd, attr):
            try:
                version = str(getattr(rd, attr)())
                break
            except Exception:
                pass
    return {"renderdoc_version": version, "python": sys.version.split()[0],
            "live": state.live_context is not None,
            "open_captures": sorted(state.sessions),
            "evidence": "measured"}


def op_open_capture(state, params):
    rd = state.ensure_replay()
    path = params.get("path")
    if not path or not os.path.isfile(path):
        raise OpError("file_not_found", "Capture file not found: %r" % path)
    cap = rd.OpenCaptureFile()
    result = cap.OpenFile(path, "", None)
    if not _result_ok(result, rd):
        raise OpError("open_failed", _result_msg(result))
    try:
        support = cap.LocalReplaySupport()
    except Exception:
        support = None
    opts = rd.ReplayOptions()
    if params.get("api_validation") is not None:
        try:
            opts.apiValidation = bool(params["api_validation"])
        except Exception:
            pass
    if params.get("optimisation"):
        level = _enum_by_name(rd, "ReplayOptimisationLevel", params["optimisation"], None)
        if level is not None:
            try:
                opts.optimisation = level
            except Exception:
                pass
    result, controller = cap.OpenCapture(opts, None)
    if not _result_ok(result, rd) or controller is None:
        try:
            cap.Shutdown()
        except Exception:
            pass
        raise OpError("replay_failed", _result_msg(result),
                      "The capture may need a matching GPU/driver or a remote server. "
                      "Try list_targets / remote replay.")
    capture_id = params.get("capture_id") or ("cap-" + uuid.uuid4().hex[:8])
    session = Session(capture_id, os.path.abspath(path), cap, controller)
    state.sessions[capture_id] = session
    if params.get("fake_markers"):
        try:
            controller.AddFakeMarkers()
            session._actions = None
        except Exception:
            pass
    summary = _capture_summary(state, session)
    summary["local_replay_support"] = to_jsonable(support)
    return summary


def _capture_summary(state, session):
    c = session.controller
    out = {"capture_id": session.capture_id, "path": session.path,
           "current_event": session.current_event, "evidence": "measured"}
    for key, fn in (("api", lambda: c.GetAPIProperties()),
                    ("frame", lambda: c.GetFrameInfo())):
        try:
            out[key] = to_jsonable(fn())
        except Exception as exc:
            out[key] = {"error": str(exc)}
    try:
        actions = _actions(state, session)
        out["counts"] = {
            "actions": len(actions),
            "draws": sum(1 for a in actions if _is_draw(a)),
            "resources": len(_resources(state, session)),
            "textures": len(c.GetTextures()),
            "buffers": len(c.GetBuffers()),
        }
        out["max_event_id"] = max([a["event_id"] for a in actions] or [0])
    except Exception as exc:
        out["counts_error"] = str(exc)
    try:
        out["fatal_error"] = _result_msg(c.GetFatalErrorStatus())
    except Exception:
        pass
    return out


def op_close_capture(state, params):
    session = state.session(params)
    for original in list(session.replacements):
        try:
            session.controller.RemoveReplacement(_resource_id(state.require_rd(), original, session))
        except Exception:
            pass
    try:
        session.controller.Shutdown()
    except Exception:
        pass
    try:
        session.cap_file.Shutdown()
    except Exception:
        pass
    del state.sessions[session.capture_id]
    return {"closed": session.capture_id}


def op_capture_status(state, params):
    if params.get("capture_id") or state.sessions:
        return _capture_summary(state, state.session(params))
    return {"open_captures": [], "live": state.live_context is not None}


def op_capture_info(state, params):
    """Cheap metadata via CaptureFile, without starting replay."""
    rd = state.ensure_replay()
    path = params.get("path")
    session = None
    if not path:
        session = state.session(params)
        path = session.path
        cap = session.cap_file
    else:
        if not os.path.isfile(path):
            raise OpError("file_not_found", "Capture file not found: %r" % path)
        cap = rd.OpenCaptureFile()
        result = cap.OpenFile(path, "", None)
        if not _result_ok(result, rd):
            raise OpError("open_failed", _result_msg(result))
    try:
        info = {"path": os.path.abspath(path), "size_bytes": os.path.getsize(path),
                "evidence": "measured"}
        for name in dir(cap):
            if name.startswith(("_", "Shutdown", "Open", "Convert", "Write", "Embed",
                                "Remove", "Init", "GetResolve", "GetSectionContents")):
                continue
            attr = getattr(cap, name, None)
            if not callable(attr):
                continue
            try:
                info[name] = to_jsonable(attr())
            except Exception:
                pass
        sections = []
        try:
            for i in range(cap.GetSectionCount()):
                sections.append(to_jsonable(cap.GetSectionProperties(i)))
        except Exception:
            pass
        info["sections"] = sections
        return info
    finally:
        if session is None:
            try:
                cap.Shutdown()
            except Exception:
                pass


def op_list_events(state, params):
    session = state.session(params)
    actions = _actions(state, session)
    kind = params.get("kind") or "all"
    if kind == "draws":
        actions = [a for a in actions if _is_draw(a)]
    elif kind == "markers":
        actions = [a for a in actions if any("Marker" in f for f in a["flags"])]
    if params.get("marker"):
        needle = str(params["marker"]).lower()
        actions = [a for a in actions
                   if any(needle in m.lower() for m in a["marker_path"])
                   or needle in a["name"].lower()]
    if params.get("min_event") is not None:
        actions = [a for a in actions if a["event_id"] >= int(params["min_event"])]
    if params.get("max_event") is not None:
        actions = [a for a in actions if a["event_id"] <= int(params["max_event"])]
    page, meta = _paginate(actions, params)
    return {"events": page, "page": meta, "evidence": "measured"}


def op_get_event(state, params):
    session = state.session(params)
    event_id = int(params["event_id"])
    for entry in _actions(state, session):
        if entry["event_id"] == event_id:
            out = dict(entry)
            # structured chunk detail for the API call itself
            try:
                sd = session.controller.GetStructuredFile()
                for root in session.controller.GetRootActions():
                    found = _find_action(root, event_id)
                    if found is not None:
                        out["api_events"] = []
                        for ev in getattr(found, "events", []) or []:
                            chunk = sd.chunks[ev.chunkIndex]
                            out["api_events"].append({
                                "chunk": str(chunk.name),
                                "data": to_jsonable(getattr(chunk, "data", None),
                                                    max_items=60)})
                        break
            except Exception as exc:
                out["api_events_error"] = str(exc)
            return out
    raise OpError("not_found", "event_id %d not in capture" % event_id)


def _find_action(action, event_id):
    if int(getattr(action, "eventId", -1)) == event_id:
        return action
    for child in getattr(action, "children", []) or []:
        found = _find_action(child, event_id)
        if found is not None:
            return found
    return None


def op_find_events(state, params):
    session = state.session(params)
    actions = _actions(state, session)
    query = str(params.get("query") or "").lower()
    matches = []
    if query:
        matches = [a for a in actions if query in a["name"].lower()
                   or any(query in m.lower() for m in a["marker_path"])]
    # Reverse lookup by resource/shader/texture usage
    if params.get("resource_id") or params.get("resource_name"):
        rid = _resolve_resource(state, session, params)
        usage = session.controller.GetUsage(rid)
        used_events = set()
        usage_list = []
        for u in usage:
            eid = int(getattr(u, "eventId", 0))
            used_events.add(eid)
            usage_list.append({"event_id": eid,
                               "usage": to_jsonable(getattr(u, "usage", None))})
        by_id = dict((a["event_id"], a) for a in actions)
        matches = [by_id[e] for e in sorted(used_events) if e in by_id]
        page, meta = _paginate(matches, params)
        return {"events": page, "page": meta, "usage": usage_list[:200],
                "resource_id": str(rid), "evidence": "measured"}
    page, meta = _paginate(matches, params)
    return {"events": page, "page": meta, "evidence": "measured"}


def op_set_event(state, params):
    session = state.session(params)
    event_id = _set_event(state, session, params["event_id"], params.get("force"))
    entry = [a for a in _actions(state, session) if a["event_id"] == event_id]
    return {"current_event": event_id, "action": entry[0] if entry else None}


def _passes(state, session):
    actions = _actions(state, session)
    passes = []
    # Marker regions at any depth that contain draws become passes; fall back
    # to grouping by top-level marker path, then to a single frame pass.
    groups = {}
    order = []
    for a in actions:
        key = a["marker_path"][0] if a["marker_path"] else "(frame)"
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(a)
    for key in order:
        group = groups[key]
        draws = [a for a in group if _is_draw(a)]
        if not draws and len(order) > 1:
            continue
        passes.append({
            "name": key,
            "first_event": min(a["event_id"] for a in group),
            "last_event": max(a["event_id"] for a in group),
            "draws": len(draws),
            "triangles_estimate": sum(a["num_indices"] // 3 * max(1, a["num_instances"])
                                      for a in draws),
            "markers": sorted(set(m for a in group for m in a["marker_path"])),
        })
    return passes


def op_frame_overview(state, params):
    session = state.session(params)
    actions = _actions(state, session)
    draws = [a for a in actions if _is_draw(a)]
    textures = session.controller.GetTextures()
    buffers = session.controller.GetBuffers()
    def tex_bytes(t):
        try:
            return int(t.byteSize)
        except Exception:
            return 0
    overview = _capture_summary(state, session)
    overview.update({
        "passes": _passes(state, session),
        "top_draws_by_indices": sorted(draws, key=lambda a: -a["num_indices"])[:10],
        "memory": {
            "texture_bytes": sum(tex_bytes(t) for t in textures),
            "buffer_bytes": sum(int(getattr(b, "length", 0) or 0) for b in buffers),
            "largest_textures": sorted(
                [{"resource_id": str(t.resourceId), "name": _resource_name(session, str(t.resourceId)),
                  "width": int(getattr(t, "width", 0) or 0),
                  "height": int(getattr(t, "height", 0) or 0),
                  "format": to_jsonable(getattr(t, "format", None)),
                  "bytes": tex_bytes(t)} for t in textures],
                key=lambda t: -t["bytes"])[:10],
        },
        "evidence": "measured",
    })
    return overview


def op_list_passes(state, params):
    session = state.session(params)
    return {"passes": _passes(state, session), "evidence": "derived",
            "note": "Passes derived from marker regions; use get_pass for attachments."}


def op_get_pass(state, params):
    session = state.session(params)
    passes = _passes(state, session)
    name = params.get("name")
    chosen = None
    for p in passes:
        if name is None or p["name"] == name or name.lower() in p["name"].lower():
            chosen = p
            break
    if chosen is None:
        raise OpError("not_found", "No pass matching %r. Passes: %s"
                      % (name, [p["name"] for p in passes]))
    _set_event(state, session, chosen["last_event"])
    out = dict(chosen)
    out["outputs_at_last_event"] = _outputs(state, session)
    _set_event(state, session, chosen["first_event"])
    out["outputs_at_first_event"] = _outputs(state, session)
    out["evidence"] = "measured"
    return out


def _outputs(state, session):
    ps = session.controller.GetPipelineState()
    result = {}
    for method in ("GetOutputTargets", "GetDepthTarget", "GetColourOutputs",
                   "GetColorOutputs"):
        if hasattr(ps, method):
            try:
                result[method] = to_jsonable(getattr(ps, method)())
            except Exception as exc:
                result[method] = {"error": str(exc)}
    return result


def op_pipeline_state(state, params):
    session = state.session(params)
    _set_event(state, session, params.get("event_id"))
    detail = params.get("detail") or "summary"
    ps = session.controller.GetPipelineState()
    out = {"event_id": session.current_event, "evidence": "measured"}
    # Common PipeState: call zero-arg getters, serialize bounded.
    common = {}
    for name in dir(ps):
        if name.startswith("_") or not (name.startswith("Get") or name.startswith("Is")):
            continue
        attr = getattr(ps, name, None)
        if not callable(attr):
            continue
        try:
            common[name] = to_jsonable(attr(), max_items=64 if detail == "summary" else 200)
        except TypeError:
            continue  # needs arguments (per-stage getters handled below)
        except Exception as exc:
            common[name] = {"error": str(exc)[:200]}
    out["common"] = common
    # Per-stage shaders
    rd = state.require_rd()
    stages = {}
    for stage_name in ("Vertex", "Hull", "Domain", "Geometry", "Pixel", "Compute",
                       "Task", "Mesh", "RayGen", "Intersection", "AnyHit",
                       "ClosestHit", "Miss", "Callable"):
        stage = getattr(rd.ShaderStage, stage_name, None)
        if stage is None:
            continue
        try:
            sid = ps.GetShader(stage)
        except Exception:
            continue
        if sid is None or str(sid) in ("ResourceId::0", "0"):
            continue
        entry = ""
        try:
            entry = str(ps.GetShaderEntryPoint(stage))
        except Exception:
            pass
        stages[stage_name] = {"shader_id": str(sid), "entry_point": entry,
                              "name": _resource_name(session, str(sid))}
    out["shaders"] = stages
    if detail == "full":
        api = session.controller.GetAPIProperties()
        api_name = str(getattr(api, "pipelineType", ""))
        method = {"Vulkan": "GetVulkanPipelineState", "D3D11": "GetD3D11PipelineState",
                  "D3D12": "GetD3D12PipelineState", "OpenGL": "GetGLPipelineState",
                  "OpenGLES": "GetGLPipelineState"}.get(api_name)
        if method and hasattr(session.controller, method):
            try:
                out["api_specific"] = to_jsonable(
                    getattr(session.controller, method)(), max_items=120)
                out["api_specific_kind"] = api_name
            except Exception as exc:
                out["api_specific_error"] = str(exc)
    return out


def op_bindings(state, params):
    session = state.session(params)
    _set_event(state, session, params.get("event_id"))
    rd = state.require_rd()
    ps = session.controller.GetPipelineState()
    out = {"event_id": session.current_event, "evidence": "measured", "stages": {}}
    stage_names = [params["stage"]] if params.get("stage") else \
        ["Vertex", "Hull", "Domain", "Geometry", "Pixel", "Compute", "Task", "Mesh"]
    for stage_name in stage_names:
        stage = _enum_by_name(rd, "ShaderStage", stage_name, None)
        if stage is None:
            continue
        stage_out = {}
        for method in ("GetConstantBlocks", "GetReadOnlyResources",
                       "GetReadWriteResources", "GetSamplers",
                       "GetShaderResourceBindings"):
            if hasattr(ps, method):
                try:
                    stage_out[method] = to_jsonable(getattr(ps, method)(stage),
                                                    max_items=96)
                except Exception as exc:
                    stage_out[method] = {"error": str(exc)[:200]}
        if stage_out:
            out["stages"][stage_name] = stage_out
    try:
        out["descriptor_access"] = to_jsonable(
            session.controller.GetDescriptorAccess(), max_items=128)
    except Exception as exc:
        out["descriptor_access_error"] = str(exc)
    return out


def op_descriptors(state, params):
    session = state.session(params)
    _set_event(state, session, params.get("event_id"))
    mode = params.get("mode") or "stores"
    c = session.controller
    if mode == "stores":
        return {"stores": to_jsonable(c.GetDescriptorStores(), max_items=128),
                "evidence": "measured"}
    if mode == "access":
        return {"access": to_jsonable(c.GetDescriptorAccess(), max_items=256),
                "evidence": "measured"}
    rd = state.require_rd()
    store = _resolve_resource(state, session, params)
    ranges = []
    for r in params.get("ranges") or [{"offset": 0, "count": 64}]:
        dr = rd.DescriptorRange()
        for field in ("offset", "count"):
            if r.get(field) is not None:
                try:
                    setattr(dr, field, int(r[field]))
                except Exception:
                    pass
        ranges.append(dr)
    if mode == "contents":
        return {"descriptors": to_jsonable(c.GetDescriptors(store, ranges), max_items=256),
                "evidence": "measured"}
    if mode == "samplers":
        return {"samplers": to_jsonable(c.GetSamplerDescriptors(store, ranges), max_items=256),
                "evidence": "measured"}
    if mode == "locations":
        return {"locations": to_jsonable(c.GetDescriptorLocations(store, ranges), max_items=256),
                "evidence": "measured"}
    raise OpError("bad_params", "mode must be stores|access|contents|samplers|locations")


def op_vertex_inputs(state, params):
    session = state.session(params)
    _set_event(state, session, params.get("event_id"))
    ps = session.controller.GetPipelineState()
    out = {"event_id": session.current_event, "evidence": "measured"}
    for method in ("GetVertexBuffers", "GetIndexBuffer", "GetVertexInputs",
                   "GetIAPrimitiveTopology", "GetIABufferAccess"):
        if hasattr(ps, method):
            try:
                out[method] = to_jsonable(getattr(ps, method)(), max_items=96)
            except Exception as exc:
                out[method] = {"error": str(exc)[:200]}
    return out


def op_list_shaders(state, params):
    session = state.session(params)
    shaders = []
    for res in _resources(state, session):
        rtype = str(getattr(res, "type", ""))
        if "Shader" in rtype:
            shaders.append({"resource_id": str(res.resourceId),
                            "name": str(getattr(res, "name", "") or ""),
                            "type": rtype})
    page, meta = _paginate(shaders, params)
    return {"shaders": page, "page": meta, "evidence": "measured"}


def _shader_sources(refl, max_chars=60000):
    sources = []
    debug = getattr(refl, "debugInfo", None) if refl is not None else None
    files = getattr(debug, "sourceFiles", None) if debug is not None else None
    for f in files or []:
        contents = str(getattr(f, "contents", "") or "")
        sources.append({"filename": str(getattr(f, "filename", "") or ""),
                        "contents": contents[:max_chars],
                        "truncated": len(contents) > max_chars,
                        "total_chars": len(contents)})
    return sources


def op_get_shader(state, params):
    session = state.session(params)
    _set_event(state, session, params.get("event_id"))
    stage, shader_id, entry, refl = _bound_shader(state, session, params)
    out = {"stage": str(stage), "shader_id": str(shader_id),
           "name": _resource_name(session, str(shader_id)),
           "entry_point": entry, "evidence": "measured"}
    if refl is not None:
        out["reflection"] = to_jsonable(refl, max_items=128)
        out["sources"] = _shader_sources(refl)
        try:
            out["entry_points"] = to_jsonable(
                session.controller.GetShaderEntryPoints(shader_id))
        except Exception:
            pass
    else:
        out["reflection_error"] = "GetShader returned no reflection for this shader"
    return out


def op_disassemble(state, params):
    session = state.session(params)
    _set_event(state, session, params.get("event_id"))
    stage, shader_id, entry, refl = _bound_shader(state, session, params)
    if refl is None:
        raise OpError("no_reflection", "Cannot disassemble without reflection")
    targets = []
    try:
        targets = list(session.controller.GetDisassemblyTargets(True))
    except Exception:
        pass
    target = params.get("target") or ""
    text = session.controller.DisassembleShader(
        _pipeline_object_id(session) or shader_id, refl, target)
    max_chars = int(params.get("max_chars") or 80000)
    return {"stage": str(stage), "shader_id": str(shader_id), "target": target,
            "available_targets": targets,
            "disassembly": str(text)[:max_chars],
            "truncated": len(str(text)) > max_chars,
            "total_chars": len(str(text)), "evidence": "measured"}


def op_search_shaders(state, params):
    session = state.session(params)
    query = str(params.get("query") or "")
    if not query:
        raise OpError("bad_params", "query is required")
    needle = query.lower()
    hits = []
    checked = 0
    for res in _resources(state, session):
        if "Shader" not in str(getattr(res, "type", "")):
            continue
        checked += 1
        if checked > int(params.get("max_shaders") or 200):
            break
        try:
            entries = session.controller.GetShaderEntryPoints(res.resourceId)
        except Exception:
            entries = []
        for entry in entries or [None]:
            try:
                refl = session.controller.GetShader(res.resourceId, res.resourceId, entry)
            except Exception:
                continue
            if refl is None:
                continue
            for src in _shader_sources(refl, max_chars=400000):
                for i, line in enumerate(src["contents"].splitlines()):
                    if needle in line.lower():
                        hits.append({"shader_id": str(res.resourceId),
                                     "name": str(getattr(res, "name", "") or ""),
                                     "file": src["filename"], "line": i + 1,
                                     "text": line.strip()[:300]})
                        if len(hits) >= int(params.get("limit") or 100):
                            return {"hits": hits, "checked_shaders": checked,
                                    "truncated": True, "evidence": "measured"}
    return {"hits": hits, "checked_shaders": checked, "evidence": "measured"}


def op_cbuffer(state, params, reflection=None):
    session = state.session(params)
    _set_event(state, session, params.get("event_id"))
    rd = state.require_rd()
    stage, shader_id, entry, refl = _bound_shader(state, session, params)
    if refl is None:
        raise OpError("no_reflection", "No reflection for bound shader")
    blocks = list(getattr(refl, "constantBlocks", []) or [])
    slot = params.get("slot")
    if slot is None:
        return {"stage": str(stage), "shader_id": str(shader_id),
                "constant_blocks": to_jsonable(blocks, max_items=64),
                "hint": "Pass slot to read variable contents.", "evidence": "measured"}
    slot = int(slot)
    if slot < 0 or slot >= len(blocks):
        raise OpError("bad_params", "slot %d out of range (0..%d)" % (slot, len(blocks) - 1))
    block = blocks[slot]
    if reflection is not None:
        reflection.extend(getattr(block, "variables", []) or [])
    buffer_id = None
    offset = int(params.get("offset") or 0)
    length = int(params.get("length") or 0)
    # Find the bound buffer for this slot via PipeState if possible.
    ps = session.controller.GetPipelineState()
    for method in ("GetConstantBlock", "GetConstantBlocks"):
        if hasattr(ps, method):
            try:
                bound = getattr(ps, method)(stage, slot, 0) if method == "GetConstantBlock" \
                    else getattr(ps, method)(stage)[slot]
                descriptor = getattr(bound, "descriptor", bound)
                buffer_id = getattr(descriptor, "resource", None) or \
                    getattr(descriptor, "buffer", None)
                if not offset:
                    offset = int(getattr(descriptor, "byteOffset", 0) or 0)
                if not length:
                    length = int(getattr(descriptor, "byteSize", 0) or 0)
                break
            except Exception:
                continue
    if buffer_id is None:
        buffer_id = shader_id  # non-buffer-backed blocks ignore the buffer arg
    variables = session.controller.GetCBufferVariableContents(
        _pipeline_object_id(session) or shader_id, shader_id, stage, entry,
        slot, buffer_id, offset, length)
    return {"stage": str(stage), "shader_id": str(shader_id), "slot": slot,
            "block": to_jsonable(block, max_items=64),
            "buffer_id": str(buffer_id), "offset": offset, "length": length,
            "variables": to_jsonable(variables, max_items=256),
            "evidence": "measured"}


def op_list_resources(state, params):
    session = state.session(params)
    kind = (params.get("kind") or "all").lower()
    if kind == "textures":
        items = [dict(to_jsonable(t, max_items=32),
                      resource_id=str(t.resourceId),
                      name=_resource_name(session, str(t.resourceId)))
                 for t in session.controller.GetTextures()]
    elif kind == "buffers":
        items = [dict(to_jsonable(b, max_items=32),
                      resource_id=str(b.resourceId),
                      name=_resource_name(session, str(b.resourceId)))
                 for b in session.controller.GetBuffers()]
    else:
        # ResourceDescription proxies degrade to strings under to_jsonable;
        # build explicit dicts so ids/names survive (frame_graph needs them).
        items = [{"resource_id": str(r.resourceId),
                  "name": str(getattr(r, "name", "") or ""),
                  "type": str(getattr(r, "type", ""))}
                 for r in _resources(state, session)]
        if kind != "all":
            items = [i for i in items if kind in i["type"].lower()]
    if params.get("query"):
        needle = str(params["query"]).lower()
        items = [i for i in items if needle in str(i.get("name", "")).lower()]
    page, meta = _paginate(items, params)
    return {"resources": page, "page": meta, "kind": kind, "evidence": "measured"}


def op_resource_info(state, params):
    session = state.session(params)
    rid = _resolve_resource(state, session, params)
    out = {"resource_id": str(rid), "evidence": "measured"}
    for res in _resources(state, session):
        if str(res.resourceId) == str(rid):
            out["description"] = to_jsonable(res, max_items=64)
            break
    for t in session.controller.GetTextures():
        if str(t.resourceId) == str(rid):
            out["texture"] = to_jsonable(t, max_items=64)
            break
    for b in session.controller.GetBuffers():
        if str(b.resourceId) == str(rid):
            out["buffer"] = to_jsonable(b, max_items=64)
            break
    return out


def op_resource_usage(state, params):
    session = state.session(params)
    rid = _resolve_resource(state, session, params)
    usage = session.controller.GetUsage(rid)
    items = [{"event_id": int(getattr(u, "eventId", 0)),
              "usage": to_jsonable(getattr(u, "usage", None))} for u in usage]
    page, meta = _paginate(items, params, default_limit=200)
    return {"resource_id": str(rid), "usage": page, "page": meta, "evidence": "measured"}


def op_texture_stats(state, params):
    session = state.session(params)
    _set_event(state, session, params.get("event_id"))
    rd = state.require_rd()
    rid = _resolve_resource(state, session, params)
    sub = _subresource(rd, params)
    type_cast = _enum_by_name(rd, "CompType", params.get("type_cast") or "Typeless")
    minmax = session.controller.GetMinMax(rid, sub, type_cast)
    out = {"resource_id": str(rid), "min": to_jsonable(minmax[0]),
           "max": to_jsonable(minmax[1]), "evidence": "measured"}
    if params.get("histogram"):
        def comp(v):
            for attr in ("floatValue", "uintValue", "intValue"):
                values = getattr(v, attr, None)
                if values:
                    return float(values[0])
            return 0.0
        lo = float(params.get("histogram_min", comp(minmax[0])))
        hi = float(params.get("histogram_max", comp(minmax[1])))
        if hi <= lo:
            hi = lo + 1.0
        channels = params.get("channels") or [True, True, True, True]
        out["histogram"] = list(session.controller.GetHistogram(
            rid, sub, type_cast, lo, hi, tuple(bool(c) for c in channels)))
        out["histogram_range"] = [lo, hi]
    return out


def op_pick_pixel(state, params):
    session = state.session(params)
    _set_event(state, session, params.get("event_id"))
    rd = state.require_rd()
    rid = _resolve_resource(state, session, params)
    value = session.controller.PickPixel(
        rid, int(params["x"]), int(params["y"]), _subresource(rd, params),
        _enum_by_name(rd, "CompType", params.get("type_cast") or "Typeless"))
    return {"resource_id": str(rid), "x": int(params["x"]), "y": int(params["y"]),
            "value": to_jsonable(value), "evidence": "measured"}


def op_sample_region(state, params):
    session = state.session(params)
    _set_event(state, session, params.get("event_id"))
    rd = state.require_rd()
    rid = _resolve_resource(state, session, params)
    x0, y0 = int(params.get("x") or 0), int(params.get("y") or 0)
    width = min(int(params.get("width") or 8), 64)
    height = min(int(params.get("height") or 8), 64)
    sub = _subresource(rd, params)
    type_cast = _enum_by_name(rd, "CompType", params.get("type_cast") or "Typeless")
    rows = []
    for y in range(y0, y0 + height):
        row = []
        for x in range(x0, x0 + width):
            try:
                row.append(to_jsonable(session.controller.PickPixel(rid, x, y, sub, type_cast)))
            except Exception as exc:
                row.append({"error": str(exc)[:120]})
        rows.append(row)
    return {"resource_id": str(rid), "x": x0, "y": y0, "width": width,
            "height": height, "pixels": rows, "evidence": "measured"}


def op_read_buffer(state, params):
    session = state.session(params)
    _set_event(state, session, params.get("event_id"))
    rid = _resolve_resource(state, session, params)
    offset = int(params.get("offset") or 0)
    length = int(params.get("length") or 0)
    data = session.controller.GetBufferData(rid, offset, length)
    max_bytes = int(params.get("max_bytes") or 262144)
    return {"resource_id": str(rid), "offset": offset,
            "data": to_jsonable(bytes(data), max_bytes=max_bytes),
            "evidence": "measured"}


def op_read_texture(state, params):
    session = state.session(params)
    _set_event(state, session, params.get("event_id"))
    rd = state.require_rd()
    rid = _resolve_resource(state, session, params)
    if params.get("save_path"):
        return _save_texture(state, session, rid, params)
    data = session.controller.GetTextureData(rid, _subresource(rd, params))
    max_bytes = int(params.get("max_bytes") or 262144)
    return {"resource_id": str(rid),
            "data": to_jsonable(bytes(data), max_bytes=max_bytes),
            "note": "Raw subresource bytes; pass save_path for PNG/DDS/EXR via SaveTexture.",
            "evidence": "measured"}


def _save_texture(state, session, rid, params):
    rd = state.require_rd()
    save = rd.TextureSave()
    fields = {"resourceId": rid, "mip": int(params.get("mip") or 0),
              "slice": int(params.get("slice") or 0),
              "sample": int(params.get("sample") or 0)}
    for field, value in fields.items():
        try:
            setattr(save, field, value)
        except Exception:
            pass
    fmt = (params.get("format") or os.path.splitext(params["save_path"])[1].lstrip(".")
           or "png").upper()
    file_type = _enum_by_name(rd, "FileType", fmt, None)
    if file_type is not None:
        for field in ("destType", "type"):
            try:
                setattr(save, field, file_type)
                break
            except Exception:
                continue
    for field, key in (("alpha", "alpha"), ("jpegQuality", "jpeg_quality")):
        if params.get(key) is not None:
            try:
                setattr(save, field, params[key])
            except Exception:
                pass
    path = os.path.abspath(params["save_path"])
    parent = os.path.dirname(path)
    if parent and not os.path.isdir(parent):
        os.makedirs(parent)
    result = session.controller.SaveTexture(save, path)
    if not _result_ok(result, rd):
        raise OpError("save_failed", _result_msg(result))
    return {"saved": path, "size_bytes": os.path.getsize(path),
            "resource_id": str(rid), "evidence": "measured"}


def op_post_vs(state, params):
    session = state.session(params)
    _set_event(state, session, params.get("event_id"))
    rd = state.require_rd()
    stage = _enum_by_name(rd, "MeshDataStage", params.get("stage") or "VSOut")
    fmt = session.controller.GetPostVSData(int(params.get("instance") or 0),
                                           int(params.get("view") or 0), stage)
    out = {"stage": str(stage), "format": to_jsonable(fmt, max_items=64),
           "evidence": "measured"}
    if params.get("include_data"):
        for key in ("vertexBuffer", "indexBuffer"):
            buf = getattr(fmt, key, None)
            rid = getattr(buf, "resourceId", None) if buf is not None else None
            if rid is not None and str(rid) not in ("ResourceId::0", "0"):
                offset = int(getattr(buf, "byteOffset", 0) or 0)
                length = int(getattr(buf, "byteSize", 0) or 0)
                data = session.controller.GetBufferData(rid, offset, length)
                out[key + "_data"] = to_jsonable(bytes(data),
                                                 max_bytes=int(params.get("max_bytes") or 262144))
    return out


def op_pixel_history(state, params):
    session = state.session(params)
    _set_event(state, session, params.get("event_id"))
    rd = state.require_rd()
    rid = _resolve_resource(state, session, params)
    history = session.controller.PixelHistory(
        rid, int(params["x"]), int(params["y"]), _subresource(rd, params),
        _enum_by_name(rd, "CompType", params.get("type_cast") or "Typeless"))
    items = []
    for h in history:
        item = to_jsonable(h, max_items=64)
        # Passed() is a method, omitted by the generic attribute serializer.
        if callable(getattr(h, "Passed", None)):
            item["passed"] = bool(h.Passed())
        items.append(item)
    page, meta = _paginate(items, params, default_limit=100)
    return {"resource_id": str(rid), "x": int(params["x"]), "y": int(params["y"]),
            "modifications": page, "page": meta, "evidence": "measured"}


def op_debug_shader(state, params):
    session = state.session(params)
    _set_event(state, session, params.get("event_id"))
    rd = state.require_rd()
    kind = params.get("kind") or "pixel"
    c = session.controller
    if kind == "pixel":
        inputs = rd.DebugPixelInputs()
        for field, key in (("sample", "sample"), ("primitive", "primitive"),
                           ("view", "view")):
            if params.get(key) is not None:
                try:
                    setattr(inputs, field, int(params[key]))
                except Exception:
                    pass
        trace = c.DebugPixel(int(params["x"]), int(params["y"]), inputs)
    elif kind == "vertex":
        trace = c.DebugVertex(int(params.get("vertex_id") or 0),
                              int(params.get("instance_id") or 0),
                              int(params.get("index") or params.get("vertex_id") or 0),
                              int(params.get("view") or 0))
    elif kind == "thread":
        trace = c.DebugThread(tuple(params.get("group") or [0, 0, 0]),
                              tuple(params.get("thread") or [0, 0, 0]))
    elif kind == "mesh_thread":
        trace = c.DebugMeshThread(tuple(params.get("group") or [0, 0, 0]),
                                  tuple(params.get("thread") or [0, 0, 0]))
    else:
        raise OpError("bad_params", "kind must be pixel|vertex|thread|mesh_thread")
    if trace is None:
        raise OpError("debug_failed", "Shader debugging returned no trace "
                      "(API may not support it for this stage/capture).")
    max_steps = int(params.get("max_steps") or 200)
    states = []
    try:
        debugger = getattr(trace, "debugger", None)
        # Initial state + ContinueDebug batches, capped.
        initial = getattr(trace, "initialState", None)
        if initial is not None:
            states.append(to_jsonable(initial, max_items=64))
        while debugger is not None and len(states) < max_steps:
            batch = c.ContinueDebug(debugger)
            if not batch:
                break
            for st in batch:
                states.append(to_jsonable(st, max_items=64))
                if len(states) >= max_steps:
                    break
        return {"kind": kind, "event_id": session.current_event,
                "trace": to_jsonable(trace, max_items=32),
                "states": states, "states_returned": len(states),
                "truncated": len(states) >= max_steps, "evidence": "measured"}
    finally:
        try:
            c.FreeTrace(trace)
        except Exception:
            pass


def op_debug_messages(state, params):
    session = state.session(params)
    _set_event(state, session, params.get("event_id"))
    messages = session.controller.GetDebugMessages()
    return {"messages": [to_jsonable(m, max_items=32) for m in messages],
            "note": "GetDebugMessages drains the queue; each message is returned once.",
            "evidence": "measured"}


def op_structured_query(state, params):
    session = state.session(params)
    sd = session.controller.GetStructuredFile()
    chunks = list(getattr(sd, "chunks", []) or [])
    query = str(params.get("query") or "").lower()
    out = {"total_chunks": len(chunks), "evidence": "measured"}
    if params.get("index") is not None:
        idx = int(params["index"])
        if idx < 0 or idx >= len(chunks):
            raise OpError("bad_params", "chunk index out of range")
        chunk = chunks[idx]
        out["chunk"] = {"index": idx, "name": str(chunk.name),
                        "data": to_jsonable(getattr(chunk, "data", None), max_items=128)}
        return out
    hits = []
    for i, chunk in enumerate(chunks):
        name = str(getattr(chunk, "name", ""))
        if not query or query in name.lower():
            hits.append({"index": i, "name": name})
    page, meta = _paginate(hits, params, default_limit=200)
    out["chunks"] = page
    out["page"] = meta
    out["note"] = "Annotations and API call parameters live in structured chunks; pass index for data."
    return out


def op_counters(state, params):
    session = state.session(params)
    mode = params.get("mode") or "list"
    c = session.controller
    available = list(c.EnumerateCounters())
    if mode == "list":
        items = []
        for counter in available:
            try:
                desc = c.DescribeCounter(counter)
                items.append({"counter": str(counter),
                              "description": to_jsonable(desc, max_items=16)})
            except Exception:
                items.append({"counter": str(counter)})
        page, meta = _paginate(items, params, default_limit=200)
        return {"counters": page, "page": meta, "evidence": "measured"}
    # fetch
    wanted = params.get("counters")
    if wanted:
        rd = state.require_rd()
        selected = [_enum_by_name(rd, "GPUCounter", name) for name in wanted]
    else:
        selected = available
    results = c.FetchCounters(selected)
    items = [to_jsonable(r, max_items=32) for r in results]
    page, meta = _paginate(items, params, default_limit=500)
    return {"results": page, "page": meta, "evidence": "measured"}


def op_action_timings(state, params):
    session = state.session(params)
    rd = state.require_rd()
    counter = getattr(rd.GPUCounter, "EventGPUDuration", None)
    if counter is None:
        raise OpError("unsupported", "EventGPUDuration counter not available")
    results = session.controller.FetchCounters([counter])
    timings = []
    for r in results:
        value = getattr(r, "value", None)
        duration = None
        for attr in ("d", "f", "u64", "u32"):
            if value is not None and hasattr(value, attr):
                duration = float(getattr(value, attr))
                break
        timings.append({"event_id": int(getattr(r, "eventId", 0)),
                        "duration": duration})
    by_id = dict((a["event_id"], a) for a in _actions(state, session))
    for t in timings:
        action = by_id.get(t["event_id"])
        if action:
            t["name"] = action["name"]
            t["marker_path"] = action["marker_path"]
    if params.get("by_pass"):
        # Aggregate one counter snapshot before paging. Re-fetching counters
        # for each sorted page would combine different replay measurements.
        totals = {}
        for t in timings:
            if t["duration"] is not None and "marker_path" in t:
                name = (t["marker_path"] or ["(frame)"])[0]
                totals[name] = totals.get(name, 0.0) + t["duration"] * 1000
        return {"pass_ms": totals, "evidence": "measured"}
    timings.sort(key=lambda t: -(t["duration"] or 0))
    page, meta = _paginate(timings, params, default_limit=50)
    return {"timings": page, "page": meta, "unit": "counter-defined (usually seconds)",
            "evidence": "measured"}


def op_shader_edit(state, params):
    session = state.session(params)
    rd = state.require_rd()
    mode = params.get("mode") or "encodings"
    c = session.controller
    if mode == "encodings":
        return {"target_encodings": [str(e) for e in c.GetTargetShaderEncodings()],
                "custom_encodings": [str(e) for e in c.GetCustomShaderEncodings()],
                "disassembly_targets": list(c.GetDisassemblyTargets(True)),
                "evidence": "measured"}
    if mode == "restore_all":
        restored = []
        for original, replacement in list(session.replacements.items()):
            c.RemoveReplacement(_resource_id(rd, original, session))
            try:
                c.FreeTargetResource(_resource_id(rd, replacement, session))
            except Exception:
                pass
            restored.append(original)
        session.replacements.clear()
        return {"restored": restored}
    if mode == "restore":
        original = params["resource_id"]
        original_id = _resource_id(rd, original, session)
        replacement = session.replacements.pop(str(original_id), None)
        if replacement is None:
            replacement = session.replacements.pop(original, None)
        c.RemoveReplacement(original_id)
        if replacement is not None:
            try:
                c.FreeTargetResource(_resource_id(rd, replacement, session))
            except Exception:
                pass
        return {"restored": original}
    if mode in ("build", "replace"):
        _set_event(state, session, params.get("event_id"))
        stage = _stage(rd, params)
        encoding = _enum_by_name(rd, "ShaderEncoding", params.get("encoding") or "HLSL")
        source = params.get("source") or ""
        if params.get("source_base64"):
            source_bytes = base64.b64decode(params["source_base64"])
        else:
            source_bytes = source.encode("utf-8")
        flags = rd.ShaderCompileFlags()
        new_id, log = c.BuildTargetShader(params.get("entry_point") or "main",
                                          encoding, source_bytes, flags, stage)
        if new_id is None or str(new_id) in ("ResourceId::0", "0"):
            raise OpError("compile_failed", "Shader build failed: %s" % log)
        out = {"built_shader_id": str(new_id), "log": str(log), "evidence": "measured"}
        if mode == "replace":
            original = params.get("resource_id")
            if not original:
                _, bound_id, _, _ = _bound_shader(state, session, params)
                original = str(bound_id)
            original_id = _resource_id(rd, original, session)
            c.ReplaceResource(original_id, new_id)
            session.replacements[str(original_id)] = new_id
            out["replaced"] = str(original_id)
            out["note"] = "Subsequent replay uses the replacement; restore with mode=restore."
        return out
    raise OpError("bad_params", "mode must be encodings|build|replace|restore|restore_all")


def op_replay_control(state, params):
    session = state.session(params)
    action = params.get("action") or "status"
    c = session.controller
    if action == "status":
        return {"fatal_error": _result_msg(c.GetFatalErrorStatus()),
                "api": to_jsonable(c.GetAPIProperties()), "evidence": "measured"}
    if action == "clear_cache":
        c.ClearReplayCache()
        return {"cleared": True}
    if action == "reload_debug_info":
        c.ReloadShaderDebugInformation()
        return {"reloaded": True}
    if action == "file_changed":
        c.FileChanged()
        session._actions = None
        session._resources = None
        return {"notified": True}
    raise OpError("bad_params", "action must be status|clear_cache|reload_debug_info|file_changed")


def op_convert(state, params):
    rd = state.ensure_replay()
    path = params["path"]
    cap = rd.OpenCaptureFile()
    result = cap.OpenFile(path, "", None)
    if not _result_ok(result, rd):
        raise OpError("open_failed", _result_msg(result))
    try:
        out_path = os.path.abspath(params["output_path"])
        result = cap.Convert(out_path, params.get("format") or "rdc", None, None)
        if not _result_ok(result, rd):
            raise OpError("convert_failed", _result_msg(result))
        return {"converted": out_path, "size_bytes": os.path.getsize(out_path),
                "evidence": "measured"}
    finally:
        try:
            cap.Shutdown()
        except Exception:
            pass


def op_sections(state, params):
    rd = state.ensure_replay()
    mode = params.get("mode") or "list"
    session = None
    if params.get("path"):
        cap = rd.OpenCaptureFile()
        result = cap.OpenFile(params["path"], "", None)
        if not _result_ok(result, rd):
            raise OpError("open_failed", _result_msg(result))
    else:
        session = state.session(params)
        cap = session.cap_file
    try:
        if mode == "list":
            sections = [to_jsonable(cap.GetSectionProperties(i))
                        for i in range(cap.GetSectionCount())]
            return {"sections": sections, "evidence": "measured"}
        if mode == "extract":
            idx = params.get("index")
            if idx is None and params.get("name"):
                idx = cap.FindSectionByName(params["name"])
            if idx is None or int(idx) < 0:
                raise OpError("not_found", "Section not found")
            contents = bytes(cap.GetSectionContents(int(idx)))
            if params.get("output_path"):
                with open(params["output_path"], "wb") as fh:
                    fh.write(contents)
                return {"extracted": os.path.abspath(params["output_path"]),
                        "size_bytes": len(contents)}
            return {"contents": to_jsonable(contents,
                                            max_bytes=int(params.get("max_bytes") or 262144))}
        if mode == "embed_dependencies":
            result = cap.EmbedDependenciesIntoCapture()
            if not _result_ok(result, rd):
                raise OpError("embed_failed", _result_msg(result))
            return {"embedded": True, "warning": "Capture file modified on disk."}
        if mode == "remove_dependencies":
            result = cap.RemoveDependenciesFromCapture()
            if not _result_ok(result, rd):
                raise OpError("remove_failed", _result_msg(result))
            return {"removed": True, "warning": "Capture file modified on disk."}
        if mode == "dependencies":
            return {"has_pending": bool(cap.HasPendingDependencies()),
                    "has_embedded": bool(cap.HasEmbeddedDependencies()),
                    "pending_nicknames": list(cap.GetPendingDependenciesNicknames()),
                    "evidence": "measured"}
        raise OpError("bad_params", "mode must be list|extract|dependencies|embed_dependencies|remove_dependencies")
    finally:
        if session is None:
            try:
                cap.Shutdown()
            except Exception:
                pass


def op_targets(state, params):
    rd = state.ensure_replay()
    protocols = list(rd.GetSupportedDeviceProtocols())
    out = {"protocols": protocols, "devices": [], "evidence": "measured"}
    for protocol in protocols:
        try:
            controller = rd.GetDeviceProtocolController(protocol)
            if controller is None:
                continue
            for device in controller.GetDevices():
                url = "%s://%s" % (protocol, device)
                entry = {"protocol": protocol, "device": str(device), "url": url}
                for method, key in (("GetFriendlyName", "friendly_name"),
                                    ("IsSupported", "supported"),
                                    ("SupportsMultiplePrograms", "multiple_programs")):
                    try:
                        entry[key] = to_jsonable(getattr(controller, method)(url))
                    except Exception:
                        pass
                out["devices"].append(entry)
        except Exception as exc:
            out["devices"].append({"protocol": protocol, "error": str(exc)})
    return out


def op_search_api(state, params):
    rd = state.require_rd()
    query = str(params.get("query") or "").lower()
    limit = int(params.get("limit") or 60)
    hits = []
    for name in sorted(dir(rd)):
        if name.startswith("_"):
            continue
        if query and query not in name.lower():
            continue
        obj = getattr(rd, name, None)
        doc = (getattr(obj, "__doc__", "") or "").strip().splitlines()
        hits.append({"name": name, "kind": type(obj).__name__,
                     "doc": doc[0][:240] if doc else ""})
        if len(hits) >= limit:
            break
    # Also search ReplayController methods when a capture is open.
    methods = []
    if state.sessions:
        session = list(state.sessions.values())[0]
        for name in sorted(dir(session.controller)):
            if name.startswith("_"):
                continue
            if query and query not in name.lower():
                continue
            obj = getattr(session.controller, name, None)
            doc = (getattr(obj, "__doc__", "") or "").strip().splitlines()
            methods.append({"name": "ReplayController." + name,
                            "doc": doc[0][:240] if doc else ""})
            if len(methods) >= limit:
                break
    return {"module": hits, "controller_methods": methods,
            "note": "Introspected from the running renderdoc module; always version-true.",
            "evidence": "measured"}


def op_eval(state, params):
    """Arbitrary Python in the replay process. Caller must gate this."""
    rd = state.require_rd()
    session = None
    if state.sessions:
        try:
            session = state.session(params)
        except OpError:
            session = None
    namespace = {"rd": rd, "renderdoc": rd, "state": state, "session": session,
                 "controller": session.controller if session else None,
                 "to_jsonable": to_jsonable}
    code = params.get("code") or ""
    stdout = io.StringIO()
    old = sys.stdout
    result = None
    try:
        sys.stdout = stdout
        try:
            result = eval(compile(code, "<eval>", "eval"), namespace)  # noqa: S307 gated
        except SyntaxError:
            exec(compile(code, "<eval>", "exec"), namespace)  # noqa: S102 gated
            result = namespace.get("result")
    except Exception:
        return {"error": traceback.format_exc()[-4000:],
                "stdout": stdout.getvalue()[-4000:]}
    finally:
        sys.stdout = old
    return {"result": to_jsonable(result), "stdout": stdout.getvalue()[-4000:],
            "evidence": "measured"}


# -- cbuffer live edit (mechanism distilled from renderdocBread) ----------
# Upstream RenderDoc's Python API has no buffer-creation/override call, so
# applying an edit needs a fork API (CreateBuffer / SetBufferOverride*).
# Preview always works: it computes the exact patched bytes and diff.

_PATCH_FORMATS = {
    "float": ("f", 1), "float2": ("f", 2), "float3": ("f", 3), "float4": ("f", 4),
    "int": ("i", 1), "int2": ("i", 2), "int3": ("i", 3), "int4": ("i", 4),
    "uint": ("I", 1), "uint2": ("I", 2), "uint3": ("I", 3), "uint4": ("I", 4),
    "bool": ("I", 1),
}


def _patch_bytes(data, edits):
    """Apply typed edits to a bytearray copy; return (patched, diff list)."""
    import struct
    patched = bytearray(data)
    diff = []
    for edit in edits or []:
        offset = int(edit.get("offset") or 0)
        if edit.get("base64"):
            raw = base64.b64decode(edit["base64"])
            kind = "bytes"
        else:
            kind = str(edit.get("type") or "float").lower()
            if kind not in _PATCH_FORMATS:
                raise OpError("bad_params", "edit type must be one of %s or base64"
                              % sorted(_PATCH_FORMATS))
            fmt, count = _PATCH_FORMATS[kind]
            values = edit.get("values")
            if values is None:
                values = [edit.get("value")]
            values = list(values)[:count]
            if len(values) < count:
                raise OpError("bad_params",
                              "%s needs %d values, got %d" % (kind, count, len(values)))
            raw = struct.pack("<" + fmt * count, *values)
        if offset < 0 or offset + len(raw) > len(patched):
            raise OpError("bad_params",
                          "edit at offset %d (%d bytes) exceeds buffer size %d"
                          % (offset, len(raw), len(patched)))
        before = bytes(patched[offset:offset + len(raw)])
        patched[offset:offset + len(raw)] = raw
        diff.append({"name": edit.get("name"), "offset": offset, "type": kind,
                     "before_base64": base64.b64encode(before).decode("ascii"),
                     "after_base64": base64.b64encode(raw).decode("ascii")})
    return bytes(patched), diff


def _find_named_variable(nodes, name, base=0):
    """Resolve relative offsets only through a complete reflection chain."""
    for node in nodes or []:
        if not isinstance(node, dict):
            # Native ShaderConstant objects can serialize to only their name.
            typ = getattr(node, "type", None)
            node = {"name": getattr(node, "name", None),
                    "byteOffset": getattr(node, "byteOffset", None),
                    "type": str(getattr(typ, "baseType", "")),
                    "members": getattr(typ, "members", None)}
        offset = node.get("byteOffset")
        if not isinstance(offset, int) or offset < 0:
            continue
        offset += base
        if node.get("name") == name:
            return offset, node
        typ = node.get("type")
        members = typ.get("members") if isinstance(typ, dict) else None
        found, hint = _find_named_variable(
            node.get("members") or node.get("variables") or members, name, offset)
        if found is not None:
            return found, hint
    return None, None


def _infer_patch_type(node, values):
    text = str((node or {}).get("type") or "").lower()
    rows = int((node or {}).get("rows") or 1)
    cols = int((node or {}).get("columns") or 1)
    count = max(1, min(4, len(values or [1])))
    if "float" in text or "half" in text or "double" in text:
        base = "float"
    elif "uint" in text or "bool" in text:
        base = "uint"
    elif "int" in text:
        base = "int"
    elif rows == 1 and cols > 1:
        base, count = "float", min(4, cols)
    else:
        base = "float"
    return base if count == 1 else "%s%d" % (base, count)


def _resolve_named_edits(edits, block, variables):
    """Fill offset/type for edits that name a variable instead of offset."""
    resolved = []
    for edit in edits or []:
        edit = dict(edit)
        if edit.get("offset") is None and edit.get("name"):
            pools = [block.get("variables") if isinstance(block, dict) else None,
                     variables]
            offset, node = None, None
            for pool in pools:
                offset, node = _find_named_variable(pool, edit["name"])
                if offset is not None:
                    break
            if offset is None:
                known = [v.get("name") for pool in pools for v in (pool or [])
                         if isinstance(v, dict) and v.get("name")]
                raise OpError("not_found",
                              "No verified byte offset for %r. Known: %s"
                              % (edit["name"], known[:32]),
                              "Pass offset explicitly, or check cbuffer_contents.")
            edit["offset"] = offset
            if not edit.get("type") and not edit.get("base64"):
                edit["type"] = _infer_patch_type(node, edit.get("values"))
            edit["resolved_from_name"] = True
        resolved.append(edit)
    return resolved


def op_cbuffer_edit(state, params):
    session = state.session(params)
    rd = state.require_rd()
    mode = params.get("mode") or "preview"
    c = session.controller
    if mode == "restore":
        original = params.get("resource_id")
        if not original:
            raise OpError("bad_params", "restore needs resource_id (the buffer)")
        original_id = _resource_id(rd, original, session)
        for method in ("ClearBufferOverrideGPU", "ClearBufferOverride"):
            if hasattr(c, method):
                getattr(c, method)(original_id)
                return {"restored": str(original_id), "via": method,
                        "evidence": "measured"}
        replacement = session.replacements.pop(str(original_id), None)
        c.RemoveReplacement(original_id)
        if replacement is not None:
            try:
                c.FreeTargetResource(_resource_id(rd, replacement, session))
            except Exception:
                pass
        return {"restored": str(original_id), "via": "RemoveReplacement",
                "evidence": "measured"}
    if mode not in ("preview", "apply"):
        raise OpError("bad_params", "mode must be preview|apply|restore")
    _set_event(state, session, params.get("event_id"))
    # Resolve the bound constant buffer through the existing cbuffer op.
    slot = int(params.get("slot") or 0)
    reflection = []
    info = op_cbuffer(state, dict(params, slot=slot), reflection=reflection)
    buffer_id = _resource_id(rd, info["buffer_id"], session)
    base_offset = int(info.get("offset") or 0)
    length = int(info.get("length") or 0)
    data = bytes(c.GetBufferData(buffer_id, base_offset, length))
    if not data:
        raise OpError("no_data", "Bound constant buffer returned no bytes at "
                      "offset %d length %d" % (base_offset, length))
    edits = _resolve_named_edits(params.get("edits") or [],
                                 {"variables": reflection}, info.get("variables"))
    patched, diff = _patch_bytes(data, edits)
    out = {"mode": mode, "buffer_id": str(buffer_id), "slot": slot,
           "base_offset": base_offset, "size_bytes": len(data), "diff": diff,
           "evidence": "measured"}
    if mode == "preview":
        out["patched_base64"] = base64.b64encode(patched).decode("ascii")
        out["note"] = ("Preview only. mode=apply needs a fork buffer-override "
                       "API; upstream RenderDoc Python has none.")
        return out
    # apply: try fork APIs in order of preference.
    for method in ("SetBufferOverrideGPU", "SetBufferOverride"):
        if hasattr(c, method):
            getattr(c, method)(buffer_id, base_offset, patched)
            out.update({"applied": True, "via": method,
                        "note": "Subsequent replay uses patched constants; "
                                "restore with mode=restore."})
            return out
    if hasattr(c, "CreateBuffer"):
        desc = None
        for buf in c.GetBuffers():
            if str(buf.resourceId) == str(buffer_id):
                desc = buf
                break
        full = bytearray(c.GetBufferData(buffer_id, 0, 0))
        full[base_offset:base_offset + len(patched)] = patched
        new_id = c.CreateBuffer(desc, bytes(full))
        c.ReplaceResource(buffer_id, new_id)
        session.replacements[str(buffer_id)] = new_id
        out.update({"applied": True, "via": "CreateBuffer+ReplaceResource",
                    "replacement_id": str(new_id),
                    "note": "Restore with mode=restore."})
        return out
    raise OpError(
        "unsupported_upstream",
        "This RenderDoc build exposes no buffer-override API "
        "(SetBufferOverride*/CreateBuffer), so cbuffer edits cannot be "
        "applied in replay. Preview bytes are available with mode=preview.",
        "renderdocBread implements this in its C++ fork; upstream Python "
        "API cannot. Alternatives: shader_edit replace with constants "
        "baked in, or change the value in the application and recapture.")


OPS = {
    "info": op_info,
    "open_capture": op_open_capture,
    "close_capture": op_close_capture,
    "capture_status": op_capture_status,
    "capture_info": op_capture_info,
    "list_events": op_list_events,
    "get_event": op_get_event,
    "find_events": op_find_events,
    "set_event": op_set_event,
    "frame_overview": op_frame_overview,
    "list_passes": op_list_passes,
    "get_pass": op_get_pass,
    "pipeline_state": op_pipeline_state,
    "bindings": op_bindings,
    "descriptors": op_descriptors,
    "vertex_inputs": op_vertex_inputs,
    "list_shaders": op_list_shaders,
    "get_shader": op_get_shader,
    "disassemble": op_disassemble,
    "search_shaders": op_search_shaders,
    "cbuffer": op_cbuffer,
    "cbuffer_edit": op_cbuffer_edit,
    "list_resources": op_list_resources,
    "resource_info": op_resource_info,
    "resource_usage": op_resource_usage,
    "texture_stats": op_texture_stats,
    "pick_pixel": op_pick_pixel,
    "sample_region": op_sample_region,
    "read_buffer": op_read_buffer,
    "read_texture": op_read_texture,
    "post_vs": op_post_vs,
    "pixel_history": op_pixel_history,
    "debug_shader": op_debug_shader,
    "debug_messages": op_debug_messages,
    "structured_query": op_structured_query,
    "counters": op_counters,
    "action_timings": op_action_timings,
    "shader_edit": op_shader_edit,
    "replay_control": op_replay_control,
    "convert": op_convert,
    "sections": op_sections,
    "targets": op_targets,
    "search_api": op_search_api,
    "eval": op_eval,
}


def dispatch(state, op, params):
    fn = OPS.get(op)
    if fn is None:
        raise OpError("unknown_op", "Unknown op %r" % op)
    return fn(state, params or {})
