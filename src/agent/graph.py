"""LangGraph state machine for the financial analysis agent.

Graph:
  classify → [refuse | lookup_facts]
  lookup_facts → compute_metrics → retrieve_narrative → synthesize
  synthesize → verify
  verify → [final_answer | synthesize (retry) | refuse]
"""

from __future__ import annotations

from langgraph.graph import END, START, StateGraph

from src.agent.nodes import (
    classify,
    compute_metrics,
    final_answer,
    lookup_facts,
    refuse,
    retrieve_narrative,
    route_after_classify,
    route_after_verify,
    synthesize,
    verify,
)
from src.agent.state import AgentState


def build_graph() -> StateGraph:
    g = StateGraph(AgentState)

    # ── Nodes ──────────────────────────────────────────────────────────────
    g.add_node("classify", classify)
    g.add_node("lookup_facts", lookup_facts)
    g.add_node("compute_metrics", compute_metrics)
    g.add_node("retrieve_narrative", retrieve_narrative)
    g.add_node("synthesize", synthesize)
    g.add_node("verify", verify)
    g.add_node("final_answer", final_answer)
    g.add_node("refuse", refuse)

    # ── Edges ──────────────────────────────────────────────────────────────
    g.add_edge(START, "classify")

    # After classify: unanswerable → refuse; otherwise → lookup_facts
    g.add_conditional_edges(
        "classify",
        route_after_classify,
        {"refuse": "refuse", "lookup_facts": "lookup_facts"},
    )

    # Numbers rail: always run lookup + compute, then add narrative for context
    g.add_edge("lookup_facts", "compute_metrics")
    g.add_edge("compute_metrics", "retrieve_narrative")
    g.add_edge("retrieve_narrative", "synthesize")

    # Verify loop: pass → final_answer; fail+retries → synthesize; fail+none → refuse
    g.add_edge("synthesize", "verify")
    g.add_conditional_edges(
        "verify",
        route_after_verify,
        {"final_answer": "final_answer", "synthesize": "synthesize", "refuse": "refuse"},
    )

    g.add_edge("final_answer", END)
    g.add_edge("refuse", END)

    return g


def get_compiled_graph():
    """Return the compiled LangGraph runnable. Call once and cache."""
    return build_graph().compile()
