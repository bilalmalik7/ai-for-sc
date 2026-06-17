# MVP: Multi-Agent Scientific Discovery System

## Goal

**Multi-agent system that solves DiscoveryWorld Tutorial while constructing and using a Knowledge Graph.**

## Requirements

### Core Functionality

1. **DiscoveryWorld Integration**
   - Run DiscoveryWorld Tutorial benchmark (`"Tutorial"` scenario)
   - Use teleportation for movement (no navigation required)
   - Execute actions: TAKE, DROP, USE, TALK, READ, etc.
   - Process observations: location, objects, inventory, dialog, task progress

2. **Knowledge Graph Integration**
   - Write observations from DiscoveryWorld to Knowledge Graph
   - Read from Knowledge Graph to inform agent decisions
   - Actions based on KG-informed reasoning

3. **Multi-Agent Framework**
   - Agent framework skeleton (using Google ADK)
   - Agent coordination via sub-agents
   - Locally hosted LLM support