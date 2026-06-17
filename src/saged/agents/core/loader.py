"""Loader module for configuration-driven agent and architecture management."""

import importlib
import logging
from pathlib import Path
from typing import Any

import yaml

from saged.agents.core.base_agent import create_agent
from saged.agents.core.tools import TOOLS_REGISTERY, TOOLSET_REGISTRY_NEED_INIT

logger = logging.getLogger(__name__)

# configs/ lives at the project root, two levels above src/
CONFIGS_DIR = Path(__file__).parents[4] / "configs"
PROMPTS_DIR = Path(__file__).parent.parent / "prompts"


def _import_tool(dotted_path: str):
    """Import a tool function by its dotted module path.

    Args:
        dotted_path: e.g. "agents.tools.observe_environment"

    Returns:
        The callable tool function.
    """
    module_path, _, func_name = dotted_path.rpartition(".")
    module = importlib.import_module(module_path)
    return getattr(module, func_name)


def _import_callback(dotted_path: str):
    """Import a callback by its dotted module path.

    Args:
        dotted_path: e.g. "saged.agents.core.callbacks.init_context_state"

    Returns:
        The callable callback.
    """
    module_path, _, func_name = dotted_path.rpartition(".")
    module = importlib.import_module(module_path)
    return getattr(module, func_name)

def _resolve_tools(
    tools_names: list,
    toolsets: dict,
    extar_tools: dict,
) -> list:
    """Resolve YAML-configured tools/toolsets and merge runtime-injected tools.
    Args:
        tools_names: Tool names from YAML. Each item may be either:
            - a string registry key
            - a dict with a ``name`` key of dotted path.
        toolsets_names: Toolset names from YAML. Each item may be either:
            - a string registry key, or
            - a dict with a ``name`` key of dotted path..
        extar_tools: Optional runtime-injected tools/toolsets.

    Returns:
        A list of resolved tools/toolsets.
    """
    resolved_tools = []

    def _extract_name(item: Any) -> str | None:
        if isinstance(item, str):
            return item
        if isinstance(item, dict):
            name = item.get("name")
            if isinstance(name, str):
                return name
        return None
    
    def _normalize_tool_filter(value: Any) -> list[str] | None:
        if value is None:
            return None

        if isinstance(value, list):
            names = [name for name in value if isinstance(name, str) and name.strip()]
            return names or None

        if isinstance(value, str) and value.strip():
            return [value]

        logger.warning("Invalid toolset filter config: %s", value)
        return None

    for item in tools_names:
        tool_name = _extract_name(item)
        if not tool_name:
            logger.warning("Ignoring invalid tool config: %s", item)
            continue

        # check if tool is passed explicity in extra_tools
        tool = extar_tools.get(tool_name)
        if tool is not None:
            resolved_tools.append(tool)
            continue
        # then check if it is in registary 
        tool = TOOLS_REGISTERY.get(tool_name)
        if tool is not None:
            resolved_tools.append(tool)
            continue
        # then try to load it directly
        try:
            resolved_tools.append((_import_tool(tool_name)))
        except Exception:
            logger.exception("Failed to resolve tool: %s", tool_name)
            # raise
    
    # same processure for as tools for toolsets
    for toolset_name, raw_filter in (toolsets or {}).items():
        if not isinstance(toolset_name, str) or not toolset_name.strip():
            logger.warning("Ignoring invalid toolset name: %s", toolset_name)
            continue

        tool_filter = _normalize_tool_filter(raw_filter)
        toolset = extar_tools.get(toolset_name)
        if toolset is not None:
            toolset.tool_filter = tool_filter
            resolved_tools.append(toolset)
            continue

        try:
            resolved_tools.append((_import_tool(toolset_name)))
        except Exception:
            logger.exception("Failed to resolve toolset: %s", toolset_name)
            # raise

    return resolved_tools


def _resolve_callbacks(callbacks_cfg: dict | None, extra_callbacks: dict | None) -> dict:
    """Resolve callback dotted paths to callables and merge with extras.

    Args:
        callbacks_cfg: Raw callbacks dict from YAML (values are dotted paths or lists).
        extra_callbacks: Runtime-injected callbacks (already callables).

    Returns:
        Dict ready to be passed as **kwargs to create_agent().
    """
    result = {}
    if callbacks_cfg:
        for key, val in callbacks_cfg.items():
            if isinstance(val, str):
                result[key] = _import_callback(val)
            elif isinstance(val, list):
                result[key] = [_import_callback(v) for v in val]
            else:
                logger.warning("Ignoring invalid callback config: %s = %s", key, val)
    if extra_callbacks:
        for key, val in extra_callbacks.items():
            existing = result.get(key)
            if existing is None:
                result[key] = val
            elif isinstance(existing, list):
                if isinstance(val, list):
                    result[key] = existing + val
                else:
                    result[key] = existing + [val]
            else:
                if isinstance(val, list):
                    result[key] = [existing] + val
                else:
                    result[key] = [existing, val]
    return result


def load_prompt(prompt_path: str) -> str:
    """Load a prompt template from the prompts/ directory."""
    full_path = PROMPTS_DIR / prompt_path
    if not full_path.exists():
        raise FileNotFoundError(f"Prompt file not found: {full_path}")
    return full_path.read_text()


def load_agent(
    config_path: str,
    add_tools_lookup: dict | None = None,
    extra_callbacks: dict | None = None,
    sub_agents: list | None = None,
    extra_create_agent_kwargs: dict | None = None,
):
    """Load an agent from a YAML configuration file.

    Parses the YAML and creates an LlmAgent via create_agent(), so the
    active provider (KISSKI or Gemini) is respected via resolve_model().

    The YAML format:
        name: my_agent
        model: gemini-2.5-flash   # optional; used as hint for Gemini provider
        description: ...
        instruction: |
          ...
        tools:
          - name: agents.tools.observe_environment  # optional static tools
        callbacks:  # optional ADK callbacks
          before_agent_callback: saged.agents.core.callbacks.init_context_state
          after_tool_callback:
            - saged.agents.core.callbacks.log_tool_call

    Args:
        config_path: Path relative to configs/agents/, e.g. "dw_action_agent.yaml"
        extra_toolsets: Optional list of BaseToolset instances to inject at runtime
                        (e.g. DiscoveryWorldToolset bound to a live env instance).
        extra_callbacks: Optional dict of runtime callbacks to merge with YAML ones.
        sub_agents: Optional list of already-loaded LlmAgent instances.

    Returns:
        Configured LlmAgent instance.
    """
    if not str(config_path).endswith(".yaml"):
        config_path = str(config_path) + ".yaml"
    full_path = CONFIGS_DIR / "agents" / config_path
    if not full_path.exists():
        # Fallback to temp directory
        full_path = CONFIGS_DIR / "temp" / "agents" / config_path
    if not full_path.exists():
        raise FileNotFoundError(f"Agent config not found: {full_path}")

    logger.info(f"Loading agent from: {full_path}")
    with open(full_path) as f:
        config = yaml.safe_load(f)

    tools = _resolve_tools(config.get("tools",[]), config.get("toolsets",[]), add_tools_lookup or {})
    callbacks = _resolve_callbacks(config.get("callbacks"), extra_callbacks)

    if not isinstance(extra_create_agent_kwargs, dict):
        extra_create_agent_kwargs = {}

    return create_agent(
        name=config["name"],
        model=config.get("model"),
        description=config.get("description", ""),
        instruction=config.get("instruction", ""),
        tools=tools,
        sub_agents=sub_agents or [],
        **callbacks,
        **extra_create_agent_kwargs,
    )


def load_architecture(
    name: str, add_tools_lookup: dict | None = None, extra_callbacks: dict | None = None, extra_create_agent_kwargs:dict | None = None
) -> dict[str, Any]:
    """Load an architecture configuration and its root agent.

    Args:
        name: Architecture name without extension, e.g. "single_agent"
        extra_toolsets: Passed through to load_agent() for runtime tool injection.
        extra_callbacks: Passed through to load_agent() for runtime callback injection.

    Returns:
        Dict with keys: name, description, agent, settings.
    """
    arch_path = CONFIGS_DIR / "architectures" / f"{name}.yaml"
    if not arch_path.exists():
        arch_path = CONFIGS_DIR / "temp" / "architectures" / f"{name}.yaml"
    if not arch_path.exists():
        raise FileNotFoundError(f"Architecture config not found: {arch_path}")

    logger.info(f"Loading architecture: {name}")
    with open(arch_path) as f:
        config = yaml.safe_load(f)

    # Load sub-agents if specified in the architecture config
    sub_agents = None
    if "sub_agents" in config:
        sub_agents = [
            load_agent(sub, add_tools_lookup=add_tools_lookup, extra_callbacks=extra_callbacks, extra_create_agent_kwargs=extra_create_agent_kwargs)
            for sub in config["sub_agents"]
        ]

    return {
        "name": config["name"],
        "description": config.get("description", ""),
        "agent": load_agent(
            config_path=config["root_agent"],
            add_tools_lookup=add_tools_lookup,
            extra_callbacks=extra_callbacks,
            sub_agents=sub_agents,
            extra_create_agent_kwargs=extra_create_agent_kwargs,
        ),
        "settings": config.get("settings", {}),
    }


def list_architectures() -> list[str]:
    """List available architecture names (without .yaml extension)."""
    arch_dir = CONFIGS_DIR / "architectures"
    if not arch_dir.exists():
        return []
    return sorted(p.stem for p in arch_dir.glob("*.yaml"))


def list_agents() -> list[str]:
    """List available agent config names (without .yaml extension)."""
    agents_dir = CONFIGS_DIR / "agents"
    if not agents_dir.exists():
        return []
    return sorted(p.stem for p in agents_dir.glob("*.yaml"))
