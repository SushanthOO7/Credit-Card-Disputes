"""Operator API. Synthetic example; see README before any real banking use."""
from contextlib import asynccontextmanager
from datetime import timedelta
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from langgraph.types import Command
from opentelemetry import trace
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from dispute_app.config import ROOT, Settings, get_settings
from dispute_app.db import initialize, make_session_factory
from dispute_app.models import CaseEvent, DisputeCase, Evidence, Transaction
from dispute_app.retrieval import make_search
from dispute_app.schemas import CaseCreate, CaseOut, DecisionIn, EvidenceIn, EvidenceOut, PolicyHit, TransactionOut, WorkflowResult
from dispute_app.workflow import open_graph
from dispute_app.telemetry import configure_tracing


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings: Settings = app.state.settings
    settings.validate_runtime()
    configure_tracing()
    engine, sessions = make_session_factory(settings.database_url)
    app.state.sessions = sessions
    await initialize(engine, sessions)
    try:
        async with open_graph(settings) as graph:
            app.state.graph = graph
            yield
    finally:
        await engine.dispose()


app = FastAPI(title="Synthetic Dispute Operations", version="0.1.0", lifespan=lifespan)
app.state.settings = get_settings()
FastAPIInstrumentor.instrument_app(app)


async def db_session(request: Request):
    async with request.app.state.sessions() as db:
        yield db


def require_key(request: Request, x_api_key: str | None = Header(default=None)):
    import hmac
    key = request.app.state.settings.api_key
    if not x_api_key or not hmac.compare_digest(x_api_key, key):
        raise HTTPException(status_code=401, detail="Invalid API key")


def get_graph(request: Request):
    return request.app.state.graph


async def get_case(db: AsyncSession, case_id: str) -> DisputeCase:
    obj = await db.get(DisputeCase, case_id)
    if obj is None:
        raise HTTPException(404, "Case not found")
    return obj


def thread_id(case: DisputeCase) -> dict:
    return {"configurable": {"thread_id": f"{case.id}:{case.attempt}"}}


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(ROOT / "web" / "index.html")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/transactions", response_model=list[TransactionOut], dependencies=[Depends(require_key)])
async def transactions(db: AsyncSession = Depends(db_session)):
    return (await db.scalars(select(Transaction).order_by(Transaction.id))).all()


@app.get("/transactions/{transaction_id}", response_model=TransactionOut, dependencies=[Depends(require_key)])
async def transaction(transaction_id: str, db: AsyncSession = Depends(db_session)):
    obj = await db.get(Transaction, transaction_id)
    if not obj:
        raise HTTPException(404, "Transaction not found")
    return obj


@app.post("/cases", response_model=CaseOut, status_code=201, dependencies=[Depends(require_key)])
async def create_case(payload: CaseCreate, db: AsyncSession = Depends(db_session)):
    if not await db.get(Transaction, payload.transaction_id):
        raise HTTPException(404, "Transaction not found")
    case = DisputeCase(**payload.model_dump())
    db.add(case)
    await db.flush()
    db.add(CaseEvent(case_id=case.id, actor="operator", action="created", detail="Case opened"))
    await db.commit()
    db.expire(case)
    return await get_case(db, case.id)


@app.get("/cases", response_model=list[CaseOut], dependencies=[Depends(require_key)])
async def cases(db: AsyncSession = Depends(db_session)):
    return (await db.scalars(select(DisputeCase).order_by(DisputeCase.created_at.desc()))).all()


@app.get("/cases/{case_id}", response_model=CaseOut, dependencies=[Depends(require_key)])
async def case_detail(case_id: str, db: AsyncSession = Depends(db_session)):
    return await get_case(db, case_id)


@app.post("/cases/{case_id}/evidence", response_model=EvidenceOut, status_code=201, dependencies=[Depends(require_key)])
async def add_evidence(case_id: str, payload: EvidenceIn, db: AsyncSession = Depends(db_session)):
    case = await get_case(db, case_id)
    if case.status not in {"open", "needs_more_evidence"}:
        raise HTTPException(409, "Evidence can be added before an investigation attempt")
    if (await db.execute(select(Evidence.id).where(Evidence.case_id == case_id, Evidence.source_ref == payload.source_ref))).first():
        raise HTTPException(409, "Evidence source already exists")
    item = Evidence(case_id=case_id, **payload.model_dump())
    db.add(item)
    await db.flush()
    db.add(CaseEvent(case_id=case_id, actor="operator", action="evidence_added", detail=payload.source_ref))
    await db.commit()
    return item


@app.get("/policies/search", response_model=list[PolicyHit], dependencies=[Depends(require_key)])
async def policy_search(request: Request, reason: str, q: str = Query(min_length=2, max_length=500)):
    if reason not in {"fraud", "duplicate", "service_not_received", "incorrect_amount"}:
        raise HTTPException(422, "Unknown reason")
    return await make_search(request.app.state.settings).search(q, reason)


@app.post("/cases/{case_id}/investigate", response_model=WorkflowResult, dependencies=[Depends(require_key)])
async def investigate(case_id: str, db: AsyncSession = Depends(db_session), graph=Depends(get_graph)):
    case = await get_case(db, case_id)
    if case.status not in {"open", "needs_more_evidence"}:
        raise HTTPException(409, f"Cannot investigate a {case.status} case")
    # Compare-and-swap blocks duplicate requests; use a separate thread for each attempt.
    result = await db.execute(update(DisputeCase).where(DisputeCase.id == case_id, DisputeCase.status == case.status)
                              .values(status="investigating", attempt=DisputeCase.attempt + 1))
    if result.rowcount != 1:
        raise HTTPException(409, "Case changed concurrently")
    await db.commit()
    await db.refresh(case)
    tx = await db.get(Transaction, case.transaction_id)
    existing = (await db.scalars(select(Evidence).where(Evidence.case_id == case_id))).all()
    related = []
    if case.reason == "duplicate":
        related = (await db.scalars(select(Transaction).where(Transaction.id != tx.id,
                       Transaction.account_ref == tx.account_ref, Transaction.card_last4 == tx.card_last4,
                       Transaction.merchant == tx.merchant, Transaction.amount == tx.amount,
                       Transaction.posted_at.between(tx.posted_at - timedelta(minutes=5), tx.posted_at + timedelta(minutes=5)),
                       Transaction.status == "posted"))).all()
    try:
        with trace.get_tracer(__name__).start_as_current_span("dispute.investigate") as span:
            span.set_attribute("dispute.reason", case.reason)
            span.set_attribute("dispute.attempt", case.attempt)
            outcome = await graph.ainvoke({"case": {"reason": case.reason, "description": case.description},
                                       "transaction": TransactionOut.model_validate(tx).model_dump(mode="json"),
                                       "initial_evidence": [{"kind": e.kind, "source_ref": e.source_ref, "content": e.content} for e in existing],
                                       "related_transactions": [TransactionOut.model_validate(t).model_dump(mode="json") for t in related]}, thread_id(case))
        if not outcome.get("__interrupt__"):
            raise RuntimeError("Graph did not pause for review")
    except Exception:
        case.status = "investigation_failed"
        db.add(CaseEvent(case_id=case_id, actor="system", action="investigation_failed", detail="Review server logs; no decision was made"))
        await db.commit()
        raise HTTPException(503, "Investigation failed; no decision was made")
    case.summary = outcome["summary"]
    case.recommendation = outcome["recommendation"]
    case.status = "pending_review"
    known_sources = {item.source_ref for item in existing}
    for item in outcome["evidence"]:
        if item["source_ref"] not in known_sources:
            db.add(Evidence(case_id=case.id, **item))
            known_sources.add(item["source_ref"])
    db.add(CaseEvent(case_id=case.id, actor="agent", action="proposal_ready", detail="Awaiting human approval"))
    await db.commit()
    db.expire(case)
    return WorkflowResult(case=CaseOut.model_validate(await get_case(db, case_id)), waiting_for_reviewer=True)


@app.post("/cases/{case_id}/decision", response_model=CaseOut, dependencies=[Depends(require_key)])
async def decide(case_id: str, payload: DecisionIn, db: AsyncSession = Depends(db_session), graph=Depends(get_graph)):
    case = await get_case(db, case_id)
    if case.status != "pending_review":
        raise HTTPException(409, "Case is not waiting for review")
    snapshot = await graph.aget_state(thread_id(case))
    if "review" not in snapshot.next:
        raise HTTPException(409, "No paused review checkpoint for this case")
    result = await db.execute(update(DisputeCase).where(DisputeCase.id == case_id, DisputeCase.status == "pending_review")
                              .values(status="processing_decision"))
    if result.rowcount != 1:
        raise HTTPException(409, "Case changed concurrently")
    await db.commit()
    try:
        with trace.get_tracer(__name__).start_as_current_span("dispute.review") as span:
            span.set_attribute("dispute.approved", payload.approved)
            outcome = await graph.ainvoke(Command(resume=payload.model_dump()), thread_id(case))
        if outcome.get("__interrupt__"):
            raise RuntimeError("Graph did not complete")
    except Exception:
        case.status = "decision_failed"
        db.add(CaseEvent(case_id=case_id, actor="system", action="decision_failed", detail="Manual reconciliation required"))
        await db.commit()
        raise HTTPException(503, "Decision processing failed; manual reconciliation required")
    case.status = "resolved" if outcome["approved"] and outcome["recommendation"] == "review_for_credit" else "needs_more_evidence"
    case.reviewer = outcome["reviewer"]
    case.resolution_note = outcome["note"]
    db.add(CaseEvent(case_id=case_id, actor=payload.reviewer, action="approved" if payload.approved else "returned",
                     detail=payload.note))
    await db.commit()
    db.expire(case)
    return await get_case(db, case_id)
