"""Policy retrieval. Local lexical demo; AWS mode uses Titan + OpenSearch hybrid search."""
import asyncio
import json
import re
from pathlib import Path

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter
from dispute_app.config import ROOT, Settings
from dispute_app.schemas import PolicyHit


def policy_documents() -> list[Document]:
    rows = json.loads((ROOT / "policies" / "demo_policies.json").read_text())
    source = [Document(page_content=r["text"], metadata={"id": r["id"], "title": r["title"], "reason": r["reason"]}) for r in rows]
    return RecursiveCharacterTextSplitter(chunk_size=700, chunk_overlap=80).split_documents(source)


def terms(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def rerank(hits: list[PolicyHit], query: str, limit: int = 5) -> list[PolicyHit]:
    q = terms(query)
    for hit in hits:
        # Transparent lightweight second-stage lexical reranker; never call this a cross encoder.
        hit.score = round(float(hit.score) + len(q & terms(hit.title)) * 2 + len(q & terms(hit.text)) * 0.25, 4)
    return sorted(hits, key=lambda h: h.score, reverse=True)[:limit]


class LocalPolicySearch:
    async def search(self, query: str, reason: str, limit: int = 5) -> list[PolicyHit]:
        q = terms(query)
        hits = [PolicyHit(id=d.metadata["id"], title=d.metadata["title"], text=d.page_content,
                          reason=reason, score=float(len(q & terms(d.page_content))))
                for d in policy_documents() if d.metadata["reason"] == reason]
        return rerank(hits, query, limit)


class AwsPolicySearch:
    def __init__(self, settings: Settings):
        self.settings = settings
        import boto3
        from opensearchpy import AWSV4SignerAuth, OpenSearch, RequestsHttpConnection
        session = boto3.Session(region_name=settings.aws_region)
        credentials = session.get_credentials()
        if credentials is None:
            raise ValueError("AWS credentials are required for OpenSearch")
        auth = AWSV4SignerAuth(credentials, settings.aws_region, "es")
        self.client = OpenSearch(hosts=[{"host": settings.opensearch_host.removeprefix("https://"), "port": 443}],
                                 http_auth=auth, use_ssl=True, verify_certs=True,
                                 connection_class=RequestsHttpConnection)
        self.bedrock = session.client("bedrock-runtime")

    def embed_sync(self, text: str) -> list[float]:
        response = self.bedrock.invoke_model(modelId="amazon.titan-embed-text-v2:0", contentType="application/json",
                                              accept="application/json", body=json.dumps({"inputText": text, "dimensions": 1024}))
        return json.loads(response["body"].read())["embedding"]

    async def search(self, query: str, reason: str, limit: int = 5) -> list[PolicyHit]:
        vector = await asyncio.to_thread(self.embed_sync, query)
        body = {"size": max(limit, 10), "_source": {"excludes": ["embedding"]},
                "query": {"hybrid": {"queries": [
                    {"bool": {"must": [{"multi_match": {"query": query, "fields": ["title^2", "text"]}}],
                              "filter": [{"term": {"reason": reason}}]}},
                    {"knn": {"embedding": {"vector": vector, "k": max(limit, 10),
                                            "filter": {"term": {"reason": reason}}}}}
                ]}}}
        response = await asyncio.to_thread(self.client.search, index=self.settings.opensearch_index,
                                           body=body, params={"search_pipeline": "dispute-hybrid"})
        hits = [PolicyHit(id=h["_source"]["policy_id"], title=h["_source"]["title"], text=h["_source"]["text"],
                          reason=h["_source"]["reason"], score=float(h["_score"])) for h in response["hits"]["hits"]]
        return rerank(hits, query, limit)


def make_search(settings: Settings):
    return AwsPolicySearch(settings) if settings.app_mode == "aws" else LocalPolicySearch()
