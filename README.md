# Dispute Desk

A runnable **synthetic-data** credit card dispute investigation lab. FastAPI and async SQLAlchemy store transactions, cases, evidence, and reviewer actions. LangGraph collects evidence, retrieves policies, creates a proposal, then pauses at a durable checkpoint until a reviewer responds. A small operator page is served at `/`.

**No real banking data or payment actions.** The example transactions and policies are invented. Approving a proposal changes the demonstration case status; it does not issue a credit, contact a network, or determine legal liability.

## What runs locally

| Capability | Local mode | AWS mode, once configured |
| --- | --- | --- |
| Case storage | SQLite or PostgreSQL, async SQLAlchemy | PostgreSQL, async SQLAlchemy |
| Workflow checkpoints | SQLite or PostgreSQL | PostgreSQL |
| Policy retrieval | Reason filter + lexical ranking and second-stage overlap rerank | Titan Text Embeddings V2 + OpenSearch hybrid BM25/vector search + metadata filter and overlap rerank |
| Proposal | Deterministic, evidence-citing summary | Claude through Bedrock Converse with JSON Schema, read-only MCP evidence tools, retries and configured Guardrail |
| Review | LangGraph `interrupt` + `Command(resume=...)` | Same |
| Telemetry | Optional OTLP traces | OTLP traces to a collector; CloudWatch connection requires cluster configuration |

The local mode does **not** pretend to use Titan, Claude or OpenSearch. AWS mode has code paths and deployment examples, but requires your own resources, IAM permissions and validation.

## Start

Use Python 3.11+:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e '.[test]'
cp .env.example .env
uvicorn dispute_app.api:app --reload
```

Open `http://localhost:8000/`. The local demo API key is `change-this-local-key`, set in `.env`. Change it before sharing your machine. API docs are at `/docs`.

Alternatively, with Docker installed:

```bash
docker compose up --build
```

That starts PostgreSQL and the app at `http://localhost:8000/` using the local summarizer and local policy search. The DB is persisted in a named Docker volume.

## Walk through a dispute

The sample transactions `txn-demo-001` and `txn-demo-003` have the same account, merchant, amount and nearby posting times. Create a `duplicate` case against `txn-demo-001`, run the investigation, inspect the second transaction and `POL-DUP-01`, then approve or return the proposal. Other reasons propose requesting more evidence by default. You can add manual evidence before investigating or after a reviewer returns a case.

API example:

```bash
curl -s -X POST http://localhost:8000/cases \
  -H 'Content-Type: application/json' -H 'x-api-key: change-this-local-key' \
  -d '{"transaction_id":"txn-demo-001","reason":"duplicate","description":"The same bookstore charge appears twice on my statement."}'

curl -s -X POST http://localhost:8000/cases/CASE_ID/investigate \
  -H 'x-api-key: change-this-local-key'

curl -s -X POST http://localhost:8000/cases/CASE_ID/decision \
  -H 'Content-Type: application/json' -H 'x-api-key: change-this-local-key' \
  -d '{"approved":true,"reviewer":"Demo Reviewer","note":"Verified matching charges and policy."}'
```

Other routes: `GET /transactions`, `GET /cases`, `GET /cases/{id}`, `POST /cases/{id}/evidence`, `GET /policies/search?reason=duplicate&q=second%20charge`. An investigation moves `open → investigating → pending_review`; only the reviewer route can reach `resolved`. A returned case moves to `needs_more_evidence`, then can start a new attempt and checkpoint. Duplicate actions receive HTTP 409.

## Architecture

```mermaid
flowchart TD
  UI[Operator page] --> API[FastAPI]
  API --> DB[(Case database)]
  API --> G[LangGraph workflow]
  G --> R[Policy retrieval]
  G --> S[Proposal model]
  S --> M[MCP evidence tools]
  G --> C[(Checkpoint database)]
  G --> H[Human review]
  H --> API
```

The graph nodes `collect → retrieve → summarize → review` are side effect free. The reviewer node has one `interrupt` and no write before it, so a resumed node cannot duplicate an external action. The API writes evidence, status and audit events after graph progress. A compare-and-swap status update rejects duplicate requests. This is a training system: production needs worker queues, dead-letter/reconciliation jobs, stronger distributed locks, transactional outbox, migrations and durability tests.

### MCP and Bedrock

Run the read-only MCP server with `python -m dispute_app.mcp_server`. It exposes `get_transaction` and `search_policy` over stdio, and uses the same configured DB. In AWS mode Claude selects these tools through Bedrock Converse; the app calls them through an MCP client and restricts transaction ID and policy reason to the active case. A second Converse call uses JSON Schema output; Pydantic validates the proposal and rejects policy citations outside the retrieved excerpts. Transient model errors retry with a capped backoff. The configured Bedrock Guardrail applies to model requests; Titan embeddings cannot use it. These controls do not certify the system for sensitive customer data.

### AWS setup sketch

1. Provision RDS PostgreSQL, a compatible Amazon OpenSearch Service domain, a Claude Bedrock model, Titan Text Embeddings V2 access, and a Bedrock Guardrail with appropriate sensitive information policies. Give the workload's IAM role the minimum Bedrock and OpenSearch permissions.
2. Set `APP_MODE=aws`, `DATABASE_URL=postgresql+asyncpg://...`, `CHECKPOINT_URL=postgresql://...`, `BEDROCK_MODEL_ID`, `BEDROCK_GUARDRAIL_ID`, `BEDROCK_GUARDRAIL_VERSION`, `OPENSEARCH_HOST` (hostname, not URL), `AWS_REGION`, and a unique `API_KEY`. Use managed secrets, never commit credentials.
3. Run `python -m dispute_app.index_policies` with those environment variables to create the example index and the `dispute-hybrid` search pipeline. The example's policy excerpts are synthetic; replace them with approved, versioned policies and a real ingestion process for a real evaluation.
4. Create the namespace and workload IAM service account, provision the `dispute-api-config` Kubernetes Secret, replace `REPLACE_WITH_ECR_IMAGE` in `deploy/eks.yaml`, and apply it. Configure private networking, TLS, operator authentication and authorization, audit retention and migrations before external exposure. `GET /health` is a process probe, not a database health check.
5. Configure GitHub repository variables `AWS_ROLE_ARN`, `AWS_REGION`, `ECR_REPOSITORY`, `EKS_CLUSTER`, and trust the repository via AWS OIDC. `.github/workflows/ci-deploy.yml` runs tests, pushes to ECR and updates the existing EKS deployment on `main`. It does not provision AWS resources or create secrets.
6. Set `OTEL_EXPORTER_OTLP_ENDPOINT` to an OTLP/HTTP collector endpoint and configure that collector or the CloudWatch Observability EKS add-on to send telemetry to CloudWatch. Instrumented spans contain reason, attempt and review state, never customer statements or policy text. Without a collector, no CloudWatch telemetry is shipped.

## Evaluation and claims

```bash
pytest -q
python -m evals.retrieval_eval
pip install -e '.[eval]'
python evals/ragas_faithfulness.py path/to/labeled_cases.jsonl
```

The retrieval script measures Recall@5 for **four trivial, seeded synthetic queries**. This is a smoke check only. The RAGAS script requires an evaluator LLM and a JSONL dataset of `user_input`, `response` and `retrieved_contexts`; see your installed RAGAS version for evaluator configuration and costs. To claim **85% Recall@5**, build a held-out banking policy question set with human-labeled source IDs, run the production AWS retrieval path and report the numerator, denominator and uncertainty. To claim **25% less investigation time**, collect timed baseline and assisted cohorts on comparable cases with reviewers. Neither figure has been measured by this repository.

## Implementation limits

- The operator identity is a text field, the shared API key is demo authentication, and the browser page is intended for local access only. Do not put real payment or customer records into the service.
- A crash between writing a workflow checkpoint and updating the case database can require manual reconciliation. Failure states are explicit (`investigation_failed` or `decision_failed`); neither is automatically retried. A production system needs an idempotent recovery worker and an outbox.
- `create_all` bootstraps the sample schema, not migrations. The example EKS workload has one replica until distributed coordination and a reconciliation strategy are implemented.
- The lightweight reranker is term overlap; it is **not** a learned cross encoder. OpenSearch hybrid search is only exercised in AWS mode. Validate model and OpenSearch version compatibility in your own account.

Technical references: [LangGraph persistence](https://docs.langchain.com/oss/python/langgraph/persistence), [Bedrock structured outputs](https://docs.aws.amazon.com/bedrock/latest/userguide/structured-output.html), [Bedrock Guardrails](https://docs.aws.amazon.com/bedrock/latest/userguide/guardrails-how.html), [OpenSearch hybrid search](https://docs.opensearch.org/latest/search-plugins/hybrid-search/), [CloudWatch on EKS](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/CloudWatch-Application-Signals-Enable-EKS.html).
