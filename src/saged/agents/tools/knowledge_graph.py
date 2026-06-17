"""Knowledge Graph interaction tools."""

import logging
from typing import Any
from google.adk.agents.readonly_context import ReadonlyContext
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.base_toolset import BaseToolset
from google.adk.tools import FunctionTool

from saged.knowledge_graph.graph_store import Neo4jGraphStore

logger = logging.getLogger(__name__)


class KnowledgeGraphToolset(BaseToolset):
    """Tool for reading/writing to a knowledge graph."""

    def __init__(self, graph_store: Neo4jGraphStore, **kwargs):
        super().__init__(**kwargs)
        self.graph_store = graph_store

        # Tool for KG read/write with a custom Cypher query
        self._read_from_kg = FunctionTool(func=self.read_from_kg)
        self._write_to_kg = FunctionTool(func=self.write_to_kg)

    async def get_tools(self, readonly_context: ReadonlyContext | None = None) -> list[BaseTool]:
        tools = [
            self._read_from_kg,
            # self._write_goal_to_kg,
            self._write_to_kg,
        ]
        return tools  # type: ignore

    def read_from_kg(
        self, query: str, parameters: dict[str, Any] | None = None, tool_context: Any = None
    ) -> dict[str, Any]:
        """
        Execute a custom Cypher query against the knowledge graph.
        Args:
            query: Cypher query string.
            parameters: Optional dict of parameters for the query.
        Returns:
            Dict with status and results or error message.
        """
        try:
            # with self.graph_store:
            #     results = self.graph_store._run(query, parameters)
            results = self.graph_store._run(query, parameters)
            return {"status": "success", "results": results}
        except Exception as e:
            return {"status": "error", "message": str(e)}

    def write_to_kg(
        self, query: str, parameters: dict[str, Any] | None = None, tool_context: Any = None
    ) -> dict[str, Any]:
        """
        Execute a custom Cypher query to write to the knowledge graph.
        add only higher level information like goals and mechanisims, not low level observations and actions
        Args:
            query: Cypher query string.
            parameters: Optional dict of parameters for the query.
        Returns:
            Dict with status and summary of write operation or error message.
        """
        try:
            # with self.graph_store:
            #     summary = self.graph_store._run(query, parameters)
            summary = self.graph_store._run(query, parameters)

            return {"status": "success", "summary": summary}
        except Exception as e:
            return {"status": "error", "message": str(e)}
