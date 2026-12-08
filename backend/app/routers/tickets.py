import json
import math
import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import func, select

from ..db import get_db
from ..models import Audit, CitizenUpdate, Complaint, ComplaintIntake, ResolutionFeedback, TicketAssignment, TicketEvent, TicketEvidence, TicketMessage, TicketNotice, TicketVideoEvidence, User
from ..privacy import redact_contact
from ..schemas import ContactAccessInput, FollowupInput
from ..security import get_session, throttle
from ..services.evidence import MEDIA_EXTENSIONS, MAX_EVIDENCE, MAX_IMAGE_SIZE, check_evidence_category, evidence_json, evidence_record, prepare_evidence, sanitize_image
from ..services.intake import contact_reviewers, masked_contact, open_intake
from ..services.notifications import queue_assignment_notices


router = APIRouter(prefix="/api/tickets")
EVIDENCE_MODELS = (TicketEvidence, TicketVideoEvidence)


class InformationRequest(FollowupInput):
    kind: Literal["reply", "information_requested"] = "reply"


class FeedbackInput(BaseModel):
    resolved: bool


def resolution_event(db, complaint_id):
    return db.scalar(select(TicketEvent.id).where(
        TicketEvent.complaint_id == complaint_id, TicketEvent.status == "Resolved",
    ).order_by(TicketEvent.id.desc()).limit(1))


class AssignmentInput(BaseModel):
    ward: str = Field(min_length=1, max_length=120)
    department: str = Field(min_length=1, max_length=120)
    officer_email: str = Field(min_length=3, max_length=254)
    response_due_at: AwareDatetime


def ticket_access(complaint_id, request, db, *, lock=False):
    user, _ = get_session(request, db)
    query = select(Complaint).where(Complaint.id == str(complaint_id))
    if user.role != "admin":
        query = query.where(Complaint.owner_id == user.id)
    item = db.scalar(query.with_for_update() if lock else query)
    if item is None:
        raise HTTPException(404, "Ticket not found")
    return item, user


def utc(value):
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


def estimate_resolution(db, item):
    if item.status == "Resolved":
        return None
    resolved = (
        select(TicketEvent.complaint_id, func.max(TicketEvent.created_at).label("at"))
        .where(TicketEvent.status == "Resolved")
        .group_by(TicketEvent.complaint_id).subquery()
    )
    recent = (
        select(Complaint.created_at, resolved.c.at)
        .join(resolved, resolved.c.complaint_id == Complaint.id)
        .where(Complaint.category == item.category, Complaint.status == "Resolved",
               resolved.c.at >= datetime.now(timezone.utc) - timedelta(days=365))
        .order_by(resolved.c.at.desc()).limit(200)
    )
    hours = sorted((utc(end) - utc(start)).total_seconds() / 3600
                   for start, end in db.execute(recent) if utc(end) > utc(start))
    if len(hours) < 20:
        return None
    lower, middle, upper = (hours[math.floor((len(hours) - 1) * p)] for p in (.2, .5, .8))
    return {
        "median_hours": max(1, round(middle)), "typical_min_hours": max(1, round(lower)),
        "typical_max_hours": max(1, round(upper)), "sample_size": len(hours),
        "estimated_at": utc(item.created_at) + timedelta(hours=middle),
    }


def message_json(message):
    return {"id": message.id, "role": message.author_role, "body": message.body,
            "created_at": utc(message.created_at)}


@router.get("/{complaint_id}")
def ticket(complaint_id: uuid.UUID, request: Request, db=Depends(get_db)):
    item, user = ticket_access(complaint_id, request, db)
    throttle(request, "ticket-read", 90, identity=str(user.id))
    messages = db.scalars(select(TicketMessage).where(TicketMessage.complaint_id == item.id)
                          .order_by(TicketMessage.id.desc()).limit(100)).all()
    events = db.scalars(select(TicketEvent).where(TicketEvent.complaint_id == item.id)
                        .order_by(TicketEvent.id.desc()).limit(100)).all()
    evidence = []
    for model in EVIDENCE_MODELS:
        fields = [model.id, model.size, model.created_at]
        if model is TicketVideoEvidence:
            fields.append(model.content_type)
        for entry in db.execute(select(*fields).where(model.complaint_id == item.id)):
            evidence.append({"id": entry.id, "size": entry.size, "created_at": utc(entry.created_at),
                             "content_type": getattr(entry, "content_type", "image/jpeg")})
    result = {
        "id": item.id, "title": item.title, "text": item.text, "area": item.area,
        "category": item.category, "priority": item.priority, "status": item.status,
        "created_at": utc(item.created_at), "estimate": estimate_resolution(db, item),
        "messages": [message_json(message) for message in reversed(messages)],
        "history": [{"id": event.id, "status": event.status, "created_at": utc(event.created_at)}
                    for event in reversed(events)],
        "evidence": sorted(evidence, key=lambda entry: entry["created_at"]),
    }
    assignment = db.get(TicketAssignment, item.id)
    if assignment:
        result["workflow"] = workflow_view(assignment, item, user, db)
    if not events or events[-1].created_at > item.created_at:
        result["history"].insert(0, {"id": 0, "status": "Submitted", "created_at": utc(item.created_at)})
    if item.status == "Resolved":
        event_id = resolution_event(db, item.id)
        feedback = db.get(ResolutionFeedback, event_id) if event_id is not None else None
        result["feedback"] = {"available": event_id is not None,
                              "resolved": feedback.resolved if feedback else None}
    if user.role == "admin":
        result.update({
            "intake": masked_contact(db.get(ComplaintIntake, item.id)),
            "can_reveal": user.email in contact_reviewers,
            "assessment": (item.analysis or {}).get("assessment"),
            "can_reply": item.owner_id is not None,
        })
    return result


def workflow_view(assignment, item, user, db):
    result = {
        "ward": assignment.ward, "department": assignment.department,
        "response_due_at": utc(assignment.response_due_at),
        "responded_at": assignment.responded_at, "escalated_at": assignment.escalated_at,
        "overdue": item.status != "Resolved" and assignment.responded_at is None
        and utc(assignment.response_due_at) <= datetime.now(timezone.utc),
        "resolution_note": assignment.resolution_note,
        "resolution_photo_id": assignment.resolution_photo_id,
    }
    if user.role == "admin":
        result["officer_email"] = db.get(User, assignment.officer_id).email
        result["notifications"] = [dict(row) for row in db.execute(
            select(TicketNotice.id, TicketNotice.kind, TicketNotice.channel, TicketNotice.state)
            .where(TicketNotice.complaint_id == item.id, TicketNotice.officer_id == assignment.officer_id,
                   TicketNotice.response_due_at == assignment.response_due_at)
            .order_by(TicketNotice.id.desc()).limit(4)
        ).mappings()]
    return result


def staff_workflow(complaint_id, request, db):
    item, user = ticket_access(complaint_id, request, db, lock=True)
    if user.role != "admin":
        raise HTTPException(403, "Review staff access required")
    throttle(request, "ticket-workflow", 30, identity=str(user.id))
    return item, user


def audit_workflow(db, item, user, event):
    db.add(Audit(actor_id=user.id, complaint_id=item.id, action=json.dumps({"event": event})))


@router.post("/{complaint_id}/assignment")
def assign_ticket(complaint_id: uuid.UUID, payload: AssignmentInput, request: Request, db=Depends(get_db)):
    item, user = staff_workflow(complaint_id, request, db)
    ward, department = payload.ward.strip(), payload.department.strip()
    officer = db.scalar(select(User).where(User.email == payload.officer_email.strip().lower(), User.role == "admin"))
    if not ward or not department or officer is None or payload.response_due_at <= datetime.now(timezone.utc):
        raise HTTPException(422, "Provide a ward, department, staff account and a future response deadline")
    if item.status == "Resolved":
        raise HTTPException(409, "Reopen this ticket before assigning it")
    assignment = db.get(TicketAssignment, item.id)
    if assignment and (assignment.ward, assignment.department, assignment.officer_id,
                       utc(assignment.response_due_at)) == (ward, department, officer.id, payload.response_due_at):
        return workflow_view(assignment, item, user, db)
    if assignment is None:
        assignment = TicketAssignment(complaint_id=item.id)
        db.add(assignment)
    assignment.responded_at = assignment.escalated_at = None
    assignment.ward, assignment.department, assignment.officer_id = ward, department, officer.id
    assignment.response_due_at = payload.response_due_at
    queue_assignment_notices(db, assignment)
    if item.owner_id is not None:
        db.add(CitizenUpdate(complaint_id=item.id, kind="assigned"))
    audit_workflow(db, item, user, "ticket_assigned")
    db.commit()
    return workflow_view(assignment, item, user, db)


@router.post("/{complaint_id}/response")
def respond_to_assignment(complaint_id: uuid.UUID, request: Request, db=Depends(get_db)):
    item, user = staff_workflow(complaint_id, request, db)
    assignment = db.get(TicketAssignment, item.id)
    if assignment is None or item.status == "Resolved" or assignment.officer_id != user.id:
        raise HTTPException(409, "An open assignment for this officer is required")
    if assignment.responded_at is None:
        assignment.responded_at = datetime.now(timezone.utc)
        audit_workflow(db, item, user, "officer_acknowledged")
        db.commit()
    return workflow_view(assignment, item, user, db)


@router.post("/{complaint_id}/escalation")
def escalate_ticket(complaint_id: uuid.UUID, request: Request, db=Depends(get_db)):
    item, user = staff_workflow(complaint_id, request, db)
    assignment = db.get(TicketAssignment, item.id)
    if assignment is None or not workflow_view(assignment, item, user, db)["overdue"]:
        raise HTTPException(409, "Only overdue unanswered assignments can be escalated")
    if assignment.escalated_at is None:
        assignment.escalated_at = datetime.now(timezone.utc)
        audit_workflow(db, item, user, "response_sla_escalated")
        db.commit()
    return workflow_view(assignment, item, user, db)


@router.post("/{complaint_id}/resolution")
def resolve_ticket(complaint_id: uuid.UUID, request: Request, note: str = Form(..., min_length=10, max_length=500),
                   photo: UploadFile = File(...), db=Depends(get_db)):
    item, user = staff_workflow(complaint_id, request, db)
    assignment = db.get(TicketAssignment, item.id)
    if assignment is None or item.status == "Resolved":
        raise HTTPException(409, "An open assignment is required")
    note = redact_contact(note.strip())
    if len(note) < 10:
        raise HTTPException(422, "Explain what was done to resolve the ticket")
    blob = sanitize_image(photo.file.read(MAX_IMAGE_SIZE + 1))
    evidence = TicketEvidence(id=str(uuid.uuid4()), complaint_id=item.id, image=blob, size=len(blob))
    db.add(evidence)
    db.flush()
    assignment.resolution_note = note
    assignment.resolution_photo_id = evidence.id
    assignment.responded_at = assignment.responded_at or datetime.now(timezone.utc)
    item.status = "Resolved"
    item.analysis = {**item.analysis, "requires_review": False, "review_note": note}
    db.add(TicketEvent(complaint_id=item.id, status=item.status))
    audit_workflow(db, item, user, "ticket_resolved_with_evidence")
    db.commit()
    return workflow_view(assignment, item, user, db)


@router.post("/{complaint_id}/reopen")
def reopen_ticket(complaint_id: uuid.UUID, payload: FollowupInput, request: Request, db=Depends(get_db)):
    item, user = ticket_access(complaint_id, request, db, lock=True)
    if user.role != "citizen" or item.owner_id != user.id:
        raise HTTPException(403, "Only the registered ticket owner can reopen it")
    throttle(request, "ticket-reopen", 10, identity=str(user.id))
    if item.status != "Resolved":
        raise HTTPException(409, "Only a resolved ticket can be reopened")
    item.status = "Under review"
    item.analysis = {**item.analysis, "requires_review": True}
    assignment = db.get(TicketAssignment, item.id)
    if assignment:
        assignment.response_due_at = datetime.now(timezone.utc) + timedelta(hours=48)
        assignment.responded_at = assignment.escalated_at = None
        assignment.resolution_note = assignment.resolution_photo_id = None
        queue_assignment_notices(db, assignment)
    db.add(TicketEvent(complaint_id=item.id, status=item.status))
    db.add(TicketMessage(complaint_id=item.id, author_id=user.id, author_role=user.role,
                         body=redact_contact(payload.body)))
    audit_workflow(db, item, user, "ticket_reopened")
    db.commit()
    return {"status": item.status}


@router.post("/{complaint_id}/feedback")
def record_feedback(complaint_id: uuid.UUID, payload: FeedbackInput, request: Request, db=Depends(get_db)):
    item, user = ticket_access(complaint_id, request, db, lock=True)
    if user.role != "citizen" or item.owner_id != user.id:
        raise HTTPException(403, "Only the registered ticket owner can give feedback")
    throttle(request, "ticket-feedback", 10, identity=str(user.id))
    event_id = resolution_event(db, item.id) if item.status == "Resolved" else None
    if event_id is None:
        raise HTTPException(409, "Feedback requires a recorded resolution")
    feedback = db.get(ResolutionFeedback, event_id)
    if feedback is None:
        feedback = ResolutionFeedback(event_id=event_id, resolved=payload.resolved)
        db.add(feedback)
    else:
        feedback.resolved = payload.resolved
    db.commit()
    return {"resolved": feedback.resolved}


@router.post("/{complaint_id}/messages", status_code=201)
def send_message(complaint_id: uuid.UUID, payload: InformationRequest, request: Request, db=Depends(get_db)):
    item, user = ticket_access(complaint_id, request, db)
    if item.owner_id is None:
        raise HTTPException(409, "This ticket was submitted without a citizen account")
    throttle(request, "ticket-message", 8, identity=str(user.id))
    message = TicketMessage(complaint_id=item.id, author_id=user.id, author_role=user.role,
                            body=redact_contact(payload.body))
    db.add(message)
    if payload.kind == "information_requested":
        if user.role != "admin" or item.status == "Resolved":
            raise HTTPException(403, "Only staff can request details on an open ticket")
        db.flush()
        db.add(CitizenUpdate(complaint_id=item.id, kind=payload.kind, message_id=message.id))
    if user.role == "admin":
        audit_workflow(db, item, user, "ticket_reply" if payload.kind == "reply" else payload.kind)
    db.commit()
    return message_json(message)


@router.post("/{complaint_id}/evidence", status_code=201)
def upload_evidence(complaint_id: uuid.UUID, request: Request, file: UploadFile = File(), db=Depends(get_db)):
    item, user = ticket_access(complaint_id, request, db, lock=True)
    if item.owner_id != user.id or user.role == "admin":
        raise HTTPException(403, "Only the ticket owner can submit evidence")
    throttle(request, "ticket-upload", 5, identity=str(user.id))
    count = sum(db.scalar(select(func.count()).select_from(model).where(model.complaint_id == item.id))
                for model in EVIDENCE_MODELS)
    if count >= MAX_EVIDENCE:
        raise HTTPException(409, "This ticket already has five evidence files")
    media = prepare_evidence(file)
    check_evidence_category(*media, item.category)
    proof = evidence_record(item.id, *media)
    db.add(proof)
    db.commit()
    return evidence_json(proof)


@router.get("/{complaint_id}/evidence/{evidence_id}")
def download_evidence(complaint_id: uuid.UUID, evidence_id: uuid.UUID, request: Request, db=Depends(get_db)):
    item, user = ticket_access(complaint_id, request, db)
    throttle(request, "ticket-download", 30, identity=str(user.id))
    proof = db.scalar(select(TicketEvidence).where(TicketEvidence.id == str(evidence_id),
                                                   TicketEvidence.complaint_id == item.id))
    if proof is None:
        proof = db.scalar(select(TicketVideoEvidence).where(TicketVideoEvidence.id == str(evidence_id),
                                                            TicketVideoEvidence.complaint_id == item.id))
        if proof is None:
            raise HTTPException(404, "Evidence not found")
    if user.role == "admin":
        db.add(Audit(actor_id=user.id, complaint_id=item.id, action='{"event":"evidence_download"}'))
        db.commit()
    content_type = getattr(proof, "content_type", "image/jpeg")
    content = proof.image if isinstance(proof, TicketEvidence) else proof.data
    return Response(content, media_type=content_type, headers={
        "Content-Disposition": f'attachment; filename="evidence-{proof.id}.{MEDIA_EXTENSIONS[content_type]}"',
    })


@router.post("/{complaint_id}/contact")
def reveal_contact(complaint_id: uuid.UUID, payload: ContactAccessInput, request: Request, db=Depends(get_db)):
    user, _ = get_session(request, db)
    if user.role != "admin" or (not payload.mobile_only and user.email not in contact_reviewers):
        raise HTTPException(403, "Contact review permission required")
    throttle(request, "contact-reveal", 10, identity=str(user.id))
    intake = db.get(ComplaintIntake, str(complaint_id))
    if intake is None:
        raise HTTPException(404, "No contact record for this ticket")
    value = open_intake(intake)
    action = json.dumps({"event": "contact_access", "reason": redact_contact(payload.reason),
                         "scope": "mobile" if payload.mobile_only else "intake"})
    db.add(Audit(actor_id=user.id, complaint_id=intake.complaint_id, action=action))
    db.commit()
    return {"mobile": value.get("mobile")} if payload.mobile_only else value
