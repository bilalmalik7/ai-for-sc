"""Toolset registry for runtime toolset injection into benchmark agents.

To add a new toolset:
1. Create a factory function that accepts (env, recorder, thought_buffer, num_steps, **kwargs)
   and returns a BaseToolset instance.
2. Register it in TOOLSET_REGISTRY.
"""

import logging
import os

from saged.agents.tools.utility_tools import (
    update_hypothesis_plan_knowledge_gained,
    get_current_hypothesis_plan_knowledge_gained,
)
from saged.agents.tools.tutorial_plan import (
    get_tutorial_plan,
    get_next_tutorial_action,
)

logger = logging.getLogger(__name__)


def _make_dw_toolset(env, recorder=None, thought_buffer=None, num_steps=None, tool_filter=None):
    """Factory for the DiscoveryWorld environment toolset."""
    from saged.agents.tools.discovery_world import DiscoveryWorldToolset

    return DiscoveryWorldToolset(
        env=env,
        max_actions=num_steps,
        recorder=recorder,
        thought_buffer=thought_buffer,
        tool_filter=tool_filter,
    )


def _make_kg_toolset(env, kg_encoder="default", kg_auto_write=True, kg_keep_existing=False, **kwargs):
    """Factory for the Knowledge Graph toolset.

    Connects to Neo4j using environment variables, optionally clears and initializes the
    schema, and seeds teleport locations from the environment.

    Args:
        env: The DiscoveryWorld environment wrapper.
        kg_encoder: Encoder reference (short name from registry or dotted path).
        kg_auto_write: Whether to auto-write observations/actions via callback.
        kg_keep_existing: If True, preserve existing knowledge graph data. If False, clear on init.
    """
    from saged.agents.tools.knowledge_graph import KnowledgeGraphToolset
    from saged.knowledge_graph.graph_store import Neo4jGraphStore
    from saged.knowledge_graph.encoders import load_encoder

    kg_uri = os.getenv("NEO4J_URI", "neo4j://127.0.0.1:7687")
    kg_user = os.getenv("NEO4J_USER", "neo4j")
    kg_pwd = os.getenv("NEO4J_PASSWORD", "neo4j_password")
    kg_db = os.getenv("NEO4J_DATABASE", "neo4j")

    store = Neo4jGraphStore(kg_uri, auth=(kg_user, kg_pwd), database=kg_db)
    
    if not kg_keep_existing:
        logger.info("Clearing knowledge graph (kg_keep_existing=False)")
        store.clear()
    else:
        logger.info("Preserving existing knowledge graph (kg_keep_existing=True)")

    encoder = load_encoder(kg_encoder)
    encoder.ensure_schema(store)
    encoder.encode_teleport_locations(store, env.get_teleport_locations())

    logger.info(
        "Knowledge graph initialized at %s (db=%s, encoder=%s, auto_write=%s)",
        kg_uri,
        kg_db,
        kg_encoder,
        kg_auto_write,
    )

    toolset = KnowledgeGraphToolset(graph_store=store, tool_name_prefix="dw")
    # Stash encoder and config on the toolset so callbacks can retrieve them
    toolset._kg_encoder = encoder
    toolset._kg_auto_write = kg_auto_write
    return toolset


TOOLSET_REGISTRY_NEED_INIT = {
    "discovery_world": _make_dw_toolset,
    "knowledge_graph": _make_kg_toolset,
}


TOOLS_REGISTERY = {
    "update_hypothesis_plan_knowledge_gained": update_hypothesis_plan_knowledge_gained,
    "get_current_hypothesis_plan_knowledge_gained": get_current_hypothesis_plan_knowledge_gained,
    "get_tutorial_plan": get_tutorial_plan,
    "get_next_tutorial_action": get_next_tutorial_action,
}
