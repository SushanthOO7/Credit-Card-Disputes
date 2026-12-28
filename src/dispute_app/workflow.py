"""Pure graph nodes; database side effects happen only after graph invocations complete."""
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TypedDict
from langgraph.graph import StateGraph, START, END
from langgraph.types import interrupt
from dispute_app.config import Settings
from dispute_app.llm import make_summarizer
from dispute_app.retrieval import make_search
from dispute_app.schemas import PolicyHit


class Investigation(TypedDict, total=False):
    case: dict
    transaction: dict
    evidence: list[dict]
    initial_evidence: list[dict]
    related_transactions: list[dict]
    policies: list[dict]
    summary: str
    recommendation: str
    policy_ids: list[str]
    approved: bool
    reviewer: str
    note: str


def build_graph(checkpointer, settings: Settings):
    search = make_search(settings)
    summarizer = make_summarizer(settings)

    async def collect(state: Investigation) -> dict:
        t = state["transaction"]
        evidence = state.get("initial_evidence", []) + [{"kind": "transaction", "source_ref": t["id"],
                     "content": f"Posted {t['amount']} {t['currency']} at {t['merchant']}; card ends {t['card_last4']}."}]
        evidence += [{"kind": "related_transaction", "source_ref": related["id"],
                      "content": f"Possible matching posted charge: {related['amount']} {related['currency']} at {related['merchant']}."}
                     for related in state.get("related_transactions", [])]
        return {"evidence": evidence}

    async def retrieve(state: Investigation) -> dict:
        case = state["case"]
        query = f"{case['reason']} {case['description']} {state['transaction']['merchant']}"
        hits = await search.search(query, case["reason"])
        return {"policies": [hit.model_dump() for hit in hits],
                "evidence": state["evidence"] + [
                    {"kind": "policy", "source_ref": hit.id, "content": hit.text} for hit in hits]}

    async def summarize(state: Investigation) -> dict:
        proposal = await summarizer.propose(state["case"], state["transaction"],
                                            [PolicyHit.model_validate(p) for p in state["policies"]], state["evidence"])
        return proposal.model_dump()

    def review(state: Investigation) -> dict:
        # No side effects before interrupt: LangGraph reruns this node on resume.
        decision = interrupt({"summary": state["summary"], "recommendation": state["recommendation"],
                              "policy_ids": state["policy_ids"]})
        return {"approved": bool(decision["approved"]), "reviewer": decision["reviewer"], "note": decision["note"]}

    graph = StateGraph(Investigation)
    graph.add_node("collect", collect)
    graph.add_node("retrieve", retrieve)
    graph.add_node("summarize", summarize)
    graph.add_node("review", review)
    graph.add_edge(START, "collect")
    graph.add_edge("collect", "retrieve")
    graph.add_edge("retrieve", "summarize")
    graph.add_edge("summarize", "review")
    graph.add_edge("review", END)
    return graph.compile(checkpointer=checkpointer)


@asynccontextmanager
async def open_graph(settings: Settings):
    if settings.checkpoint_url.startswith("postgresql://"):
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
        async with AsyncPostgresSaver.from_conn_string(settings.checkpoint_url) as saver:
            await saver.setup()
            yield build_graph(saver, settings)
    else:
        from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
        Path(settings.checkpoint_url).parent.mkdir(parents=True, exist_ok=True)
        async with AsyncSqliteSaver.from_conn_string(settings.checkpoint_url) as saver:
            yield build_graph(saver, settings)
