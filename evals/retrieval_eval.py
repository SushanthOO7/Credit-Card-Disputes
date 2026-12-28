"""Small smoke check for source recall; not a representative banking benchmark."""
import asyncio
from dispute_app.retrieval import LocalPolicySearch

CASES = [
    ("duplicate bookstore charge same amount", "duplicate", "POL-DUP-01"),
    ("unauthorized card transaction", "fraud", "POL-FRAUD-01"),
    ("never received a purchased service", "service_not_received", "POL-SERVICE-01"),
    ("charged a different amount than receipt", "incorrect_amount", "POL-AMOUNT-01"),
]


async def main():
    search = LocalPolicySearch()
    found = 0
    for query, reason, expected in CASES:
        found += expected in {hit.id for hit in await search.search(query, reason, 5)}
    print(f"Synthetic policy Recall@5: {found}/{len(CASES)} = {found/len(CASES):.0%}")
    print("These four seeded examples cannot substantiate an 85% real-world recall claim.")


if __name__ == "__main__":
    asyncio.run(main())
