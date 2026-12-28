"""Meaningful lifecycle checks with a real SQLite checkpoint and HTTP requests."""
import pytest
from httpx import ASGITransport, AsyncClient
from dispute_app.api import app
from dispute_app.config import Settings


@pytest.fixture
async def client(tmp_path):
    old = app.state.settings
    app.state.settings = Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/cases.db",
                                  checkpoint_url=str(tmp_path / "checkpoint.db"), api_key="test-key")
    try:
        async with app.router.lifespan_context(app):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
                yield http
    finally:
        app.state.settings = old


def auth():
    return {"x-api-key": "test-key"}


@pytest.mark.asyncio
async def test_duplicate_requires_human_and_persists_sources(client):
    assert (await client.get("/cases")).status_code == 401
    result = await client.post("/cases", headers=auth(), json={
        "transaction_id": "txn-demo-001", "reason": "duplicate",
        "description": "I see the same bookstore charge posted twice."})
    assert result.status_code == 201, result.text
    case_id = result.json()["id"]
    assert result.json()["status"] == "open"
    investigation = await client.post(f"/cases/{case_id}/investigate", headers=auth())
    assert investigation.status_code == 200, investigation.text
    record = investigation.json()["case"]
    assert investigation.json()["waiting_for_reviewer"] is True
    assert record["status"] == "pending_review"
    assert record["recommendation"] == "review_for_credit"
    assert {e["source_ref"] for e in record["evidence"]} >= {"txn-demo-001", "txn-demo-003", "POL-DUP-01"}
    assert (await client.post(f"/cases/{case_id}/investigate", headers=auth())).status_code == 409
    decision = await client.post(f"/cases/{case_id}/decision", headers=auth(), json={
        "approved": True, "reviewer": "Reviewer Demo", "note": "Verified duplicate evidence and policy."})
    assert decision.status_code == 200, decision.text
    assert decision.json()["status"] == "resolved"
    assert decision.json()["reviewer"] == "Reviewer Demo"
    assert (await client.post(f"/cases/{case_id}/decision", headers=auth(), json={
        "approved": True, "reviewer": "Reviewer Demo", "note": "Repeated decision"})).status_code == 409


@pytest.mark.asyncio
async def test_return_and_reinvestigate_with_manual_evidence(client):
    result = await client.post("/cases", headers=auth(), json={
        "transaction_id": "txn-demo-002", "reason": "service_not_received",
        "description": "I did not receive the booked service."})
    case_id = result.json()["id"]
    evidence = await client.post(f"/cases/{case_id}/evidence", headers=auth(), json={
        "kind": "merchant_response", "source_ref": "demo-email-001", "content": "Merchant has not provided fulfillment records."})
    assert evidence.status_code == 201, evidence.text
    assert (await client.post(f"/cases/{case_id}/evidence", headers=auth(), json={
        "kind": "merchant_response", "source_ref": "demo-email-001", "content": "Duplicate source reference."})).status_code == 409
    first = await client.post(f"/cases/{case_id}/investigate", headers=auth())
    assert first.status_code == 200, first.text
    assert first.json()["case"]["recommendation"] == "request_more_evidence"
    returned = await client.post(f"/cases/{case_id}/decision", headers=auth(), json={
        "approved": False, "reviewer": "Reviewer Demo", "note": "Please collect delivery proof."})
    assert returned.json()["status"] == "needs_more_evidence"
    second = await client.post(f"/cases/{case_id}/investigate", headers=auth())
    assert second.status_code == 200, second.text
    assert second.json()["case"]["attempt"] == 2
    assert len([e for e in second.json()["case"]["evidence"] if e["source_ref"] == "demo-email-001"]) == 1
    approved_request = await client.post(f"/cases/{case_id}/decision", headers=auth(), json={
        "approved": True, "reviewer": "Reviewer Demo", "note": "Approve requesting more evidence."})
    assert approved_request.json()["status"] == "needs_more_evidence"
    assert (await client.get("/policies/search?reason=fraud&q=duplicate", headers=auth())).json()[0]["id"] == "POL-FRAUD-01"
