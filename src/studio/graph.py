"""Creative Director: wires the agents into a LangGraph with an autonomous revision loop."""

from __future__ import annotations

from functools import partial
from typing import Any

from langgraph.graph import END, START, StateGraph

from . import agents
from .agents import Deps
from .state import CampaignState


def route_after_critic(state: dict[str, Any]) -> str:
    if state.get("verdict") == "APPROVED":
        return "pm"
    if state.get("status") == "unapproved":
        return END  # revision cap reached; ends with the last attempt flagged
    if (state.get("critique") or {}).get("copy_feedback", "").strip():
        return "copywriter"
    return "designer"


def build_graph(deps: Deps):
    g = StateGraph(CampaignState)
    g.add_node("strategist", partial(agents.strategist, deps))
    g.add_node("copywriter", partial(agents.copywriter, deps))
    g.add_node("designer", partial(agents.designer, deps))
    g.add_node("critic", partial(agents.critic, deps))
    g.add_node("pm", partial(agents.pm, deps))

    g.add_edge(START, "strategist")
    g.add_edge("strategist", "copywriter")
    g.add_edge("copywriter", "designer")
    g.add_edge("designer", "critic")
    g.add_conditional_edges(
        "critic",
        route_after_critic,
        {"pm": "pm", "copywriter": "copywriter", "designer": "designer", END: END},
    )
    g.add_edge("pm", END)
    return g.compile()
