"""Knowledge Graph encoder registry.

To add a custom encoder:

1. Subclass ``BaseKGEncoder`` in your own module::

    from saged.knowledge_graph.encoders.base import BaseKGEncoder

    class MyEncoder(BaseKGEncoder):
        def ensure_schema(self, store): ...
        def encode_observation(self, store, obs, step_idx): ...
        def encode_action(self, store, action, feedback, step_idx): ...
        def encode_teleport_locations(self, store, locations): ...

2. Register it (optional, for short names)::

    from saged.knowledge_graph.encoders import ENCODER_REGISTRY
    ENCODER_REGISTRY["my_encoder"] = "my_module:MyEncoder"

3. Reference it in benchmark config::

    kg_encoder: "my_module:MyEncoder"

Or use a fully-qualified import path without registering.
"""

import importlib
import logging
from typing import Any

from saged.knowledge_graph.encoders.base import BaseKGEncoder

logger = logging.getLogger(__name__)

# Short-name -> "module.submodule:ClassName"
ENCODER_REGISTRY: dict[str, str] = {
    "default": "saged.knowledge_graph.encoders.default:DefaultEncoder",
}


def _import_class(dotted_path: str) -> type[BaseKGEncoder]:
    """Import a class from a dotted path like ``module.sub:ClassName``."""
    if ":" not in dotted_path:
        raise ImportError(f"Encoder reference must contain ':' (got '{dotted_path}')")
    module_path, class_name = dotted_path.rsplit(":", 1)
    module = importlib.import_module(module_path)
    cls = getattr(module, class_name)
    if not issubclass(cls, BaseKGEncoder):
        raise TypeError(f"{dotted_path} is not a subclass of BaseKGEncoder")
    return cls


def load_encoder(encoder_ref: str) -> BaseKGEncoder:
    """Resolve an encoder reference to an instance.

    ``encoder_ref`` can be:
    - A short name registered in ``ENCODER_REGISTRY`` (e.g. ``"default"``)
    - A dotted import path (e.g. ``"my_module:MyEncoder"``)
    """
    dotted_path = ENCODER_REGISTRY.get(encoder_ref, encoder_ref)
    cls = _import_class(dotted_path)
    return cls()


def get_encoder_from_state(state: dict[str, Any]) -> BaseKGEncoder | None:
    """Retrieve the encoder instance stored in agent state (if any)."""
    enc = state.get("_kg_encoder")
    if enc is None:
        return None
    if isinstance(enc, BaseKGEncoder):
        return enc
    # If somehow the class was stored instead of instance, instantiate
    if isinstance(enc, type) and issubclass(enc, BaseKGEncoder):
        return enc()
    return None
