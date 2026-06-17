"""Tests for the agent configuration loader module."""

import pytest
from pathlib import Path

from saged.agents.core.loader import (
    CONFIGS_DIR,
    PROMPTS_DIR,
    list_agents,
    list_architectures,
    load_agent,
    load_architecture,
    load_prompt,
)


class TestDirectoryConstants:
    """Test that directory constants point to valid locations."""

    def test_configs_dir_exists(self):
        assert CONFIGS_DIR.exists()
        assert CONFIGS_DIR.is_dir()

    def test_prompts_dir_exists(self):
        assert PROMPTS_DIR.exists()
        assert PROMPTS_DIR.is_dir()

    def test_agents_config_dir_exists(self):
        agents_dir = CONFIGS_DIR / "agents"
        assert agents_dir.exists()
        assert agents_dir.is_dir()

    def test_architectures_config_dir_exists(self):
        arch_dir = CONFIGS_DIR / "architectures"
        assert arch_dir.exists()
        assert arch_dir.is_dir()


class TestListFunctions:
    """Test listing available configurations."""

    def test_list_agents_returns_list(self):
        agents = list_agents()
        assert isinstance(agents, list)

    def test_list_agents_includes_dw_action_agent(self):
        agents = list_agents()
        assert "dw_action_agent" in agents

    def test_list_architectures_returns_list(self):
        architectures = list_architectures()
        assert isinstance(architectures, list)

    def test_list_architectures_includes_single_agent(self):
        architectures = list_architectures()
        assert "single_agent" in architectures


class TestLoadAgent:
    """Test loading agents from YAML configuration."""

    def test_load_dw_action_agent(self):
        agent = load_agent("dw_action_agent.yaml")
        assert agent.name == "dw_action_agent"
        assert agent.model is not None

    def test_load_agent_has_instruction(self):
        agent = load_agent("dw_action_agent.yaml")
        assert agent.instruction is not None
        assert "DiscoveryWorld" in agent.instruction

    def test_load_nonexistent_agent_raises(self):
        with pytest.raises(FileNotFoundError):
            load_agent("nonexistent_agent.yaml")


class TestLoadArchitecture:
    """Test loading architecture configurations."""

    def test_load_single_agent_architecture(self):
        arch = load_architecture("single_agent")
        assert arch["name"] == "single_discovery"
        assert "agent" in arch
        assert "settings" in arch

    def test_architecture_has_description(self):
        arch = load_architecture("single_agent")
        assert arch["description"] != ""

    def test_architecture_settings(self):
        arch = load_architecture("single_agent")
        assert arch["settings"]["max_iterations"] == 10

    def test_architecture_agent_is_loaded(self):
        arch = load_architecture("single_agent")
        assert arch["agent"].name == "dw_action_agent"

    def test_load_nonexistent_architecture_raises(self):
        with pytest.raises(FileNotFoundError):
            load_architecture("nonexistent_architecture")


class TestLoadPrompt:
    """Test loading prompt templates."""

    def test_load_nonexistent_prompt_raises(self):
        with pytest.raises(FileNotFoundError):
            load_prompt("nonexistent/prompt.txt")
