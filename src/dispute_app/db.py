from pathlib import Path
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from dispute_app.models import Base, Transaction


SAMPLE_TRANSACTIONS = [
    dict(id="txn-demo-001", account_ref="ACCT-DEMO-101", card_last4="4242", merchant="Orion Books", amount=89.50, currency="USD", posted_at="2026-11-15T10:30:00+00:00", status="posted"),
    dict(id="txn-demo-002", account_ref="ACCT-DEMO-202", card_last4="1234", merchant="Northline Transit", amount=28.00, currency="USD", posted_at="2026-11-17T09:20:00+00:00", status="posted"),
    dict(id="txn-demo-003", account_ref="ACCT-DEMO-101", card_last4="4242", merchant="Orion Books", amount=89.50, currency="USD", posted_at="2026-11-15T10:31:00+00:00", status="posted"),
]


def make_session_factory(url: str):
    if url.startswith("sqlite") and "/./" in url:
        Path(url.split("/./", 1)[1]).parent.mkdir(parents=True, exist_ok=True)
    engine = create_async_engine(url, pool_pre_ping=True)
    return engine, async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def initialize(engine, session_factory):
    # Demo bootstrap; use migrations before managing real data.
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with session_factory() as db:
        if not (await db.execute(select(Transaction.id).limit(1))).first():
            from datetime import datetime
            for row in SAMPLE_TRANSACTIONS:
                db.add(Transaction(**{**row, "posted_at": datetime.fromisoformat(row["posted_at"])}))
            await db.commit()
