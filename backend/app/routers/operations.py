import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select, union_all

from ..db import get_db
from ..models import Audit, Complaint, TicketAssignment, TicketMessage
from ..privacy import redact_contact
from ..security import get_session, throttle
from .tickets import utc

router = APIRouter(prefix="/api")


def staff(request, db):
    user, _ = get_session(request, db)
    if user.role != "admin":
        raise HTTPException(403, "Administrator access required")
    return user


@router.get("/public/wards")
def public_wards(request: Request, db=Depends(get_db)):
    throttle(request, "public-wards", 30)
    return ward_report(db, public=True)


@router.get("/admin/wards")
def admin_wards(request: Request, db=Depends(get_db)):
    user = staff(request, db)
    throttle(request, "admin-wards", 60, identity=str(user.id))
    return ward_report(db, public=False)


def ward_report(db, *, public):
    now = datetime.now(timezone.utc)
    since = now - timedelta(days=90)
    responses = union_all(
        select(TicketMessage.complaint_id, TicketMessage.created_at).where(
            TicketMessage.author_role == "admin", TicketMessage.created_at >= since),
        select(Audit.complaint_id, Audit.created_at).where(
            Audit.created_at >= since, Audit.action.in_((
                '{"event": "officer_acknowledged"}', '{"event": "ticket_resolved_with_evidence"}',
            ))),
    ).subquery()
    earliest = select(responses.c.complaint_id, func.min(responses.c.created_at).label("at")).group_by(
        responses.c.complaint_id).subquery()
    query = (
        select(TicketAssignment.ward, Complaint.status, Complaint.created_at,
               TicketAssignment.response_due_at, TicketAssignment.responded_at, earliest.c.at)
        .join(Complaint, Complaint.id == TicketAssignment.complaint_id)
        .outerjoin(earliest, earliest.c.complaint_id == Complaint.id)
        .where(Complaint.created_at >= since)
    )
    wards = {}
    for ward, status, created, deadline, response, first in db.execute(query):
        name = redact_contact(" ".join(ward.split())) or "Unspecified"
        bucket = wards.setdefault(name.casefold(), {
            "ward": name, "submitted": 0, "resolved": 0, "overdue": 0, "times": [],
        })
        bucket["submitted"] += 1
        bucket["resolved"] += int(status == "Resolved")
        bucket["overdue"] += int(status != "Resolved" and response is None and utc(deadline) <= now)
        candidates = [utc(value) for value in (first, response) if value and utc(value) >= utc(created)]
        if candidates:
            bucket["times"].append((min(candidates) - utc(created)).total_seconds() / 3600)
    result = []
    for row in sorted(wards.values(), key=lambda row: (-row["overdue"], row["ward"].casefold())):
        times = row.pop("times")
        if public and row["submitted"] < 5:
            continue
        row["first_response_hours"] = round(median(times), 1) if len(times) >= (5 if public else 1) else None
        result.append(row)
    return {"days": 90, "wards": result}


class PilotDecision(BaseModel):
    case_id: str = Field(min_length=1, max_length=100)
    category: Literal["Electricity", "Food", "Gas", "Health", "Road", "Safety", "Waste", "Water", "Other"]
    priority: Literal["Low", "Medium", "High", "Critical"]


def pilot_context(request, db):
    user = staff(request, db)
    throttle(request, "review-pilot", 30, identity=str(user.id))
    root = os.getenv("CIVICAI_PILOT_DIR", "").strip()
    if not root:
        raise HTTPException(404, "Review pilot is not configured")
    a = os.getenv("CIVICAI_PILOT_REVIEWER_A", "").strip().lower()
    b = os.getenv("CIVICAI_PILOT_REVIEWER_B", "").strip().lower()
    if not a or not b or a == b:
        raise HTTPException(503, "Configure two distinct pilot reviewers")
    from ...ml_training.scripts.urgency_pilot import Study

    try:
        study = Study(Path(root))
    except (OSError, ValueError):
        raise HTTPException(503, "Review pilot packet unavailable")
    return study, {a: "A", b: "B"}.get(user.email.lower()), Path(root)


@router.get("/admin/pilot")
def pilot_progress(request: Request, db=Depends(get_db)):
    study, reviewer, root = pilot_context(request, db)
    if reviewer:
        return {"reviewer": reviewer, "completed": study.progress(reviewer), "total": len(study.cases)}
    counts = {key: study.progress(key) for key in ("A", "B")}
    result = None
    if all(count == len(study.cases) for count in counts.values()):
        try:
            result = study.score(root / "references.csv")
        except (OSError, KeyError, ValueError):
            pass
    return {"completed": counts, "total": len(study.cases), "results": result}


@router.post("/admin/pilot/start")
def start_pilot(request: Request, db=Depends(get_db)):
    study, reviewer, _ = pilot_context(request, db)
    if reviewer is None:
        raise HTTPException(403, "An assigned pilot reviewer is required")
    case, count = study.open_case(reviewer)
    if case is None:
        return {"case": None, "completed": count}
    data = {key: case[key] for key in ("id", "text", "language")}
    if case["arms"][reviewer] == "assisted":
        data["suggestion"] = {key: case["suggestion"][key] for key in ("category", "priority")}
    return {"case": data, "completed": count}


@router.post("/admin/pilot/decision")
def save_pilot(payload: PilotDecision, request: Request, db=Depends(get_db)):
    study, reviewer, _ = pilot_context(request, db)
    if reviewer is None:
        raise HTTPException(403, "An assigned pilot reviewer is required")
    if not study.submit(reviewer, payload.case_id, payload.category, payload.priority):
        raise HTTPException(409, "Start the next case before submitting")
    return {"completed": study.progress(reviewer)}
