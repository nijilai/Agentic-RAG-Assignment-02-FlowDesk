"""FlowDesk workflow. Use a fresh thread ID for each question."""

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from agents import (
    after_grade, finalise, generate, grade_context, human_review,
    input_guardrail, output_guardrail, rerank_node, research_agent,
)
from state import RAGState


def after_input(state: RAGState) -> str:
    return "allowed" if state["input_allowed"] else "blocked"


def after_output(state: RAGState) -> str:
    return "human_review" if state["needs_review"] else "finalise"


def build_graph():
    graph = StateGraph(RAGState)
    graph.add_node("input_guardrail", input_guardrail)
    graph.add_node("research_agent", research_agent)
    graph.add_node("rerank", rerank_node)
    graph.add_node("grade_context", grade_context)
    graph.add_node("generate", generate)
    graph.add_node("output_guardrail", output_guardrail)
    graph.add_node("human_review", human_review)
    graph.add_node("finalise", finalise)
    graph.add_edge(START, "input_guardrail")
    graph.add_conditional_edges("input_guardrail", after_input,
                                {"allowed": "research_agent", "blocked": END})
    graph.add_edge("research_agent", "rerank")
    graph.add_edge("rerank", "grade_context")
    graph.add_conditional_edges("grade_context", after_grade,
                                {"retry": "research_agent", "answer": "generate"})
    graph.add_edge("generate", "output_guardrail")
    graph.add_conditional_edges("output_guardrail", after_output, ["human_review", "finalise"])
    graph.add_edge("human_review", END)
    graph.add_edge("finalise", END)
    return graph.compile(checkpointer=MemorySaver())


def resume_review(graph, cfg: dict, review: dict, *, stream=False):
    """Resume only the pending review on this thread."""
    if graph.get_state(cfg).next != ("human_review",):
        raise ValueError("No pending review on this thread")
    command = Command(resume=review)
    if stream:
        return graph.stream(command, cfg, stream_mode="updates")
    return graph.invoke(command, cfg)
