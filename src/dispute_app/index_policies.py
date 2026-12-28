"""Provision the example OpenSearch index and hybrid search pipeline; requires AWS credentials."""
import asyncio
from dispute_app.config import get_settings
from dispute_app.retrieval import AwsPolicySearch, policy_documents


async def main():
    settings = get_settings()
    settings.validate_runtime()
    if settings.app_mode != "aws":
        raise RuntimeError("Set APP_MODE=aws to provision an OpenSearch index")
    search = AwsPolicySearch(settings)
    client = search.client
    if not client.indices.exists(index=settings.opensearch_index):
        client.indices.create(index=settings.opensearch_index, body={
            "settings": {"index": {"knn": True}},
            "mappings": {"properties": {"policy_id": {"type": "keyword"}, "reason": {"type": "keyword"},
                                        "title": {"type": "text"}, "text": {"type": "text"},
                                        "embedding": {"type": "knn_vector", "dimension": 1024,
                                                      "method": {"name": "hnsw", "engine": "faiss", "space_type": "cosinesimil"}}}}})
    client.transport.perform_request("PUT", "/_search/pipeline/dispute-hybrid", body={
        "description": "Normalize BM25 and vector scores", "phase_results_processors": [{
            "normalization-processor": {"normalization": {"technique": "min_max"},
                                    "combination": {"technique": "arithmetic_mean", "parameters": {"weights": [0.5, 0.5]}}}}]})
    for doc in policy_documents():
        vector = await asyncio.to_thread(search.embed_sync, doc.page_content)
        client.index(index=settings.opensearch_index, id=doc.metadata["id"], body={
            "policy_id": doc.metadata["id"], "title": doc.metadata["title"],
            "reason": doc.metadata["reason"], "text": doc.page_content, "embedding": vector})
    client.indices.refresh(index=settings.opensearch_index)
    print(f"Indexed {len(policy_documents())} synthetic policy chunks")


if __name__ == "__main__":
    asyncio.run(main())
