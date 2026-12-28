"""Read-only MCP tools; launch with python -m dispute_app.mcp_server (stdio)."""
import asyncio
import json
from sqlalchemy import select
from mcp.server.fastmcp import FastMCP
from dispute_app.config import get_settings
from dispute_app.db import make_session_factory
from dispute_app.models import Transaction
from dispute_app.retrieval import make_search
from dispute_app.schemas import TransactionOut


mcp = FastMCP("synthetic-dispute-evidence")


@mcp.tool()
async def get_transaction(transaction_id: str) -> str:
    """Retrieve a synthetic posted transaction by exact transaction ID; returns no full card number."""
    engine, sessions = make_session_factory(get_settings().database_url)
    try:
        async with sessions() as db:
            tx = await db.get(Transaction, transaction_id)
            return TransactionOut.model_validate(tx).model_dump_json() if tx else json.dumps({"error": "not_found"})
    finally:
        await engine.dispose()


@mcp.tool()
async def search_policy(query: str, reason: str) -> str:
    """Search approved synthetic policy excerpts for one dispute reason; returns source IDs."""
    if reason not in {"fraud", "duplicate", "service_not_received", "incorrect_amount"}:
        return json.dumps({"error": "invalid_reason"})
    hits = await make_search(get_settings()).search(query[:500], reason, 5)
    return json.dumps([h.model_dump() for h in hits])


if __name__ == "__main__":
    mcp.run(transport="stdio")
