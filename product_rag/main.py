"""Ask one FlowDesk question and review sensitive drafts in the terminal."""

import argparse
from time import perf_counter
from uuid import uuid4

from guardrails import mask_pii
from pipeline import build_graph, resume_review


def ask_reviewer(prompt: dict) -> dict:
    print("\nREVIEW REQUIRED", prompt["report"])
    print("Draft:", prompt["draft"])
    if "error" in prompt:
        print(prompt["error"], prompt.get("edit_report", ""))
    options = {"a": "approve", "e": "edit", "r": "reject"}
    while True:
        choice = input("[a]pprove / [e]dit / [r]eject? ").strip().lower()
        decision = options.get(choice, choice)
        if decision in options.values():
            break
    review = {"decision": decision, "note": input("Reviewer note: ")}
    if decision == "edit":
        review["edited"] = input("Corrected answer: ")
    return review


def run_question(graph, question: str) -> dict:
    started = perf_counter()
    cfg = {"configurable": {"thread_id": str(uuid4())}}
    initial = {"question": question, "attempts": 0, "candidates": [],
               "search_log": [], "steps": []}
    updates = graph.stream(initial, cfg, stream_mode="updates")
    while True:
        prompt = None
        for event in updates:
            for node, update in event.items():
                if node == "__interrupt__":
                    prompt = update[0].value
                    continue
                # Stream summaries only. Raw evidence can contain personal data.
                for line in update.get("steps", []) + update.get("search_log", []):
                    print(mask_pii(line)[0], flush=True)
        if prompt is None:
            break
        review = ask_reviewer(prompt)
        updates = resume_review(graph, cfg, review, stream=True)

    snapshot = graph.get_state(cfg)
    if snapshot.next or not snapshot.values.get("final_answer"):
        raise RuntimeError("No completed answer available")
    final = snapshot.values
    print("\nANSWER:", final["final_answer"])
    print(f"Rounds: {final['attempts']} | Elapsed: {perf_counter() - started:.2f}s")
    return final


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question")
    args = parser.parse_args()
    run_question(build_graph(), args.question)
