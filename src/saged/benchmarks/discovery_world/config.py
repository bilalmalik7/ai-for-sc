import json
import zipfile
from pathlib import Path
from typing import Any, Optional, Literal, Union
from dataclasses import dataclass, field

# default values for neaby objects and action history gating
OBS_MAX_DIST_NEARBY_OBJECTS = 3
OBS_MAX_N_ACTION_HISTORY = 3  #  NOTE -1 for all

# region gating
FilterMode = Literal[0, 1]  # 0=blacklist, 1=whitelist


def _to_set_str(x: Any) -> set[str]:
    if x is None:
        return set()
    if isinstance(x, set):
        return {str(v) for v in x}
    if isinstance(x, (list, tuple)):
        return {str(v) for v in x}
    if isinstance(x, (str, int, float, bool)):
        return {str(x)}
    raise TypeError(f"Expected list/tuple/set/scalar/None, got {type(x)}")


def _filter_allows(mode: FilterMode, tags: set[str], name: str) -> bool:
    # Empty tags -> no filtering -> allow/include all
    if not tags:
        return True
    if mode == 0:  # blacklist
        return name not in tags
    # whitelist
    return name in tags


@dataclass
class BaseGate:
    """base for common mode+tags pattern."""

    filter_mode: FilterMode = 0  # default to blacklist
    filter_tags: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.filter_tags = _to_set_str(self.filter_tags)

    def allows(self, name: str) -> bool:
        return _filter_allows(self.filter_mode, self.filter_tags, name)

    @classmethod
    def _base_from_dict(cls, d: dict[str, Any]) -> dict[str, Any]:
        return {
            "filter_mode": d.get("filter_mode"),
            "filter_tags": _to_set_str(d.get("filter_tags")),
        }

    def _base_to_dict(self) -> dict[str, Any]:
        return {"filter_mode": int(self.filter_mode), "filter_tags": sorted(self.filter_tags)}


@dataclass
class ActionGate(BaseGate):
    """Configuration for action gating (restricting available actions)."""

    allow_teleport: bool = True
    allow_free_movement: bool = True
    allow_discovery_feed: bool = True
    ignore_location_constraints: bool = False  # NOTE not implemented yet
    ignore_inventory_constraints: bool = False  # NOTE not implemented yet

    def is_action_allowed(self, action_name: str) -> tuple[bool, str]:
        # name filter
        if not self.allows(action_name):
            if self.filter_mode == 0:  # NOTE handle empty tags
                return False, f"Action '{action_name}' is blacklisted"
            return False, f"Action '{action_name}' not in whitelist"

        # feature gates
        if not self.allow_teleport and action_name.startswith("TELEPORT"):
            return False, "Teleport actions are disabled"
        if not self.allow_discovery_feed and action_name.startswith("DISCOVERY_FEED"):
            return False, "Discovery feed actions are disabled"
        if not self.allow_free_movement and (
            action_name.startswith("MOVE_") or action_name.startswith("ROTATE_")
        ):
            return False, "Free movement actions are disabled"

        return True, "This is an allowed action"

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ActionGate":
        base = BaseGate._base_from_dict(d)
        return cls(
            **base,
            allow_teleport=bool(d.get("allow_teleport", True)),
            allow_free_movement=bool(d.get("allow_free_movement", True)),
            allow_discovery_feed=bool(d.get("allow_discovery_feed", True)),
            ignore_location_constraints=bool(d.get("ignore_location_constraints", False)),
            ignore_inventory_constraints=bool(d.get("ignore_inventory_constraints", False)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            **self._base_to_dict(),
            "allow_teleport": self.allow_teleport,
            "allow_free_movement": self.allow_free_movement,
            "allow_discovery_feed": self.allow_discovery_feed,
            "ignore_location_constraints": self.ignore_location_constraints,
            "ignore_inventory_constraints": self.ignore_inventory_constraints,
        }

    def __str__(self) -> str:
        return f"{self.__class__.__name__} whith values:\n({json.dumps(self.to_dict(), indent=2, sort_keys=True)})"


@dataclass
class ObservationGate(BaseGate):
    """Configuration for observation gating (filtering observation data)."""

    include_vision: bool = False  # NOTE vision default to false
    include_errors: bool = True
    include_ui: bool = True
    max_distance_nearby_objects: int = OBS_MAX_DIST_NEARBY_OBJECTS
    max_n_last_actions: int = OBS_MAX_N_ACTION_HISTORY  # NOTE -1 for all

    def filter_observation(self, obs: dict) -> dict:
        filtered: dict[str, Any] = {}
        # vision
        if self.include_vision:
            filtered["vision"] = obs.get("vision", {})
        # errors
        if self.include_errors:
            filtered["errors"] = obs.get("errors", [])
        # ui
        if self.include_ui:
            filtered["ui"] = obs.get("ui", {})
            # filter ui subfields
            filtered["ui"] = self._filter_ui(filtered["ui"])

        return filtered

    def _filter_ui(self, ui: dict) -> dict:
        filtered_ui: dict[str, Any] = {}

        for key, value in ui.items():
            # apply tag filter to UI keys
            if not self.allows(key):
                continue
            # filter nearby objects
            if key == "nearbyObjects" and self.allows(key):
                value = self.filter_nearby_objects(value)

            # filter action history
            if key == "Last_n_actions" and self.allows(key):
                value = self._filter_last_n_actions(value)

            filtered_ui[key] = value

        return filtered_ui

    def filter_nearby_objects(self, nearby_objects) -> dict:
        filtered_directions = {}
        objects_tmp: dict = nearby_objects.get("objects", {})
        for direction in objects_tmp.keys():
            filtered_objs = []
            for obj in objects_tmp[direction]:
                if obj.get("distance", 0) <= self.max_distance_nearby_objects:
                    filtered_objs.append(obj)
            filtered_directions[direction] = filtered_objs
        nearby_objects["objects"] = filtered_directions
        return nearby_objects

    def _filter_last_n_actions(self, action_history) -> list[dict]:
        if self.max_n_last_actions == -1:
            return action_history
        if self.max_n_last_actions <= 0:
            return []

        # sort by step
        action_history = sorted(action_history, key=lambda x: x.get("step", 0))
        return action_history[-self.max_n_last_actions :]

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ObservationGate":
        base = BaseGate._base_from_dict(d)
        return cls(
            **base,
            include_vision=bool(d.get("include_vision", False)),
            include_errors=bool(d.get("include_errors", True)),
            include_ui=bool(d.get("include_ui", True)),
            max_distance_nearby_objects=int(d.get("max_distance_nearby_objects", 3)),
            max_n_last_actions=int(d.get("max_n_last_actions", 0)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            **self._base_to_dict(),
            "include_vision": self.include_vision,
            "include_errors": self.include_errors,
            "include_ui": self.include_ui,
            "max_distance_nearby_objects": self.max_distance_nearby_objects,
            "max_n_last_actions": self.max_n_last_actions,
        }

    def __str__(self) -> str:
        return f"{self.__class__.__name__} with values:\n({json.dumps(self.to_dict(), indent=2, sort_keys=True)})"


@dataclass
class GateConfig:
    """Combined gating configuration."""

    action_gate: ActionGate = field(default_factory=ActionGate)
    observation_gate: ObservationGate = field(default_factory=ObservationGate)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "GateConfig":
        return cls(
            action_gate=ActionGate.from_dict(d.get("action_gate", {})),
            observation_gate=ObservationGate.from_dict(d.get("observation_gate", {})),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "action_gate": self.action_gate.to_dict() if self.action_gate else None,
            "observation_gate": self.observation_gate.to_dict() if self.observation_gate else None,
        }

    def __str__(self) -> str:
        return f"{self.__class__.__name__} with values:\n({json.dumps(self.to_dict(), indent=2, sort_keys=True)})"


# region logging
def _json_default(o: Any):
    try:
        return str(o)
    except Exception:
        return repr(o)


# simple chunk logger keep files more manageable)
class ChunkLogger:
    """
    buffer logger to avoid memory overflow and large files:
      - buffers step entries in memory
      - flushes to disk every N steps
      - each chunk file is a JSON array: [ {step_entry}, {step_entry}, ... ]
    """

    def __init__(
        self,
        out_dir: Union[str, Path],
        base_name: str,
        chunk_steps: int = 100,
        compress: bool = False,
        indent: Optional[int] = 2,
        sort_keys: bool = False,
        ensure_ascii: bool = False,
        json_default=_json_default,
        **kwargs,
    ):
        """Initialize the ChunkLogger.
        Args:
            out_dir: Directory to save log files.
            base_name: Base name for log files, e.g. 'agent0_log' -> agent0_log.part0000.json, agent0_log.part0001.json, ...
            chunk_steps: Number of steps to buffer before flushing to disk.
            compress: Whether to zip compress the log files.
            indent: JSON indent level for pretty printing (default: None for compact).
            sort_keys: Whether to sort keys in JSON output (default: False).
            ensure_ascii: Whether to escape non-ASCII characters in JSON output (default: False).
            json_default: Default function for JSON serialization of non-serializable objects (default: _json_default).
            **kwargs: Additional keyword arguments to include in log info.
        """
        self.out_dir = Path(out_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)

        self.base_name = base_name
        self.chunk_steps = max(1, int(chunk_steps))
        self.compress = bool(compress)

        self.indent = indent
        self.sort_keys = bool(sort_keys)
        self.ensure_ascii = bool(ensure_ascii)
        self.json_default = json_default

        self._buf: dict = {}
        self._part: int = 0
        self.steps_recorded: int = 0

        # metadata
        self.metadata = {
            "chunkSteps": self.chunk_steps,
            "numParts": self._part,
            "totalStepsRecorded": self.steps_recorded,
            "chunks": [],
        }
        self.logInfo = {**kwargs}

        self.meta = {
            "logInfo": self.logInfo,
            "metadata": self.metadata,
        }

        self._meta_path = self.out_dir / f"{self.base_name}.meta.json"
        self._write_meta()

        # add me
        self._buf = self._init_buf()

    def _init_buf(self):
        buf = {
            "metadata": self.metadata,
            "logInfo": self.logInfo,
            "interactHistory": [],
        }
        return buf

    def _write_meta(self):
        self._meta_path.write_text(
            json.dumps(
                self.meta,
                ensure_ascii=self.ensure_ascii,
                indent=self.indent,
                sort_keys=self.sort_keys,
                default=self.json_default,
            ),
            encoding="utf-8",
        )

    def updateMeta(self, update_dict: dict):
        self.meta.update(update_dict)
        self._write_meta()
        return self.meta

    def add_entry(self, step_entry: dict):
        self._buf["interactHistory"].append(step_entry)
        if len(self._buf["interactHistory"]) >= self.chunk_steps:
            self.flush()

    def flush(self):
        if not self._buf:
            return

        ext = ".json.gz" if self.compress else ".json"
        path = self.out_dir / f"{self.base_name}.part{self._part:04d}{ext}"

        # add indexed part number and number of steps to the metadata
        self._part += 1
        # update steps recorded
        previous_steps = self.steps_recorded
        self.steps_recorded += len(self._buf["interactHistory"])

        self.metadata["numParts"] = self._part
        self.metadata["totalStepsRecorded"] = self.steps_recorded

        current_chunk = {
            "partIdx": self._part,
            "stepsRecorded": len(self._buf["interactHistory"]),
            "stepsCumulative": self.steps_recorded,
            "startStep": previous_steps,
            "endStep": self.steps_recorded,
            "verboseFolder": str(self.out_dir.resolve()),
            "verboseLogFilename": str(path.resolve()),
            "verboseLogFilenameNoPathNoExt": path.stem,
        }
        self.metadata["chunks"].append(current_chunk)
        # update numParts in all previous chunks
        for chunk in self.metadata["chunks"]:
            chunk["numParts"] = self._part

        self.updateMeta(
            {
                "metadata": self.metadata,
            }
        )

        logging_info = {
            **self.logInfo,
            **current_chunk,
        }

        self._buf.update(
            {
                "metadata": self.metadata,
                "logInfo": logging_info,
            }
        )

        txt = json.dumps(
            self._buf,
            ensure_ascii=self.ensure_ascii,
            indent=self.indent,
            sort_keys=self.sort_keys,
            default=self.json_default,
        )
        data = txt.encode("utf-8")

        if self.compress:
            path_zip = path.with_suffix(".zip")
            with zipfile.ZipFile(path_zip, "w", compression=zipfile.ZIP_DEFLATED) as zipf:
                zipf.writestr(path.name, data)
                zipf.close()
        else:
            path.write_bytes(data)

        self._buf = self._init_buf()

    def close(self):
        self.flush()
