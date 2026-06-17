import json
from enum import Enum, StrEnum
from typing import TypedDict


# ---------------------------------------------------------------------------
# Shared primitives (mirrored from schema_example.py)
# ---------------------------------------------------------------------------


class DataType(Enum):
    INT = "int"
    FLOAT = "float"
    STR = "str"
    BOOLEAN = "boolean"
    DATETIME = "datetime"

    def parse(self, value: str):
        if self == DataType.INT:
            return int(value)
        elif self == DataType.FLOAT:
            return float(value)
        elif self == DataType.STR:
            return value
        elif self == DataType.BOOLEAN:
            return value.strip().lower() in ("true", "1", "yes")
        elif self == DataType.DATETIME:
            from datetime import datetime

            return datetime.fromisoformat(value)
        else:
            raise ValueError(f"Unsupported data type: {self}")


class PropertyMetadata(TypedDict):
    label: str
    description: str
    dtype: DataType


# ---------------------------------------------------------------------------
# KG Schema
# ---------------------------------------------------------------------------


class DemoKGSchema:
    """DiscoveryWorld KG schema — minimal demo with 4 node types & 4 relationships."""

    # ---- helpers ----------------------------------------------------------

    @staticmethod
    def parse_properties(
        raw_props: dict[str, str],
        metadata: dict[str, PropertyMetadata],
    ) -> dict[str, object]:
        """Parse raw string properties according to metadata dtypes."""
        parsed: dict[str, object] = {}
        for key, raw_val in raw_props.items():
            meta = metadata.get(key)
            if not meta:
                parsed[key] = raw_val
            elif raw_val is not None:
                try:
                    parsed[key] = meta["dtype"].parse(raw_val)
                except Exception as e:
                    raise ValueError(f"Error parsing '{key}': {e}")
        return parsed

    # ======================================================================
    # NODE LABELS
    # ======================================================================

    class NodeLabel(StrEnum):
        OBJECT = "Object"  # world Object / item from DW
        AGENT = "Agent"  # the player-Agent or NPC
        LOCATION = "Location"  # named teleport-reachable place
        STEP = "Step"  # discrete environment tick
        MECHANISM = "Mechanism"  # mechanism or process
        CONCEPT = "Concept"  # abstract concept

    # ======================================================================
    # RELATIONSHIP LABELS
    # ======================================================================

    class RelationshipLabel(StrEnum):
        LOCATED_AT = "LOCATED_AT"  # Object/Agent → Location
        LAST_SEEN_AT_STEP = "LAST_SEEN_AT_STEP"  # Object/Agent → Step
        HAS = "HAS"  # Agent → Object (inventory)
        CONTAINS = "CONTAINS"  # Object -> Object
        INVOLVES = "INVOLVES"  # Mechanism -> Object/Agent/Location
        IS_A = "IS_A"  # Concept -> Concept (taxonomy), CONCEPT → Node (classification), etc.

    # ======================================================================
    # RELATIONSHIP ENDPOINTS  (source_label, target_label)
    # ======================================================================

    RELATIONSHIP_ENDPOINTS: dict[
        "DemoKGSchema.RelationshipLabel",
        list[tuple["DemoKGSchema.NodeLabel", "DemoKGSchema.NodeLabel"]],
    ] = {
        RelationshipLabel.LOCATED_AT: [
            (NodeLabel.OBJECT, NodeLabel.LOCATION),
        ],
        RelationshipLabel.LAST_SEEN_AT_STEP: [
            (NodeLabel.OBJECT, NodeLabel.STEP),
        ],
        RelationshipLabel.HAS: [
            (NodeLabel.AGENT, NodeLabel.OBJECT),
        ],
        RelationshipLabel.CONTAINS: [
            (NodeLabel.OBJECT, NodeLabel.OBJECT),
        ],
        RelationshipLabel.INVOLVES: [
            (NodeLabel.MECHANISM, NodeLabel.OBJECT),
            (NodeLabel.MECHANISM, NodeLabel.AGENT),
            (NodeLabel.MECHANISM, NodeLabel.LOCATION),
        ],
        RelationshipLabel.IS_A: [
            (NodeLabel.CONCEPT, NodeLabel.CONCEPT),
            (NodeLabel.CONCEPT, NodeLabel.OBJECT),
            (NodeLabel.CONCEPT, NodeLabel.AGENT),
            (NodeLabel.CONCEPT, NodeLabel.LOCATION),
            (NodeLabel.CONCEPT, NodeLabel.STEP),
            (NodeLabel.CONCEPT, NodeLabel.MECHANISM),
        ],
    }

    # ======================================================================
    # ATTRIBUTES  (StrEnum per node type)
    # ======================================================================

    class Attributes:
        # -- Node attributes -----------------------------------------------

        class Object(StrEnum):
            UUID = "uuid"  # str — DW Object UUID
            NAME = "name"  # str — human-readable name
            TYPE = "type"  # str — e.g. "Object", "npc", "item"
            DESCRIPTION = "description"  # str — free-text description

        class Agent(StrEnum):
            UUID = "uuid"  # str — DW Agent UUID
            NAME = "name"  # str — Agent name
            TYPE = "type"  # str — e.g. "player", "npc"
            DESCRIPTION = "description"  # str — free-text description

        class Location(StrEnum):
            NAME = "name"  # str — teleport Location name
            COORDINATES = "coordinates"  # str — JSON grid coords (optional)

        class Step(StrEnum):
            STEP_ID = "step_id"  # int — DW Step counter
            TIMESTAMP = "timestamp"  # datetime — wall-clock (optional)

        class Mechanism(StrEnum):
            NAME = "name"  # str — mechanism name
            DESCRIPTION = "description"  # str — free-text description

        class Concept(StrEnum):
            NAME = "name"  # str — concept name
            DESCRIPTION = "description"  # str — free-text description

    # ======================================================================
    # PROPERTY METADATA  (label, description, dtype per attribute key)
    # ======================================================================

    # -- Node metadata ------------------------------------------------------

    OBJECT_METADATA: dict[str, PropertyMetadata] = {
        Attributes.Object.UUID.value: {
            "label": "UUID",
            "description": "DiscoveryWorld Object UUID.",
            "dtype": DataType.STR,
        },
        Attributes.Object.NAME.value: {
            "label": "Name",
            "description": "Human-readable name of the Object.",
            "dtype": DataType.STR,
        },
        Attributes.Object.TYPE.value: {
            "label": "Type",
            "description": "Object category (item, etc.).",
            "dtype": DataType.STR,
        },
        Attributes.Object.DESCRIPTION.value: {
            "label": "Description",
            "description": "Free-text description of the Object.",
            "dtype": DataType.STR,
        },
    }

    AGENT_METADATA: dict[str, PropertyMetadata] = {
        Attributes.Agent.UUID.value: {
            "label": "UUID",
            "description": "DiscoveryWorld Agent UUID.",
            "dtype": DataType.STR,
        },
        Attributes.Agent.NAME.value: {
            "label": "Name",
            "description": "Agent name.",
            "dtype": DataType.STR,
        },
        Attributes.Agent.TYPE.value: {
            "label": "Type",
            "description": "Object category (player, actor, npc, etc.).",
            "dtype": DataType.STR,
        },
        Attributes.Agent.DESCRIPTION.value: {
            "label": "Description",
            "description": "Free-text description of the Object.",
            "dtype": DataType.STR,
        },
    }

    LOCATION_METADATA: dict[str, PropertyMetadata] = {
        Attributes.Location.NAME.value: {
            "label": "Name",
            "description": "Teleport Location name in DiscoveryWorld.",
            "dtype": DataType.STR,
        },
        Attributes.Location.COORDINATES.value: {
            "label": "Coordinates",
            "description": "Grid coordinates (JSON-encoded, optional).",
            "dtype": DataType.STR,
        },
    }

    STEP_METADATA: dict[str, PropertyMetadata] = {
        Attributes.Step.STEP_ID.value: {
            "label": "Step ID",
            "description": "DiscoveryWorld environment Step counter.",
            "dtype": DataType.INT,
        },
        Attributes.Step.TIMESTAMP.value: {
            "label": "Timestamp",
            "description": "Wall-clock time when the Step was recorded.",
            "dtype": DataType.DATETIME,
        },
    }
    MECHANISM_METADATA: dict[str, PropertyMetadata] = {
        Attributes.Mechanism.NAME.value: {
            "label": "Name",
            "description": "Mechanism name.",
            "dtype": DataType.STR,
        },
        Attributes.Mechanism.DESCRIPTION.value: {
            "label": "Description",
            "description": "Free-text description of the Mechanism.",
            "dtype": DataType.STR,
        },
    }
    CONCEPT_METADATA: dict[str, PropertyMetadata] = {
        Attributes.Concept.NAME.value: {
            "label": "Name",
            "description": "Concept name.",
            "dtype": DataType.STR,
        },
        Attributes.Concept.DESCRIPTION.value: {
            "label": "Description",
            "description": "Free-text description of the Concept.",
            "dtype": DataType.STR,
        },
    }

    # -- Relationship metadata (none of the 4 demo rels carry properties) ---
    # Kept as empty dicts for structural consistency.

    LOCATED_AT_METADATA: dict[str, PropertyMetadata] = {}
    SEEN_AT_STEP_METADATA: dict[str, PropertyMetadata] = {}
    HAS_METADATA: dict[str, PropertyMetadata] = {}
    CONTAINS_METADATA: dict[str, PropertyMetadata] = {}
    INVOLVES_METADATA: dict[str, PropertyMetadata] = {}
    IS_A_METADATA: dict[str, PropertyMetadata] = {}

    # ======================================================================
    # METADATA MAPS  (populated after class body, see bottom of module)
    # ======================================================================

    NODE_ATTRIBUTE_METADATA_MAP: dict["DemoKGSchema.NodeLabel", dict[str, PropertyMetadata]] = {}
    RELATIONSHIP_ATTRIBUTE_METADATA_MAP: dict[
        "DemoKGSchema.RelationshipLabel", dict[str, PropertyMetadata]
    ] = {}

    # ======================================================================
    # UTILITY METHODS
    # ======================================================================

    @staticmethod
    def get_attributes_summary_json(entity: str | None = None) -> str:
        """Return a JSON summary of attribute labels & descriptions for a given
        node or relationship type."""
        ent = (entity or "").strip().lower()

        meta = None
        # try node labels
        node_enum = next((n for n in DemoKGSchema.NodeLabel if n.value == ent), None)
        if node_enum is not None:
            meta = DemoKGSchema.NODE_ATTRIBUTE_METADATA_MAP.get(node_enum)

        # try relationship labels
        if meta is None:
            rel_enum = next(
                (r for r in DemoKGSchema.RelationshipLabel if r.value == ent),
                None,
            )
            if rel_enum is not None:
                meta = DemoKGSchema.RELATIONSHIP_ATTRIBUTE_METADATA_MAP.get(rel_enum)

        summary: dict[str, dict[str, str]] = {}
        if meta:
            for key, pm in meta.items():
                summary[key] = {
                    "label": pm.get("label", ""),
                    "description": pm.get("description", ""),
                }
        return json.dumps(summary, ensure_ascii=False, indent=2)

    @staticmethod
    def get_cypher_prompt_context(include_descriptions: bool = False) -> str:
        """Return a concise prompt-context string describing the KG schema for
        LLMs.  Lists node labels, relationship types with endpoints, and
        attribute keys."""

        def snake_to_pascal(s: str) -> str:
            return "".join(p.capitalize() for p in s.split("_"))

        node_labels = [lbl.value for lbl in DemoKGSchema.NodeLabel]
        rel_labels = [rel.value for rel in DemoKGSchema.RelationshipLabel]

        # collect node attribute keys
        node_attr_map: dict[str, list[str]] = {}
        for lbl in node_labels:
            cls_name = snake_to_pascal(lbl)
            attr_enum = getattr(DemoKGSchema.Attributes, cls_name, None)
            if isinstance(attr_enum, type) and issubclass(attr_enum, StrEnum):
                node_attr_map[lbl] = [e.value for e in attr_enum.__members__.values()]

        # collect relationship attribute keys
        rel_attr_map: dict[str, list[str]] = {}
        for rl in rel_labels:
            cls_name = snake_to_pascal(rl)
            attr_enum = getattr(DemoKGSchema.Attributes, cls_name, None)
            if (
                attr_enum is not None
                and isinstance(attr_enum, type)
                and issubclass(attr_enum, StrEnum)
            ):
                rel_attr_map[rl] = [e.value for e in attr_enum.__members__.values()]

        lines: list[str] = []
        lines.append("Knowledge Graph Schema Context (for Cypher)")
        lines.append("")

        # node labels
        lines.append("Node labels:")
        for nl in sorted(node_labels):
            lines.append(f"  - {nl}")
        lines.append("")

        # relationships with endpoints
        lines.append("Relationship types and endpoints (source -> target):")
        for rel_enum in sorted(DemoKGSchema.RelationshipLabel, key=lambda x: x.value):
            endpoints = DemoKGSchema.RELATIONSHIP_ENDPOINTS.get(rel_enum, [])
            if endpoints:
                pairs = ", ".join(f"{src.value} -> {tgt.value}" for src, tgt in endpoints)
                lines.append(f"  - {rel_enum.value}: {pairs}")
        lines.append("")

        # node attributes
        lines.append("Node attributes (by label):")
        for nl in sorted(node_labels):
            if include_descriptions:
                enum_label = next((e for e in DemoKGSchema.NodeLabel if e.value == nl), None)
                meta = (
                    DemoKGSchema.NODE_ATTRIBUTE_METADATA_MAP.get(enum_label) if enum_label else None
                )
                if meta:
                    lines.append(f"  - {nl}:")
                    for key, pm in sorted(meta.items()):
                        dtype = str(pm.get("dtype", ""))
                        desc = pm.get("description", "")
                        lines.append(f"      {key}: {desc} ({dtype})")
                    continue
            attrs = node_attr_map.get(nl, [])
            if attrs:
                lines.append(f"  - {nl}: {', '.join(sorted(attrs))}")
        lines.append("")

        # relationship attributes (empty for demo, but kept for consistency)
        lines.append("Relationship attributes (by type):")
        for rl in sorted(rel_labels):
            if include_descriptions:
                rel_e = next(
                    (r for r in DemoKGSchema.RelationshipLabel if r.value == rl),
                    None,
                )
                meta = (
                    DemoKGSchema.RELATIONSHIP_ATTRIBUTE_METADATA_MAP.get(rel_e) if rel_e else None
                )
                if meta:
                    lines.append(f"  - {rl}:")
                    for key, pm in sorted(meta.items()):
                        dtype = str(pm.get("dtype", ""))
                        desc = pm.get("description", "")
                        lines.append(f"      {key}: {desc} ({dtype})")
                    continue
            attrs = rel_attr_map.get(rl, [])
            if attrs:
                lines.append(f"  - {rl}: {', '.join(sorted(attrs))}")
        lines.append("")

        lines.append("Conventions:")
        lines.append("  - Use dot notation for properties (e.g., o.uuid AS uuid).")
        lines.append("  - Use explicit labels and relationship types as listed above.")

        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Populate metadata maps after class definition
# ---------------------------------------------------------------------------
DemoKGSchema.NODE_ATTRIBUTE_METADATA_MAP = {
    DemoKGSchema.NodeLabel.OBJECT: DemoKGSchema.OBJECT_METADATA,
    DemoKGSchema.NodeLabel.AGENT: DemoKGSchema.AGENT_METADATA,
    DemoKGSchema.NodeLabel.LOCATION: DemoKGSchema.LOCATION_METADATA,
    DemoKGSchema.NodeLabel.STEP: DemoKGSchema.STEP_METADATA,
    DemoKGSchema.NodeLabel.MECHANISM: DemoKGSchema.MECHANISM_METADATA,
    DemoKGSchema.NodeLabel.CONCEPT: DemoKGSchema.CONCEPT_METADATA,
}

DemoKGSchema.RELATIONSHIP_ATTRIBUTE_METADATA_MAP = {
    DemoKGSchema.RelationshipLabel.LOCATED_AT: DemoKGSchema.LOCATED_AT_METADATA,
    DemoKGSchema.RelationshipLabel.LAST_SEEN_AT_STEP: DemoKGSchema.SEEN_AT_STEP_METADATA,
    DemoKGSchema.RelationshipLabel.HAS: DemoKGSchema.HAS_METADATA,
    DemoKGSchema.RelationshipLabel.CONTAINS: DemoKGSchema.CONTAINS_METADATA,
    DemoKGSchema.RelationshipLabel.INVOLVES: DemoKGSchema.INVOLVES_METADATA,
    DemoKGSchema.RelationshipLabel.IS_A: DemoKGSchema.IS_A_METADATA,
}
