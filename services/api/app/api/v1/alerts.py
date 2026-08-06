import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.dependencies import get_db
from app.core.security import get_current_user
from app.models.detection_event import DetectionEvent
from app.models.investigation import CaseEvidence, InvestigationCase
from app.schemas.alert import AlertListResponse, AlertResponse

router = APIRouter(prefix="/alerts", tags=["alerts"])


def _reason_codes(reason_codes_json) -> list[str]:
    """Detection events store reason codes as {"reasons": [{"code": ...}, ...]}.
    The alert API exposes them as a flat list of code strings for display."""
    if not reason_codes_json:
        return []
    reasons = reason_codes_json.get("reasons", []) if isinstance(reason_codes_json, dict) else reason_codes_json
    codes = []
    for r in reasons:
        if isinstance(r, dict):
            codes.append(r.get("code") or r.get("description") or "")
        else:
            codes.append(str(r))
    return [c for c in codes if c]


@router.get("", response_model=AlertListResponse)
def list_alerts(
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    severity: str | None = Query(None, description="Filter by severity (critical/high/medium/low)"),
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(DetectionEvent)
    if severity:
        query = query.filter(DetectionEvent.severity.ilike(severity))
    total = query.count()
    alerts = (
        query.order_by(DetectionEvent.created_at.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )
    return AlertListResponse(
        items=[
            AlertResponse(
                id=str(a.id),
                event_type=a.event_type,
                severity=a.severity,
                entity_type=a.entity_type,
                entity_id=a.entity_id,
                risk_score=a.risk_score,
                reason_codes=_reason_codes(a.reason_codes_json),
                evidence=a.evidence_json or {},
                created_at=a.created_at,
            )
            for a in alerts
        ],
        total=total,
        skip=skip,
        limit=limit,
    )


@router.get("/{alert_id}", response_model=AlertResponse)
def get_alert(
    alert_id: str,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    alert = db.query(DetectionEvent).filter(DetectionEvent.id == alert_id).first()
    if not alert:
        raise HTTPException(status_code=404, detail="Alert not found")
    return AlertResponse(
        id=str(alert.id),
        event_type=alert.event_type,
        severity=alert.severity,
        entity_type=alert.entity_type,
        entity_id=alert.entity_id,
        risk_score=alert.risk_score,
        reason_codes=_reason_codes(alert.reason_codes_json),
        evidence=alert.evidence_json or {},
        created_at=alert.created_at,
    )


@router.post("/{alert_id}/create-case")
def create_case_from_alert(
    alert_id: str,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    alert = db.query(DetectionEvent).filter(DetectionEvent.id == alert_id).first()
    if not alert:
        raise HTTPException(status_code=404, detail="Alert not found")

    # Check if a case already exists for this alert
    existing_evidence = db.query(CaseEvidence).filter(
        CaseEvidence.event_id == alert_id,
        CaseEvidence.evidence_type == "alert"
    ).first()
    
    if existing_evidence:
        case = db.query(InvestigationCase).filter(InvestigationCase.id == existing_evidence.case_id).first()
        if case:
            return {
                "message": "Case already exists for this alert",
                "case_id": str(case.id),
                "case_number": case.case_number,
            }

    case = InvestigationCase(
        title=f"Case from alert: {alert.event_type}",
        severity=alert.severity,
        created_by=current_user.get("sub", ""),
        status="open",
        risk_score=alert.risk_score,
        case_number=f"TG-{uuid.uuid4().hex[:8].upper()}",
        primary_account_id=alert.entity_id if alert.entity_type == "account" else None,
    )
    db.add(case)
    # Flush now so the DB assigns case.id; the evidence row below needs the
    # persisted case id as its FK, and it is not available until the insert.
    db.flush()
    evidence = CaseEvidence(
        case_id=case.id,
        event_id=alert.id,
        evidence_type="alert",
        description=f"Created from alert {alert.event_type} on {alert.entity_type}:{alert.entity_id}",
    )
    db.add(evidence)

    try:
        # Single commit: case + evidence persist atomically so a failure on
        # one does not leave the other in a half-persisted state.
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Failed to create case from alert")
    db.refresh(case)

    return {
        "message": "Case created from alert",
        "case_id": str(case.id),
        "case_number": case.case_number,
    }
