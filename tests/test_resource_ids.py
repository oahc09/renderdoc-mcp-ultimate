"""Regressions for RenderDoc v1.47 resource-id handling.

v1.47's ResourceId exposes neither FromString nor an int constructor (see
the official pystubs qrenderdoc ships). The mock backend cannot catch that,
so these tests fake the v1.47 API surface and the replay controller.
"""
import json
import os
import unittest
from types import SimpleNamespace

from renderdoc_mcp_ultimate import renderdoc_ops as ops


class _Id(object):
    """Opaque id whose only canonical spelling is str(), like the real one."""

    def __init__(self, n):
        self.n = n

    def __str__(self):
        return "ResourceId::%d" % self.n


class _V147ResourceId(object):
    """v1.47 surface: default/copy ctor and Null only. No FromString/int."""

    def __init__(self, other=None):
        if other is not None and not isinstance(other, _V147ResourceId):
            raise TypeError("ResourceId() does not take an integer")

    @staticmethod
    def Null():
        return _V147ResourceId()


def _fake_rd():
    return SimpleNamespace(
        ResourceId=_V147ResourceId,
        ShaderStage=SimpleNamespace(Pixel=1),
        ShaderEncoding=SimpleNamespace(HLSL=2),
        ShaderCompileFlags=lambda: object())


class _Controller(object):
    def __init__(self, resources):
        self._resources = resources
        self.removed = []
        self.freed = []
        self.replaced = []

    def GetResources(self):
        return self._resources

    def GetTextures(self):
        return [r for r in self._resources if str(r.type) == "Texture"]

    def GetBuffers(self):
        return [r for r in self._resources if str(r.type) == "Buffer"]

    def SetFrameEvent(self, event_id, force):
        pass

    def RemoveReplacement(self, rid):
        self.removed.append(rid)

    def FreeTargetResource(self, rid):
        self.freed.append(rid)

    def ReplaceResource(self, original, replacement):
        self.replaced.append((original, replacement))

    def BuildTargetShader(self, entry, encoding, source, flags, stage):
        return _Id(9001), "build log"


def _state_and_session():
    resources = [SimpleNamespace(resourceId=_Id(116), name="rt", type="Texture"),
                 SimpleNamespace(resourceId=_Id(168), name="env", type="Texture"),
                 SimpleNamespace(resourceId=_Id(200), name="cb", type="Buffer")]
    controller = _Controller(resources)
    session = ops.Session("live", "x.rdc", None, controller)
    rd = _fake_rd()
    state = SimpleNamespace(require_rd=lambda: rd, session=lambda params: session)
    return state, session, controller, resources


class ResourceIdResolution(unittest.TestCase):
    def test_numeric_spellings_resolve_to_native_object(self):
        state, session, _, resources = _state_and_session()
        rd = state.require_rd()
        for spelling in ("116", "ResourceId::116", 116, "0116"):
            got = ops._resource_id(rd, spelling, session)
            self.assertIs(got, resources[0].resourceId, spelling)

    def test_unknown_id_raises(self):
        state, session, _, _ = _state_and_session()
        with self.assertRaises(ops.OpError) as cm:
            ops._resource_id(state.require_rd(), "999", session)
        self.assertEqual(cm.exception.code, "bad_resource_id")

    def test_v147_surface_without_session_cannot_parse(self):
        # Documents why every call site must pass the session.
        with self.assertRaises(ops.OpError) as cm:
            ops._resource_id(_fake_rd(), "116")
        self.assertEqual(cm.exception.code, "bad_resource_id")

    def test_native_id_passes_through(self):
        native = _Id(9001)
        self.assertIs(ops._resource_id(_fake_rd(), native), native)


class ShaderEditReplacementLifecycle(unittest.TestCase):
    def test_replace_then_restore_frees_native_replacement(self):
        state, session, controller, resources = _state_and_session()
        out = ops.op_shader_edit(state, {"mode": "replace", "resource_id": "116",
                                         "source": "x", "event_id": 5})
        self.assertEqual(out["replaced"], "ResourceId::116")
        self.assertIs(controller.replaced[0][0], resources[0].resourceId)
        replacement = session.replacements["ResourceId::116"]
        self.assertIsInstance(replacement, _Id)
        # Different spelling of the same id must still find the entry.
        ops.op_shader_edit(state, {"mode": "restore", "resource_id": "0116"})
        self.assertEqual(session.replacements, {})
        self.assertIn(replacement, controller.freed)
        self.assertIs(controller.removed[-1], resources[0].resourceId)

    def test_restore_all_frees_every_replacement(self):
        state, session, controller, _ = _state_and_session()
        ops.op_shader_edit(state, {"mode": "replace", "resource_id": "116",
                                   "source": "x"})
        ops.op_shader_edit(state, {"mode": "replace", "resource_id": "168",
                                   "source": "x"})
        built = list(session.replacements.values())
        out = ops.op_shader_edit(state, {"mode": "restore_all"})
        self.assertEqual(sorted(out["restored"]),
                         ["ResourceId::116", "ResourceId::168"])
        self.assertEqual(session.replacements, {})
        for rid in built:
            self.assertIn(rid, controller.freed)


class ListResourcesShape(unittest.TestCase):
    def test_all_kind_returns_dicts_with_ids(self):
        # Real ResourceDescription proxies degrade to strings under
        # to_jsonable; the op must build explicit dicts (frame_graph needs
        # resource_id/name on every entry).
        state, session, _, _ = _state_and_session()
        out = ops.op_list_resources(state, {"kind": "all"})
        rows = out["resources"]
        self.assertTrue(all(isinstance(r, dict) for r in rows))
        self.assertEqual(rows[0]["resource_id"], "ResourceId::116")
        self.assertEqual(rows[0]["name"], "rt")

    def test_kind_filter_uses_type(self):
        state, session, _, _ = _state_and_session()
        out = ops.op_list_resources(state, {"kind": "buffer"})
        self.assertEqual([r["resource_id"] for r in out["resources"]],
                         ["ResourceId::200"])

    def test_textures_branch_carries_resource_id_alias(self):
        state, session, _, _ = _state_and_session()
        out = ops.op_list_resources(state, {"kind": "textures"})
        self.assertEqual({r["resource_id"] for r in out["resources"]},
                         {"ResourceId::116", "ResourceId::168"})


class ReplayMetadata(unittest.TestCase):
    def test_native_passed_and_single_snapshot_totals(self):
        state, session, controller, _ = _state_and_session()
        rd = state.require_rd()
        rd.Subresource = SimpleNamespace
        rd.GPUCounter = SimpleNamespace(EventGPUDuration=1)
        controller.PixelHistory = lambda *args: [SimpleNamespace(eventId=2, Passed=lambda: False)]
        history = ops.op_pixel_history(state, {"resource_id": "116", "x": 0, "y": 0})
        self.assertIs(history["modifications"][0]["passed"], False)
        session._actions = [{"event_id": i, "marker_path": ["main"], "name": "draw"}
                            for i in range(60)]
        controller.FetchCounters = lambda _: [
            SimpleNamespace(eventId=i, value=SimpleNamespace(d=0.001)) for i in range(60)]
        self.assertEqual(ops.op_action_timings(state, {"by_pass": True})["pass_ms"]["main"], 60)

    def test_named_edit_requires_complete_offset_chain(self):
        edits = [{"name": "x", "values": [1]}]
        for node in ({"name": "x"}, {"members": [{"name": "x", "byteOffset": 4}]}):
            with self.assertRaises(ops.OpError):
                ops._resolve_named_edits(edits, None, [node])
        child = SimpleNamespace(name="x", byteOffset=4)
        parent = SimpleNamespace(byteOffset=16, type=SimpleNamespace(members=[child]))
        self.assertEqual(ops._resolve_named_edits(edits, {"variables": [parent]}, [])[0]["offset"], 20)


class ExtensionManifest(unittest.TestCase):
    def test_both_copies_declare_mandatory_extension_api(self):
        root = os.path.join(os.path.dirname(__file__), "..")
        for rel in (("extension", "renderdoc_mcp_ultimate_bridge"),
                    ("src", "renderdoc_mcp_ultimate", "extension",
                     "renderdoc_mcp_ultimate_bridge")):
            path = os.path.join(root, *rel, "extension.json")
            with open(path, encoding="utf-8") as fh:
                manifest = json.load(fh)
            self.assertEqual(manifest.get("extension_api"), 1, path)


if __name__ == "__main__":
    unittest.main()
