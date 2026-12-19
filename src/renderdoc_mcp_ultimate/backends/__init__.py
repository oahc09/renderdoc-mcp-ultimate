"""Capture backends: headless replay, live qrenderdoc bridge, renderdoccmd,
and the synthetic backend used by tests/demo."""
from .headless import HeadlessBackend
from .live_bridge import LiveBridgeBackend, list_instances, public_instances
from .renderdoccmd import RenderdocCmdBackend
from .synthetic import SyntheticBackend

__all__ = ["HeadlessBackend", "LiveBridgeBackend", "RenderdocCmdBackend",
           "SyntheticBackend", "list_instances", "public_instances"]
