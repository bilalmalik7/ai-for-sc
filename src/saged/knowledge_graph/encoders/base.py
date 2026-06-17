"""Abstract base class for Knowledge Graph encoders.

Hackathon participants can subclass `BaseKGEncoder` to define their own
schema, observation encoding, and action encoding strategies. Register
the encoder in `saged.knowledge_graph.encoders.ENCODER_REGISTRY` or pass
its import path directly in the benchmark config.
"""

from abc import ABC, abstractmethod
from typing import Any


class BaseKGEncoder(ABC):
    """Pluggable encoder for mapping DiscoveryWorld observations/actions
    to a knowledge graph.

    Subclasses must implement the four abstract methods. The benchmark
    runner calls them at the following points:

    1. ``ensure_schema`` — once after the graph store is created
    2. ``encode_teleport_locations`` — once at startup (if toolset is used)
    3. ``encode_observation`` — after each observation tool call (if auto-write enabled)
    4. ``encode_action`` — after each action tool call (if auto-write enabled)
    """

    @abstractmethod
    def ensure_schema(self, graph_store: Any) -> None:
        """Create constraints, indexes, and any initial schema in the graph.

        Args:
            graph_store: A ``Neo4jGraphStore`` instance (or compatible).
        """

    @abstractmethod
    def encode_observation(
        self,
        graph_store: Any,
        observation: dict[str, Any],
        step_idx: int | None = None,
    ) -> None:
        """Persist an observation in the knowledge graph.

        Args:
            graph_store: The graph store instance.
            observation: Raw observation dict from DiscoveryWorld (contains ``ui``, ``vision``, etc.).
            step_idx: Optional explicit step index (falls back to ``observation["ui"]["world_steps"]``).
        """

    @abstractmethod
    def encode_action(
        self,
        graph_store: Any,
        action: dict[str, Any],
        feedback: dict[str, Any] | None = None,
        step_idx: int | None = None,
    ) -> None:
        """Persist an action and its feedback in the knowledge graph.

        Args:
            graph_store: The graph store instance.
            action: Action dict with keys like ``action``, ``arg1``, ``arg2``, ``explanation``.
            feedback: Feedback dict from the environment (may contain ``success``, ``feedbackMessage``, etc.).
            step_idx: Optional explicit step index.
        """

    @abstractmethod
    def encode_teleport_locations(
        self,
        graph_store: Any,
        locations: dict[str, Any],
    ) -> None:
        """Seed teleport locations into the graph at startup.

        Args:
            graph_store: The graph store instance.
            locations: Mapping of location name -> coordinates (from ``env.get_teleport_locations()``).
        """
