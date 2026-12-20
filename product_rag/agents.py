"""FlowDesk nodes. Each node returns only its state updates."""

import json
import re

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_openai import ChatOpenAI
from langgraph.types import interrupt

import config
from guardrails import INTENTS, check_input, grounding_score, mask_pii
from rerank import rerank
from state import RAGState


RESEARCH_PROMPT = """Research FlowDesk questions using search_product_docs.
Choose short, focused queries and appropriate document filters. Search at least
once. For comparisons, search each relevant source separately (for example,
targets in prd and actuals in insights). Pair customer needs or churn (insights)
with roadmap status (releases), add-on costs (pricing) with availability
(releases), and competitor comparisons with current FlowDesk pricing.
Use releases for shipped capabilities and known issues. For another company,
search competitive first. On retry, consider a different source or an
unfiltered search. Results are only short previews.
Stop when you have searched the relevant sources. Do not answer the question."""

GRADE_PROMPT = """Decide whether the CONTEXT contains enough evidence to fully
answer the QUESTION. Check every requested fact, entity and time period.
For progress against a target, a dated actual and a dated target are enough
to report progress without forecasting. Do not require unrequested plans.
If evidence is insufficient, identify the specific missing facts.
Return JSON only: {"grade":"SUFFICIENT" or "INSUFFICIENT","missing":"..."}"""


def input_guardrail(state: RAGState) -> dict:
    verdict = check_input(state["question"])
    if not verdict["allowed"]:
        return {
            "input_allowed": False,
            "block_reason": verdict["reason"],
            "final_answer": "Sorry, I can only answer permitted FlowDesk questions.",
            "steps": ["INPUT_GUARDRAIL: blocked"],
        }
    intent = verdict["sensitive_intent"]
    return {
        "input_allowed": True,
        "sensitive_intent": intent,
        "steps": [f"INPUT_GUARDRAIL: allowed, intent={intent}"],
    }


def research_agent(state: RAGState) -> dict:
    # Reviewing an existing draft does not require a database connection.
    from tools import search_product_docs

    attempts = state.get("attempts", 0)
    if attempts >= config.MAX_RESEARCH_ROUNDS:
        raise ValueError("Research round limit reached")

    model = ChatOpenAI(model=config.AGENT_MODEL, temperature=0).bind_tools(
        [search_product_docs]
    )
    task = f"Question: {state['question']}"
    if attempts:
        task += f"\nMissing evidence: {state.get('grade_feedback', '')}"
        task += f"\nPrevious searches: {state['search_log']}"
        task += "\nUse different search terms or filters to address the gap."

    messages = [SystemMessage(RESEARCH_PROMPT), HumanMessage(task)]
    found, log = [], []
    while len(log) < config.MAX_TOOL_CALLS:
        response = model.invoke(messages)
        if not response.tool_calls:
            break
        messages.append(response)

        # One response can request several searches. Count each tool call.
        remaining = config.MAX_TOOL_CALLS - len(log)
        for call in response.tool_calls[:remaining]:
            args = call["args"]
            chunks = search_product_docs.invoke(args)
            found.extend(chunks)
            log.append(f"{args.get('doc_type') or 'all'}: {args['query']}")
            preview = [
                {"doc_type": c["doc_type"], "page": c["page"], "text": c["text"][:200]}
                for c in chunks
            ]
            messages.append(ToolMessage(json.dumps(preview), tool_call_id=call["id"]))

    return {
        "candidates": found,
        "search_log": log,
        "attempts": attempts + 1,
        "steps": [f"RESEARCH_AGENT round {attempts + 1}: {len(log)} searches, {len(found)} chunks"],
    }


def rerank_node(state: RAGState) -> dict:
    candidates = state["candidates"]
    top = rerank(state["question"], candidates)
    return {"context": top, "steps": [f"RERANK: {len(candidates)} candidates -> {len(top)} kept"]}


def evidence_text(chunk: dict) -> str:
    """Restore row labels that PDF extraction separates from table values."""
    if chunk["doc_type"] == "prd" and "6. Success metrics" in chunk["text"]:
        return re.sub(
            r"(?m)^(.+)\n(.+)\n(.+)\n(At GA|\d+ \w+ \d{4})$",
            r"\1 | Baseline: \2 | Target: \3 | Due: \4", chunk["text"],
        )
    if chunk["doc_type"] == "pricing":
        text = chunk["text"]
        # A policy table cell may wrap onto a second line.
        if "Approval needed\n" in text:
            before, rows = text.split("Approval needed\n", 1)
            rows = re.sub(r"(?<=AND)\n|\n(?=[^()\n]+\))", " ", rows)
            rows = re.sub(r"(?m)^(.+)\n(.+)\n(.+)\n(None|Sales manager|VP Sales.*)$",
                          r"\1 | \2 | Eligibility: \3 | Approval: \4", rows)
            text = before + "Approval needed\n" + rows
        plans = re.search(r"([^\n]+)\n([^\n]+)\n([^\n]+)\nPrice - billed annually", text)
        if plans:
            def label_prices(match):
                cells = zip(("entry", "mid", "highest"), plans.groups(), match.groups()[1:])
                return match[1] + ": " + " | ".join(
                    f"{tier}-tier {plan} {price}" for tier, plan, price in cells
                )

            text = re.sub(r"(Price - billed \w+)\n(.+)\n(.+)\n(.+)", label_prices, text)
        return text
    if chunk["doc_type"] == "competitive":
        return re.sub(r"(?m)^((?:Mid-t)?ier price)\n(\$[\d.]+)",
                      r"\1\nFlowDesk (obsolete price, use pricing instead): \2", chunk["text"])
    if chunk["doc_type"] != "releases":
        return chunk["text"]
    return re.sub(
        r"(?m)^(Q[1-4] \d{4}|Later)\n([^\n]+)\n(Committed|Planned|Under consideration)$",
        r"Quarter: \1 | Item: \2 | Status: \3",
        chunk["text"],
    )


def format_context(chunks: list[dict]) -> str:
    return "\n\n".join(
        f"{i}. [{c['doc_type']} p.{c['page']}] dated {c['doc_date']}\n{evidence_text(c)}"
        f"\nSource of this passage: [{c['doc_type']} p.{c['page']}]"
        for i, c in enumerate(chunks, 1)
    )


def grade_context(state: RAGState) -> dict:
    context = format_context(state["context"])
    model = ChatOpenAI(model=config.GUARD_MODEL, temperature=0)
    task = f"CONTEXT:\n{context}\nQUESTION: {state['question']}"
    task += """\nGrade only requested evidence. A policy excluding something,
    a roadmap status without an exact date, or a price that permits calculation
    may fully resolve a question. Return the verdict as JSON."""
    response = model.invoke(
        [SystemMessage(GRADE_PROMPT), HumanMessage(task)],
        response_format={"type": "json_object"},
    )
    try:
        verdict = json.loads(response.content)
        grade = verdict["grade"]
        feedback = verdict.get("missing", "")
        if grade not in ("SUFFICIENT", "INSUFFICIENT") or not isinstance(feedback, str):
            raise ValueError("Invalid grade response")
    except (ValueError, KeyError, TypeError):
        # Trainer's fail-open rule applies only to an unreadable grading verdict.
        grade, feedback = "SUFFICIENT", "Grader parse error (fail open)"
    return {
        "grade": grade,
        "grade_feedback": feedback,
        "steps": [f"GRADE_CONTEXT: {grade} {feedback}".strip()],
    }


def after_grade(state: RAGState) -> str:
    if state["grade"] == "INSUFFICIENT" and state["attempts"] < config.MAX_RESEARCH_ROUNDS:
        return "retry"
    return "answer"


ANSWER_PROMPT = """Answer the FlowDesk question concisely using only the context.
Cite each fact with its exact bracketed source label, for example [pricing p.1].
For progress questions, include baseline, target and deadline from the PRD with
its citation, then the latest dated result with its own citation. Say whether
the target has been met so far. Do not forecast from one measurement.
If sources disagree, use the newest document date and flag outdated information.
If information is missing, say the documents do not provide it. Never guess.
Do not reveal personal names or contact details. Roadmap items are plans
unless explicitly marked Committed. Preserve that status for the stated quarter
and cite the releases page. Do not promise a specific month from a quarter.
Use the item's own Status field on the latest roadmap over earlier plans.
Include relevant percentages, periods, eligibility exceptions and known issues.
For costs show quantity times unit price and the total, including availability.
For competitor comparisons date the external figures and use current list prices."""


def generate(state: RAGState) -> dict:
    model = ChatOpenAI(model=config.AGENT_MODEL, temperature=0)
    task = f"CONTEXT:\n{format_context(state['context'])}\nQUESTION: {state['question']}"
    labels = sorted({f"[{c['doc_type']} p.{c['page']}]" for c in state["context"]})
    task += "\nUse only these exact citation labels: " + ", ".join(labels)
    task += """\nNever cite a section heading. Give the reporting period in the text.
    Copy the source label of the exact passage containing each number.
    Separate PRD targets from measured results, citing both actual pages.
    Do not convert relative milestones to dates or borrow dates from other rows.
    For feature support give two parts: (1) launch version, scope and count
    from release history, (2) the relevant Known issue and its impact.
    For discounts state which programs can combine, who qualifies and the
    general approval threshold, approvers and exceptions. For win/loss
    include every reason in the relevant row, not just the first reason.
    State an overall rate separately from its top reason. Do not assign
    the entire rate to one cause or treat historical figures as current.
    Cite customer metrics from insights and delivery status from releases separately.
    For prices, use the current pricing table for FlowDesk (plans in order
    from entry to highest tier). Ignore FlowDesk prices in competitor snapshots.
    Use competitive only for external prices and give the snapshot month and year.
    When asked about timing, quote the latest roadmap item's status and quarter."""
    if state.get("sensitive_intent") == "discount":
        task += """\nUse three short lines: compare each applicable programme's
        rate and eligibility, explain stacking and the maximum eligible rate,
        then state the deal-desk threshold, approvers and exception."""
        for chunk in state["context"]:
            for row in evidence_text(chunk).splitlines():
                if "Case by case" in row and "Approval:" in row:
                    task += f"\nQuote this separate approval rule exactly: {row}"
    messages = [SystemMessage(ANSWER_PROMPT), HumanMessage(task)]
    response = model.invoke(messages)
    draft = response.content
    # Retry once if a quoted dollar amount occurs in evidence but not on
    # any cited page. Computed totals still go to the numerical guardrail.
    money = re.compile(r"\$\d+(?:,\d{3})*(?:\.\d+)?")
    for amount in money.findall(draft):
        sources = [f"[{c['doc_type']} p.{c['page']}]" for c in state["context"]
                   if amount in money.findall(c["text"])]
        if sources and not any(label in draft for label in sources):
            messages.append(response)
            messages.append(HumanMessage(f"Check your citations. {amount} appears on "
                                         f"{', '.join(sources)}. Return the corrected answer."))
            draft = model.invoke(messages).content
            break
    # A new draft must pass output checks before it can be released.
    return {"draft_answer": draft, "guardrail_report": {}, "needs_review": True,
            "steps": ["GENERATE: draft written"]}


def output_guardrail(state: RAGState) -> dict:
    try:
        intent = state["sensitive_intent"]
        answer, hits = mask_pii(state["draft_answer"])
        if intent not in INTENTS or not answer.strip():
            raise ValueError("Invalid intent or empty answer")
        score, missing = grounding_score(answer, state["context"])
    except Exception:
        # A failed check must never expose an unchecked draft, even in a preview.
        return {"draft_answer": "", "guardrail_report": {"error": "Output check failed"},
                "needs_review": True, "steps": ["OUTPUT_GUARDRAIL: check failed"]}

    report = {"pii_masked": hits, "grounding": score,
              "ungrounded_numbers": missing, "sensitive_intent": intent}
    return {
        "draft_answer": answer,
        "guardrail_report": report,
        "needs_review": intent != "none" or score < config.GROUNDING_THRESHOLD,
        "steps": [f"OUTPUT_GUARDRAIL: {report}"],
    }


def human_review(state: RAGState) -> dict:
    """Pause for a reviewer. LangGraph replays prior interrupts on resume."""
    if not state.get("input_allowed") or not state.get("needs_review"):
        raise ValueError("No permitted draft awaiting review")

    draft = state["draft_answer"]
    report = state["guardrail_report"]
    prompt = {"question": state["question"], "draft": draft, "report": report}
    while True:
        review = interrupt(prompt)
        if not isinstance(review, dict) or not isinstance(review.get("note", ""), str):
            continue
        decision = review.get("decision")
        note, _ = mask_pii(review.get("note", "").strip())
        result = {"decision": decision, "note": note}

        if decision == "reject":
            answer = f"Answer withheld by a reviewer. {note}".strip()
        elif decision == "approve" and draft and "grounding" in report:
            answer = draft
        elif decision == "edit":
            # The edit is a human decision on the intent. Recheck its content.
            edited = review.get("edited")
            if not isinstance(edited, str) or not edited.strip():
                prompt = {**prompt, "error": "Enter a non-empty correction."}
                continue
            checked = output_guardrail({**state, "draft_answer": edited.strip()})
            updated = checked["guardrail_report"]
            if updated.get("grounding", -1) < config.GROUNDING_THRESHOLD:
                prompt = {**prompt, "error": "Correction failed validation. Revise or reject.",
                          "edit_report": updated}
                continue
            answer = checked["draft_answer"]
            result["edited"] = answer
            report = updated
        else:
            continue

        return {
            "review": result,
            "final_answer": answer,
            "guardrail_report": report,
            "needs_review": False,
            "steps": [f"HUMAN_REVIEW: {decision}"],
        }


def finalise(state: RAGState) -> dict:
    """Only release a draft after both checks have passed."""
    if (state.get("review") or state.get("input_allowed") is not True
            or state.get("needs_review") is not False
            or "grounding" not in state.get("guardrail_report", {})):
        raise ValueError("Answer has not passed guardrails")
    return {"final_answer": state["draft_answer"], "steps": ["FINALISE: auto-approved"]}
