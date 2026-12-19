# -*- coding: utf-8 -*-
"""Bounded, human-readable conversion of RenderDoc objects to JSON-able data.

Python 3.8 compatible: this file is copied verbatim into the qrenderdoc
extension, which runs RenderDoc's bundled interpreter (3.8 in v1.46+).
Original implementation; no third-party code.
"""
import base64
import math

MAX_DEPTH = 6
MAX_ITEMS = 200
MAX_STR = 20000
MAX_BYTES = 262144


def _is_enum(obj):
    return obj.__class__.__module__ == "renderdoc" and hasattr(obj, "name") and isinstance(getattr(obj, "name"), str)


def to_jsonable(obj, depth=0, max_items=MAX_ITEMS, max_bytes=MAX_BYTES):
    """Convert arbitrary RenderDoc/Python objects to JSON-able structures.

    Enums render by name, ResourceId-like objects by string, bytes as capped
    base64 with an explicit truncation marker, structs by public attributes.
    Anything unserialisable degrades to its repr instead of raising.
    """
    if obj is None or isinstance(obj, (bool, int)):
        return obj
    if isinstance(obj, float):
        if math.isnan(obj):
            return "NaN"
        if math.isinf(obj):
            return "Infinity" if obj > 0 else "-Infinity"
        return obj
    if isinstance(obj, str):
        if len(obj) > MAX_STR:
            return {"text": obj[:MAX_STR], "truncated": True, "total_chars": len(obj)}
        return obj
    if isinstance(obj, (bytes, bytearray)):
        data = bytes(obj)
        if len(data) > max_bytes:
            return {"base64": base64.b64encode(data[:max_bytes]).decode("ascii"),
                    "truncated": True, "total_bytes": len(data)}
        return {"base64": base64.b64encode(data).decode("ascii"), "total_bytes": len(data)}
    if depth >= MAX_DEPTH:
        return {"repr": _safe_repr(obj), "truncated": "depth"}
    if isinstance(obj, (list, tuple)):
        items = [to_jsonable(v, depth + 1, max_items, max_bytes) for v in list(obj)[:max_items]]
        if len(obj) > max_items:
            return {"items": items, "truncated": True, "total": len(obj)}
        return items
    if isinstance(obj, dict):
        out = {}
        for i, (k, v) in enumerate(obj.items()):
            if i >= max_items:
                out["_truncated"] = {"total": len(obj)}
                break
            out[str(k)] = to_jsonable(v, depth + 1, max_items, max_bytes)
        return out
    # RenderDoc enums and ids
    cls = obj.__class__.__name__
    if cls == "ResourceId":
        return str(obj)
    if _is_enum(obj):
        return obj.name
    # Struct-like objects: public non-callable attributes
    attrs = {}
    try:
        names = [n for n in dir(obj) if not n.startswith("_")]
    except Exception:
        return {"repr": _safe_repr(obj)}
    for name in names:
        if name in ("this", "thisown"):
            continue
        try:
            value = getattr(obj, name)
        except Exception:
            continue
        if callable(value):
            continue
        attrs[name] = to_jsonable(value, depth + 1, max_items, max_bytes)
    if attrs:
        return attrs
    return {"repr": _safe_repr(obj)}


def _safe_repr(obj):
    try:
        return repr(obj)[:500]
    except Exception:
        return "<unrepresentable %s>" % obj.__class__.__name__


def flag_names(flags_obj):
    """Best-effort decode of a RenderDoc flags enum to a list of names."""
    text = str(flags_obj)
    if not text or text in ("0", "None"):
        return []
    parts = [p.strip() for p in text.replace("|", ",").split(",")]
    return [p for p in parts if p and p != "0"]
