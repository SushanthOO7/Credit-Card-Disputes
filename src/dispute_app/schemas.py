from datetime import datetime
from decimal import Decimal
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator


class TransactionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    account_ref: str
    card_last4: str
    merchant: str
    amount: Decimal
    currency: str
    posted_at: datetime
    status: str


class CaseCreate(BaseModel):
    transaction_id: str
    reason: Literal["fraud", "duplicate", "service_not_received", "incorrect_amount"]
    description: str = Field(min_length=10, max_length=2000)


class EvidenceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    kind: str
    source_ref: str
    content: str


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    action: str
    actor: str
    detail: str
    created_at: datetime


class CaseOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    transaction_id: str
    reason: str
    description: str
    status: str
    attempt: int
    summary: str | None
    recommendation: str | None
    reviewer: str | None
    resolution_note: str | None
    evidence: list[EvidenceOut]
    events: list[EventOut]


class DecisionIn(BaseModel):
    approved: bool
    reviewer: str = Field(min_length=2, max_length=80)
    note: str = Field(min_length=5, max_length=1000)


class EvidenceIn(BaseModel):
    kind: Literal["receipt", "merchant_response", "cardholder_statement", "delivery_record"]
    source_ref: str = Field(min_length=3, max_length=150)
    content: str = Field(min_length=10, max_length=2000)

    @field_validator("source_ref")
    @classmethod
    def reject_reserved_sources(cls, value: str) -> str:
        if value.upper().startswith("POL-") or value.lower().startswith("txn-"):
            raise ValueError("Policy and transaction source references are reserved")
        return value


class PolicyHit(BaseModel):
    id: str
    title: str
    text: str
    reason: str
    score: float


class Proposal(BaseModel):
    summary: str = Field(min_length=15, max_length=4000)
    recommendation: Literal["review_for_credit", "request_more_evidence"]
    policy_ids: list[str]


class WorkflowResult(BaseModel):
    case: CaseOut
    waiting_for_reviewer: bool
