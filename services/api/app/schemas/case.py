from datetime import datetime

from pydantic import BaseModel, Field


class CaseCreate(BaseModel):
    title: str
    primary_account_id: str | None = None
    severity: str = "medium"


class CaseUpdate(BaseModel):
    """Whitelist of mutable case fields; anything not declared here is ignored."""

    title: str | None = None
    status: str | None = Field(default=None, pattern="^(open|under_review|closed)$")
    severity: str | None = None
    assigned_to: str | None = None
    primary_account_id: str | None = None


class CaseResponse(BaseModel):
    id: str
    case_number: str
    status: str
    severity: str
    title: str
    risk_score: float
    created_at: datetime

    model_config = {"from_attributes": True}


class CaseDetailResponse(BaseModel):
    id: str
    case_number: str
    status: str
    severity: str
    title: str
    primary_account_id: str | None = None
    risk_score: float
    created_by: str | None = None
    assigned_to: str | None = None
    evidence: list[dict] = []
    notes: list[dict] = []
    linked_accounts: list[dict] = []
    alert_count: int = 0
    account_count: int = 0
    total_volume: float = 0.0
    created_at: datetime
    updated_at: datetime | None = None

    model_config = {"from_attributes": True}


class CaseNoteCreate(BaseModel):
    content: str


class CaseNoteResponse(BaseModel):
    id: str
    content: str
    created_at: datetime

    model_config = {"from_attributes": True}
