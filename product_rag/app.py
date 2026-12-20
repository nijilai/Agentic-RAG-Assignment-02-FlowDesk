"""Local Streamlit interface for the existing FlowDesk graph."""

from time import perf_counter
from uuid import uuid4

import streamlit as st

import config
from guardrails import CITATION, mask_pii
from pipeline import build_graph, resume_review


st.set_page_config(page_title="FlowDesk | Product research", page_icon="🔎")
session = st.session_state
EXAMPLES = {
    "Growth pricing": "How much does the Growth plan cost per agent?",
    "AI performance": "Are we on track to hit our AI resolution rate target?",
    "Voice roadmap": "Can I promise a customer that voice will be live by January 2027?",
}


def select_example(question):
    session.question = question


def execute(review=None):
    """Stream safe summaries and keep the checkpointer local to this session."""
    started = perf_counter()
    if review is None:
        session.graph = build_graph()
        session.cfg = {"configurable": {"thread_id": str(uuid4())}}
        session.elapsed = 0.0
        session.trace = []
        session.prompt = None

    session.failed = False
    with st.status("Running workflow…", expanded=True) as progress:
        try:
            if review is None:
                initial = {"question": session.question.strip(), "attempts": 0,
                           "search_log": [], "candidates": [], "steps": []}
                updates = session.graph.stream(initial, session.cfg, stream_mode="updates")
            else:
                updates = resume_review(session.graph, session.cfg, review, stream=True)

            prompt = None
            for event in updates:
                for node, update in event.items():
                    if node == "__interrupt__":
                        prompt = update[0].value
                        continue
                    label = node.replace("_", " ").capitalize()
                    session.trace.append(label)
                    st.write("✓ " + label)
                    for search in update.get("search_log", []):
                        st.text(mask_pii(search)[0])
            session.prompt = prompt
        except Exception:
            # Never display raw provider errors, credentials or an incomplete draft.
            session.failed = True
            session.prompt = None
            progress.update(label="Workflow stopped", state="error")
    session.elapsed += perf_counter() - started
    st.rerun()


def review_panel(prompt):
    st.subheader("Review required")
    report = prompt["report"]
    intent = report.get("sensitive_intent", "none")
    if intent != "none":
        st.warning("Sensitive request · " + intent.replace("_", " "))
    if report.get("ungrounded_numbers"):
        st.warning("Numbers outside the evidence: " + ", ".join(report["ungrounded_numbers"]))
    if "error" in report:
        st.error(report["error"])
    if "error" in prompt:
        st.error(prompt["error"])
    st.caption("Reviewer draft · Not released")
    st.text(prompt["draft"])
    decision = st.radio("Decision", ["Approve", "Edit", "Reject"], horizontal=True,
                        index=None, key="decision_" + session.cfg["configurable"]["thread_id"])
    edited = st.text_area("Corrected answer", prompt["draft"]) if decision == "Edit" else ""
    note = st.text_input("Reviewer note")
    if st.button("Submit decision", type="primary", disabled=not decision):
        execute({"decision": decision.lower(), "edited": edited, "note": note})


def show_run():
    if session.failed:
        st.error("Run interrupted. Check the local index and model connection, then try again.")
        return
    snapshot = session.graph.get_state(session.cfg)
    state = snapshot.values
    st.divider()
    st.caption("QUESTION")
    st.text(mask_pii(state["question"])[0])
    score = state.get("guardrail_report", {}).get("grounding")
    metrics = st.columns(4)
    metrics[0].metric("Research rounds", state["attempts"])
    metrics[1].metric("Grounding", "—" if score is None else f"{score:.1%}")
    metrics[2].metric("Reranker", "On" if config.USE_RERANKER else "Off")
    metrics[3].metric("Run time", f"{session.elapsed:.1f} s")

    with st.container(border=True):
        if not state.get("input_allowed"):
            st.warning("Question blocked. Please ask a permitted FlowDesk product question.")
        elif session.prompt:
            review_panel(session.prompt)
        elif snapshot.next or state.get("needs_review") or not state.get("final_answer"):
            st.info("No answer has been released.")
        elif state.get("review", {}).get("decision") == "reject":
            st.warning(state["final_answer"])
        else:
            st.subheader("Final answer")
            answer = state["final_answer"]
            st.markdown(answer.replace("$", r"\$"))
            labels = set(CITATION.findall(answer))
            sources = dict.fromkeys(
                (c["source"], c["page"]) for c in state.get("context", [])
                if f"[{c['doc_type']} p.{c['page']}]" in labels
            )
            if sources:
                st.caption("CITED SOURCES")
                for filename, page in sources:
                    st.text(f"{filename}  ·  Page {page}")

    with st.expander("Workflow and searches", expanded=True):
        st.caption(" → ".join(session.trace))
        for search in state.get("search_log", []):
            st.text(mask_pii(search)[0])


st.caption("LUMIO LABS   /   PRODUCT RESEARCH")
st.title("FlowDesk Agentic RAG Assistant")
st.write("Ask about plans, releases, competitors or customer feedback.")
pending = session.get("prompt") is not None
for column, (label, example) in zip(st.columns(3), EXAMPLES.items()):
    column.button(label, on_click=select_example, args=(example,), disabled=pending,
                  width="stretch")
with st.form("ask"):
    st.text_input("Your question", key="question", disabled=pending,
                  placeholder="What would you like to know about FlowDesk?")
    if st.form_submit_button("Ask FlowDesk", type="primary", disabled=pending):
        if session.question.strip():
            execute()
        else:
            st.warning("Enter a question first.")
if "graph" in session:
    show_run()
