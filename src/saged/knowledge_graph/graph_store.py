import json
import logging
import os
from typing import Any
from neo4j import GraphDatabase, Driver

logger = logging.getLogger(__name__)


# NOTE temporary, no schema enforcement or validation yet
# region helpers


def _cypher_label(raw: str) -> str:
    """Capitalise a label for Cypher (`object` -> `Object`)."""
    return raw.strip().capitalize()


def _cypher_rel_type(raw: str) -> str:
    """Upper-case a relationship type for Cypher (`located_at` -> `LOCATED_AT`)."""
    return raw.strip().upper()


# region graph store


class Neo4jGraphStore:
    """Thin wrapper around the official Neo4j Python driver.

    Every public method maps to one or more Cypher statements executed inside
    an *explicit* transaction so that the caller sees a consistent view.

    Nodes are identified by the pair ``(Label, uid)`` — the ``uid`` property
    acts as the merge key on every node.
    """

    def __init__(
        self,
        uri: str | None = None,
        auth: tuple[str, str] | None = None,
        database: str | None = None,
    ) -> None:
        if GraphDatabase is None:
            raise RuntimeError(
                "The 'neo4j' package is required to use Neo4jGraphStore. "
                "Install it with: pip install neo4j"
            )
        self._uri = uri or os.getenv("NEO4J_URI", "bolt://localhost:7687")
        _user = (auth[0] if auth else None) or os.getenv("NEO4J_USER", "neo4j")
        _password = (auth[1] if auth else None) or os.getenv("NEO4J_PASSWORD", "password")
        self._database = database or os.getenv("NEO4J_DATABASE", "neo4j")

        self._driver: Driver = GraphDatabase.driver(self._uri, auth=(_user, _password))
        # Verify connectivity eagerly so errors surface early
        self._driver.verify_connectivity()
        logger.info("Neo4jGraphStore connected to %s (db=%s)", self._uri, self._database)

    # for context manager support
    def __enter__(self) -> "Neo4jGraphStore":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def close(self) -> None:
        """Close the driver connection."""
        self._driver.close()
        logger.info("Neo4jGraphStore connection closed.")

    # def _run(
    #     self, cypher: Union[LiteralString, Query], parameters: dict[str, Any] | None = None
    # ) -> list[dict[str, Any]]:
    def _run(self, cypher: str, parameters: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """Execute a single Cypher statement and return the result records
        as a list of dicts."""
        with self._driver.session(database=self._database) as session:
            result = session.run(cypher, parameters or {})  # type: ignore
            return [record.data() for record in result]

    # region node ops
    def merge_node(
        self, label: str, unique_id: str, properties: dict[str, Any] | None = None
    ) -> str:
        cypher_lbl = _cypher_label(label)

        props = dict(properties or {})
        props.pop("uid", None)  # avoid user overriding merge key

        query = f"""
        MERGE (n:{cypher_lbl} {{uid: $uid}})
        SET n += $props
        """
        self._run(query, {"uid": unique_id, "props": props})
        return f"{label}:{unique_id}"

    def get_node(self, label: str, unique_id: str) -> dict[str, Any] | None:
        """Return a single node's properties (or ``None``)."""
        cypher_lbl = _cypher_label(label)
        query = f"MATCH (n:{cypher_lbl} {{uid: $uid}}) RETURN properties(n) AS props"
        rows = self._run(query, {"uid": unique_id})
        if rows:
            return rows[0]["props"]
        return None

    def get_nodes(self, label: str | None = None) -> list[dict[str, Any]]:
        """Return all nodes, optionally filtered by label."""
        if label:
            cypher_lbl = _cypher_label(label)
            query = f"MATCH (n:{cypher_lbl}) RETURN properties(n) AS props"
        else:
            query = "MATCH (n) RETURN properties(n) AS props, labels(n) AS lbls"
        rows = self._run(query)
        if label:
            return [r["props"] for r in rows]
        # Attach label info when fetching all nodes
        results = []
        for r in rows:
            p = dict(r["props"])
            p["_labels"] = r["lbls"]
            results.append(p)
        return results

    def remove_node(self, label: str, unique_id: str) -> bool:
        """Remove a node and all its relationships (DETACH DELETE)."""
        cypher_lbl = _cypher_label(label)
        # query = f"MATCH (n:{cypher_lbl} {{uid: $uid}}) DETACH DELETE n RETURN count(n) AS cnt"
        query = f"""
        MATCH (n:{cypher_lbl} {{uid:$uid}})
        WITH n, count(n) AS cnt
        DETACH DELETE n
        RETURN cnt
        """
        rows = self._run(query, {"uid": unique_id})
        return bool(rows and rows[0]["cnt"] > 0)

    # region rel ops
    def merge_relationship(
        self,
        src_label: str,
        src_id: str,
        rel_type: str,
        tgt_label: str,
        tgt_id: str,
        properties: dict[str, Any] | None = None,
    ) -> str:
        """Create or update a relationship.  Auto-creates missing endpoint
        nodes (via MERGE) if they don't exist yet.

        Returns ``"srcKey-[TYPE]->tgtKey"``.
        """
        src_lbl = _cypher_label(src_label)
        tgt_lbl = _cypher_label(tgt_label)
        rtype = _cypher_rel_type(rel_type)

        props = dict(properties or {})
        set_fragment = ""
        if props:
            set_clause = ", ".join(f"r.{k} = $rel_{k}" for k in props)
            set_fragment = f" SET {set_clause}"
            # prefix relationship params to avoid collision with node params
            props = {f"rel_{k}": v for k, v in props.items()}

        query = f"""
        MERGE (a:{src_lbl} {{uid: $src_uid}})
        MERGE (b:{tgt_lbl} {{uid: $tgt_uid}})
        MERGE (a)-[r:{rtype}]->(b)
        SET r += $rprops
        """
        params = {"src_uid": src_id, "tgt_uid": tgt_id, "rprops": properties or {}}
        self._run(query, params)
        return f"{src_label}:{src_id}-[{rel_type}]->{tgt_label}:{tgt_id}"

    def remove_relationships(
        self,
        src_label: str | None = None,
        src_id: str | None = None,
        rel_type: str | None = None,
        tgt_label: str | None = None,
        tgt_id: str | None = None,
    ) -> int:
        """Remove relationships matching the given filters.  Returns count removed."""
        # Build MATCH pattern dynamically
        src_match = ""
        if src_label and src_id:
            src_match = f"(a:{_cypher_label(src_label)} {{uid: $src_uid}})"
        elif src_label:
            src_match = f"(a:{_cypher_label(src_label)})"
        else:
            src_match = "(a)"

        tgt_match = ""
        if tgt_label and tgt_id:
            tgt_match = f"(b:{_cypher_label(tgt_label)} {{uid: $tgt_uid}})"
        elif tgt_label:
            tgt_match = f"(b:{_cypher_label(tgt_label)})"
        else:
            tgt_match = "(b)"

        rel_match = f"[r:{_cypher_rel_type(rel_type)}]" if rel_type else "[r]"

        query = f"MATCH {src_match}-{rel_match}->{tgt_match} DELETE r RETURN count(r) AS cnt"
        params: dict[str, Any] = {}
        if src_id:
            params["src_uid"] = src_id
        if tgt_id:
            params["tgt_uid"] = tgt_id

        rows = self._run(query, params)
        return rows[0]["cnt"] if rows else 0

    def get_relationships(self, rel_type: str | None = None) -> list[dict[str, Any]]:
        """Return all relationships, optionally filtered by type."""
        if rel_type:
            rtype = _cypher_rel_type(rel_type)
            query = (
                f"MATCH (a)-[r:{rtype}]->(b) "
                f"RETURN a.uid AS src, type(r) AS rel, properties(r) AS props, b.uid AS tgt"
            )
        else:
            query = (
                "MATCH (a)-[r]->(b) "
                "RETURN a.uid AS src, type(r) AS rel, properties(r) AS props, b.uid AS tgt"
            )
        rows = self._run(query)
        return [{"_src": r["src"], "_type": r["rel"], "_tgt": r["tgt"], **r["props"]} for r in rows]

    def set_single_target_relationship(
        self,
        src_label: str,
        src_id: str,
        rel_type: str,
        tgt_label: str,
        tgt_id: str,
        properties: dict[str, Any] | None = None,
    ) -> str:
        """
        Ensure exactly one outgoing relationship of `rel_type` from the source node.
        Any previous outgoing rel of that type from the source is deleted first.
        """
        src_lbl = _cypher_label(src_label)
        tgt_lbl = _cypher_label(tgt_label)
        rtype = _cypher_rel_type(rel_type)

        query = f"""
        MERGE (a:{src_lbl} {{uid: $src_uid}})
        MERGE (b:{tgt_lbl} {{uid: $tgt_uid}})
        WITH a, b
        OPTIONAL MATCH (a)-[old:{rtype}]->()
        DELETE old
        WITH a, b
        MERGE (a)-[r:{rtype}]->(b)
        SET r += $rprops
        """
        self._run(
            query,
            {
                "src_uid": src_id,
                "tgt_uid": tgt_id,
                "rprops": properties or {},
            },
        )
        return f"{src_label}:{src_id}-[{rel_type}]->{tgt_label}:{tgt_id}"

    # region utils / summary
    def to_dict(self) -> dict[str, Any]:
        """Serialise the entire graph to a JSON-friendly dict."""
        nodes = self._run("MATCH (n) RETURN labels(n) AS lbls, properties(n) AS props")
        rels = self._run(
            "MATCH (a)-[r]->(b) "
            "RETURN a.uid AS src, type(r) AS rel, properties(r) AS props, b.uid AS tgt"
        )
        return {
            "nodes": [{"_labels": r["lbls"], **r["props"]} for r in nodes],
            "relationships": [
                {"_src": r["src"], "_type": r["rel"], "_tgt": r["tgt"], **r["props"]} for r in rels
            ],
        }

    def to_json(self, **kwargs: Any) -> str:
        """Serialise the entire graph to a JSON string."""
        return json.dumps(self.to_dict(), default=str, **kwargs)

    def clear(self) -> None:
        """Remove **all** nodes and relationships in the database."""
        self._run("MATCH (n) DETACH DELETE n")
        logger.info("Neo4jGraphStore: all data cleared.")

    @property
    def node_count(self) -> int:
        rows = self._run("MATCH (n) RETURN count(n) AS cnt")
        return rows[0]["cnt"] if rows else 0

    @property
    def relationship_count(self) -> int:
        rows = self._run("MATCH ()-[r]->() RETURN count(r) AS cnt")
        return rows[0]["cnt"] if rows else 0

    def summary(self) -> str:
        """Return a compact one-line summary (useful for logging)."""
        node_rows = self._run(
            "MATCH (n) UNWIND labels(n) AS lbl RETURN lbl, count(*) AS cnt ORDER BY lbl"
        )
        rel_rows = self._run(
            "MATCH ()-[r]->() RETURN type(r) AS rtype, count(*) AS cnt ORDER BY rtype"
        )
        n_count = sum(r["cnt"] for r in node_rows)
        r_count = sum(r["cnt"] for r in rel_rows)
        n_str = ", ".join(f"{r['lbl']}={r['cnt']}" for r in node_rows)
        r_str = ", ".join(f"{r['rtype']}={r['cnt']}" for r in rel_rows)
        return f"Neo4jGraph: {n_count} nodes ({n_str}), {r_count} rels ({r_str})"

    def __repr__(self) -> str:
        return self.summary()
