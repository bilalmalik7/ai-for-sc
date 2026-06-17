from typing import Any, Optional
from google.adk.tools import ToolContext
import logging

logger = logging.getLogger(__name__)


def update_hypothesis_plan_knowledge_gained(
    tool_context: ToolContext,
    hypothesis: Optional[str] = None,
    plan: Optional[str] = None,
    important_gained_knowledge: Optional[str] = None,
) -> dict[str, Any]:
    """updates the running hypothesis and plan for the current discovery challenge
    Args:
        hypothesis: the agent's current running hypothesis about the discovery challenge, which may evolve over time as the agent gathers more information and insights.
        plan: the agent's current running plan for how to approach solving the discovery challenge, which may also evolve over time as the agent tests different actions and learns from the outcomes.
        important_knowledge_gained: any important knowledge gained from recent actions or observations that should be recorded in the tool context for future reference.

        **you can choose to update only a subset of or all of these fields at each call depending on what has changed. for example:**
    Returns:
    A dictionary of the outcome:
    on success: status is 'success'
    on failure: status is 'error' and includes an error message.
    """

    if hypothesis is not None and hypothesis.strip() != "":
        tool_context.state["running_hypothesis"] = hypothesis
    if plan is not None and plan.strip() != "":
        tool_context.state["running_plan"] = plan

    if important_gained_knowledge:
        if "gained_knowledge" not in tool_context.state:
            tool_context.state["gained_knowledge"] = []
        tool_context.state["gained_knowledge"].append(important_gained_knowledge)

    return {
        "status": "success",
    }


def get_current_hypothesis_plan_knowledge_gained(tool_context: ToolContext) -> dict[str, Any]:
    """retrieves the current running hypothesis, plan and important knowledge gained so far from the tool context
    Returns:
        A dictionary of the outcome:
        on success: status is 'success' and includes:
            - current running hypothesis
            - current running plan
            - list of all added geined important knowledge bits so far
        on failure: status is 'error' and includes an error message.
    """
    return {
        "status": "success",
        "running_hypothesis": tool_context.state.get("running_hypothesis", ""),
        "running_plan": tool_context.state.get("running_plan", ""),
        "important_knowledge_gained": tool_context.state.get("gained_knowledge", []),
    }
