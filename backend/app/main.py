import asyncio
import csv
import hashlib
import io
import json
import re
import secrets
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from argon2.exceptions import VerificationError
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from pydantic import ValidationError
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select, delete, func, or_, literal, union_all, text
from sqlalchemy.exc import OperationalError
from starlette.middleware.trustedhost import TrustedHostMiddleware
from .config import ALLOWED_HOSTS, CORS_ORIGINS, PRODUCTION
from .db import Base, engine, get_db
from .models import AdminExportAudit, Audit, CitizenContact, CitizenUpdate, Complaint, ComplaintIntake, CitizenReceiptNotice, LoginSession, TicketAssignment, TicketEvent, TicketMessage, User, VerifiedCitizenIdentity
from .schemas import CitizenCredentials, Credentials, ComplaintSuggestion, ComplaintSubmission, ReviewInput, TrackingInput
from .services.analysis import analyze, candidate_context, duplicate_candidates
from .services.location_consistency import verify_description_location
from .services.complaint_scope import PUBLIC_ISSUE_TERMS, UNSUPPORTED_CATEGORY, public_category
from .ml.embeddings import load_encoder
from .ml.predict import ARTIFACTS, benchmark_forecast, load_text, predict_forecast
from .ml.intake import assess, load_intake_model
from .routers.location import router as location_router, in_dhaka_district
from .routers.civic_ai import router as civic_ai_router
from .services.civic_triage import category_hint, normalize_report, triage, route_and_link, evidence_assessment
from .routers.media import router as media_router
from .routers.recovery import router as recovery_router
from .routers.tickets import router as ticket_router
from .routers.operations import router as operations_router
from .routers.citizen_identity import mobile_digest, router as citizen_identity_router, start_verification
from .services.intake import masked_contact, seal_intake
from .services.evidence import check_evidence_category, evidence_json, evidence_record, prepare_evidence
from .services.notifications import worker_enabled, run_notifications, stop_notifications, notify_receipt_queued
from .privacy import redact_input, redact_contact
from .security import COOKIE, RequestProtection, configure_limit_store, get_session, guarded_password_operation, hasher, issue_session, limits, session_digest, throttle
from .ml.integrity import verify_artifacts

encoder = None
text_model = None
dummy_hash = hasher.hash(secrets.token_urlsafe(32))

@asynccontextmanager
async def lifespan(app):
    global encoder, text_model
    configure_limit_store()
    verify_artifacts(ARTIFACTS)
    with engine.begin() as connection:
        if connection.dialect.name == "postgresql":
            connection.execute(text("SELECT pg_advisory_xact_lock(81726023)"))
        Base.metadata.create_all(connection)
        if connection.dialect.name == "postgresql":
            old_limit = connection.execute(text(
                "SELECT character_maximum_length FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = 'complaints' AND column_name = 'area'"
            )).scalar()
            if old_limit is not None and old_limit < 1000:
                connection.execute(text("ALTER TABLE complaints ALTER COLUMN area TYPE VARCHAR(1000)"))
        connection.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_complaints_owner_created ON complaints (owner_id, created_at DESC)"
        ))
        connection.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_complaints_occurred_at ON complaints (occurred_at)"
        ))
    encoder = load_encoder()
    text_model = load_text()
    load_intake_model()
    worker = asyncio.create_task(run_notifications()) if worker_enabled() else None
    try:
        yield
    finally:
        await stop_notifications(worker)

app = FastAPI(title="CivicAI Bangladesh", lifespan=lifespan, docs_url=None,
              redoc_url=None, openapi_url=None if PRODUCTION else "/openapi.json")
app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)
app.add_middleware(CORSMiddleware, allow_origins=CORS_ORIGINS,
                   allow_methods=["GET", "POST", "PATCH"], allow_headers=["Content-Type"],
                   allow_credentials=True)
app.add_middleware(RequestProtection)
app.include_router(location_router)
app.include_router(civic_ai_router)
app.include_router(media_router)
app.include_router(recovery_router)
app.include_router(ticket_router)
app.include_router(operations_router)
app.include_router(citizen_identity_router)

@app.exception_handler(RequestValidationError)
async def validation_error(request, error):
    # Default Pydantic details may echo passwords, tokens or private complaint input.
    details = [{"field":".".join(map(str,item["loc"])), "type":item["type"]}
               for item in error.errors()]
    category_error = any(item["loc"][-1:] == ("category",) and item["type"] == "literal_error" for item in error.errors())
    detail = "Choose Road, Water, Waste or Electricity as the complaint category" if category_error else "Check the submitted fields"
    return JSONResponse(status_code=422,content={"detail":detail,"fields":details})

@app.exception_handler(OperationalError)
async def database_unavailable(request, error):
    return JSONResponse(status_code=503, content={"detail": "Database temporarily unavailable"})


def current_user(request: Request, db=Depends(get_db)):
    return get_session(request, db)[0]

def admin(request: Request, db=Depends(get_db)):
    user, _ = get_session(request, db)
    if user.role != "admin":
        raise HTTPException(403, "Administrator access required")
    return user

def serialize(item):
    return {key: getattr(item, key) for key in ['id', 'title', 'text', 'area', 'language', 'latitude', 'longitude', 'occurred_at', 'created_at', 'category', 'priority', 'score', 'status', 'analysis', 'duplicate_of']}

@app.get('/api/health')
def health():
    return {'status': 'ok', 'classification': 'trained' if text_model else 'rules', 'embeddings': encoder is not None, 'calibrated_model': text_model is not None, 'voice': (ARTIFACTS / 'whisper/model.bin').is_file(), 'image': (ARTIFACTS / 'road/road.onnx').is_file(), 'closure_benchmark': (ARTIFACTS / 'forecast.joblib').is_file()}

@app.get('/api/public/summary')
def public_summary(request: Request, db=Depends(get_db)):
    throttle(request, 'public-summary', 60)
    status_counts = {'Submitted': 0, 'Under review': 0, 'In progress': 0, 'Resolved': 0}
    categories = {}
    total = 0
    for status, category, count in db.execute(
        select(Complaint.status, Complaint.category, func.count()).group_by(Complaint.status, Complaint.category)
    ):
        total += count
        if status in status_counts:
            status_counts[status] += count
        categories[category] = categories.get(category, 0) + count
    # Publish only overall totals and sufficiently large categories.
    return {
        'total': total,
        'resolved': status_counts['Resolved'],
        'in_progress': status_counts['In progress'],
        'awaiting_action': status_counts['Submitted'] + status_counts['Under review'],
        'categories': [
            {'name': name, 'count': count}
            for name, count in sorted(categories.items(), key=lambda item: (-item[1], item[0]))
            if count >= 5
        ],
    }

@app.get("/api/research/closure-benchmark")
def closure_benchmark(category: str, occurred_at: datetime):
    if occurred_at.tzinfo is None:
        raise HTTPException(422, "Provide timezone information")
    result = benchmark_forecast(category, occurred_at.astimezone(timezone.utc))
    if not result:
        raise HTTPException(404, "Benchmark unavailable for this category")
    return result

@app.post("/api/auth/login")
def login(data: CitizenCredentials, request: Request, response: Response, db=Depends(get_db)):
    return authenticate(data, request, response, db, role="citizen")


@app.post("/api/auth/admin/login")
def admin_login(data: Credentials, request: Request, response: Response, db=Depends(get_db)):
    return authenticate(data, request, response, db, role="admin")


def authenticate(data, request, response, db, *, role):
    throttle(request, "login", 5)
    identifier = data.email or data.mobile
    throttle(request, "login-account", 8, identity=identifier)
    query = select(User).where(User.role == role)
    if data.email is not None:
        query = query.where(User.email == data.email)
    else:
        query = query.join(VerifiedCitizenIdentity).where(
            VerifiedCitizenIdentity.mobile_digest == mobile_digest(data.mobile))
    user = db.scalar(query)
    verified_hash = user.password_hash if user else dummy_hash
    try:
        guarded_password_operation(hasher.verify, verified_hash, data.password)
    except VerificationError:
        raise HTTPException(401, "Invalid email or password")
    if not user:
        raise HTTPException(401, "Invalid email or password")
    updated_hash = guarded_password_operation(hasher.hash, data.password) if verified_hash.startswith("$argon2") else None
    user = db.get(User, user.id, with_for_update=True, populate_existing=True)
    if not user or user.role != role or user.password_hash != verified_hash:
        raise HTTPException(401, "Invalid email or password")
    if role == "citizen" and db.get(VerifiedCitizenIdentity, user.id) is None:
        email, user_id = user.email, user.id
        db.rollback()
        return start_verification(db, request, email, verified_hash, user_id=user_id)
    if updated_hash:
        user.password_hash = updated_hash
    issue_session(db, user, response, prior_token=request.cookies.get(COOKIE))
    return account_summary(user, db)

@app.get("/api/auth/me")
def me(user=Depends(current_user), db=Depends(get_db)):
    return account_summary(user, db)


def account_summary(user, db):
    result = {"role": user.role, "email": user.email}
    contact = db.get(CitizenContact, user.id)
    if contact is not None:
        result.update(name=contact.name, mobile="•••• " + contact.mobile_last4)
    return result


@app.get("/admin", include_in_schema=False)
def admin_entry():
    return RedirectResponse("/#admin", status_code=307)

@app.get("/api/auth/me/complaints")
def my_complaints(user=Depends(current_user), db=Depends(get_db)):
    query = (
        select(Complaint.id, Complaint.title, Complaint.area, Complaint.status, Complaint.created_at)
        .where(Complaint.owner_id == user.id)
        .order_by(Complaint.created_at.desc(), Complaint.id.desc())
        .limit(100)
    )
    reports = []
    for row in db.execute(query).mappings():
        created_at = row["created_at"]
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        reports.append({**row, "created_at": created_at.astimezone(timezone.utc).isoformat()})
    return reports


@app.get("/api/auth/me/complaints/{complaint_id}")
def my_complaint_status(complaint_id: uuid.UUID, request: Request, user=Depends(current_user), db=Depends(get_db)):
    throttle(request, "my-complaint-status", 60, identity=str(user.id))
    item = db.get(Complaint, str(complaint_id))
    if item is None or item.owner_id != user.id:
        raise HTTPException(404, "Complaint not found")
    root = db.get(Complaint, item.duplicate_of) if item.duplicate_of else None
    return {"id": item.id, "title": item.title, "area": item.area,
            "status": root.status if root else item.status, "created_at": item.created_at}


@app.get("/api/auth/me/updates")
def my_updates(request: Request, user=Depends(current_user), db=Depends(get_db)):
    throttle(request, "my-updates", 60, identity=str(user.id))
    status_updates = (
        select(TicketEvent.id.label("id"), Complaint.id.label("ticket_id"), Complaint.title.label("title"),
               TicketEvent.created_at.label("created_at"), TicketEvent.status.label("kind"))
        .join(Complaint, Complaint.id == TicketEvent.complaint_id)
        .where(Complaint.owner_id == user.id,
               or_(TicketEvent.status != "Submitted", TicketEvent.created_at > Complaint.created_at))
    )
    replies = (
        select(TicketMessage.id, Complaint.id, Complaint.title, TicketMessage.created_at, literal("reply"))
        .join(Complaint, Complaint.id == TicketMessage.complaint_id)
        .where(Complaint.owner_id == user.id, TicketMessage.author_role == "admin",
               ~select(CitizenUpdate.id).where(CitizenUpdate.message_id == TicketMessage.id).exists())
    )
    workflow = (
        select(CitizenUpdate.id, Complaint.id, Complaint.title, CitizenUpdate.created_at, CitizenUpdate.kind)
        .join(Complaint, Complaint.id == CitizenUpdate.complaint_id)
        .where(Complaint.owner_id == user.id)
    )
    stream = union_all(status_updates, replies, workflow).subquery()
    return [
        {**row, "created_at": (row["created_at"].replace(tzinfo=timezone.utc)
                              if row["created_at"].tzinfo is None else row["created_at"])}
        for row in db.execute(select(stream).order_by(stream.c.created_at.desc(), stream.c.kind, stream.c.id.desc())
                              .limit(20)).mappings()
    ]

@app.post("/api/auth/logout")
def logout(request: Request, response: Response, db=Depends(get_db)):
    token = request.cookies.get(COOKIE)
    if token:
        db.execute(delete(LoginSession).where(LoginSession.digest == session_digest(token)))
        db.commit()
    response.delete_cookie(COOKIE,path="/",secure=PRODUCTION,httponly=True,samesite="strict")
    return {"message":"Signed out"}

@app.post('/api/analyze')
def analysis(data: ComplaintSuggestion, request: Request):
    throttle(request, 'analyze', 10)
    result = analyze_public_complaint(redact_contact(data.text), data.language)
    review = result.pop("assessment")
    return {**result, "department":review["department"],"summary":review["summary"],"emergency":review["emergency"], "suggested_action": review["suggested_action"]}

def analyze_public_complaint(text, language, *, selected=None, occurred_at=None):
    normalized = normalize_report(text)
    if selected is not None and selected not in PUBLIC_ISSUE_TERMS:
        raise HTTPException(422, UNSUPPORTED_CATEGORY)
    category = public_category(text, selected)
    if category is None and normalized != text and selected in (None, *PUBLIC_ISSUE_TERMS):
        category = public_category(normalized, selected)
    if category is None:
        alternative = (public_category(text) or public_category(normalized)) if selected in PUBLIC_ISSUE_TERMS else None
        if alternative is not None:
            raise HTTPException(422, f"Complaint text appears to describe {alternative}. Check the category or description")
        raise HTTPException(422, UNSUPPORTED_CATEGORY)
    result = analyze(text, text_model, language)
    category = public_category(text, selected, result["category"]) or category
    if result["category"] != category:
        result["category"] = category
        result["keywords"] = []
        result["confidence"] = None
        result["low_confidence"] = True
        if result["models"]:
            result["models"]["category"]["policy_override"] = category
    if occurred_at is not None:
        result["forecast"] = predict_forecast(category, occurred_at)
    return triage(text, result, text[:120])


@app.post('/api/complaints')
def create(data: ComplaintSubmission, request: Request, db=Depends(get_db)):
    return save_complaint(data, request, db)


@app.post('/api/complaints/with-evidence')
def create_with_evidence(request: Request, complaint: str = Form(max_length=12000),
                         file: UploadFile = File(), db=Depends(get_db)):
    try:
        data = ComplaintSubmission.model_validate_json(complaint)
    except ValidationError as error:
        raise RequestValidationError(error.errors()) from error
    return save_complaint(data, request, db, file)


def save_complaint(data: ComplaintSubmission, request: Request, db, file: UploadFile | None = None):
    throttle(request, 'submit', 5)
    user, _ = get_session(request, db, required=False)
    if not user and not data.mobile:
        raise HTTPException(422, "A Bangladesh mobile number is required for guest complaints")
    if not user:
        throttle(request, "submit-guest-mobile", 3, identity=data.mobile)
    if data.latitude is None or not in_dhaka_district(data.latitude, data.longitude):
        raise HTTPException(422, "Only mapped locations within Dhaka district are accepted. Select a Dhaka map pin")
    data = redact_input(data)
    result = analyze_public_complaint(data.text, data.language, selected=data.category, occurred_at=data.occurred_at)
    verify_description_location(data.text, data.latitude, data.longitude)
    provenance = {}
    media = prepare_evidence(file, provenance) if file is not None else None
    if media is not None and media[1] != 'image/jpeg':
        raise HTTPException(422, 'Only photos are accepted for new complaints')
    if media is not None:
        extent = check_evidence_category(*media, result["category"])
        result["assessment"]["evidence"] = {**evidence_assessment(db, media, result["category"]), **provenance,
                                             "severity":extent or "uncertain"}
    tracking_key = secrets.token_urlsafe(24)
    item = Complaint(id=str(uuid.uuid4()), tracking_hash=hashlib.sha256(tracking_key.encode()).hexdigest(),
                     owner_id=user.id if user else None, **data.model_dump(exclude={"mobile", "category"}),
                     category=result["category"], priority=result["priority"], score=result["score"], analysis=result)
    route_and_link(db, item)
    db.add(seal_intake(item, data.mobile, request))
    db.add(TicketEvent(complaint_id=item.id, status=item.status, created_at=item.created_at))
    evidence = evidence_record(item.id, *media) if media else None
    if evidence is not None:
        db.add(evidence)
    receipt_queued = user is not None and user.role == 'citizen' and db.get(VerifiedCitizenIdentity, user.id) is not None
    if receipt_queued:
        db.add(CitizenReceiptNotice(complaint_id=item.id))
    db.commit()
    if receipt_queued:
        notify_receipt_queued()
    response = serialize(item)
    response.pop("duplicate_of", None)
    response["grouped"] = bool(item.duplicate_of)
    response["analysis"] = {key: value for key, value in result.items() if key != "assessment"}
    response["analysis"].update(department=result["assessment"]["department"], emergency=result["assessment"]["emergency"], summary=result["assessment"]["summary"])
    if evidence is not None:
        response["evidence"] = evidence_json(evidence)
    return {**response, "tracking_key": tracking_key}

@app.post('/api/track/{complaint_id}')
def track(complaint_id: uuid.UUID, payload: TrackingInput, request: Request, db=Depends(get_db)):
    throttle(request, 'track', 15)
    item = db.get(Complaint, str(complaint_id))
    key = hashlib.sha256(payload.tracking_key.encode()).hexdigest()
    good_key = secrets.compare_digest(item.tracking_hash if item else "0"*64, key)
    if not item or not good_key:
        raise HTTPException(404, "Complaint or tracking key not found")
    root = db.get(Complaint,item.duplicate_of) if item.duplicate_of else None
    return {**{key:getattr(item,key) for key in ("id","title","category","priority","created_at")},
            "status":root.status if root else item.status}

def admin_filters(status: str = Query(default="", max_length=24),
                  category: str = Query(default="", max_length=32),
                  area: str = Query(default="", max_length=1000),
                  after: datetime | None = None, before: datetime | None = None,
                  search: str = Query(default="", max_length=120), review_only: bool = False,
                  overdue: bool = False, urgent_review: bool = False, uncertain: bool = False):
    if any(value is not None and value.tzinfo is None for value in (after, before)):
        raise HTTPException(422, "Filters must include timezone information")
    if after and before and after > before:
        raise HTTPException(422, "The start date must precede the end date")
    query = select(Complaint, ComplaintIntake).outerjoin(ComplaintIntake)
    if overdue:
        query = query.join(TicketAssignment, Complaint.id == TicketAssignment.complaint_id).where(
            Complaint.status != "Resolved", TicketAssignment.responded_at.is_(None),
            TicketAssignment.response_due_at <= datetime.now(timezone.utc))
    if status:
        query = query.where(Complaint.status == status)
    if review_only or urgent_review or uncertain:
        query = query.where(Complaint.status != "Resolved",
                            Complaint.analysis["requires_review"].as_boolean().is_not(False))
    if uncertain:
        query = query.where(Complaint.analysis["low_confidence"].as_boolean().is_(True))
    if urgent_review:
        query = query.where(or_(Complaint.priority.in_(("High", "Critical")),
                                Complaint.analysis["severity"].as_string() == "High"))
    if category:
        query = query.where(Complaint.category == category)
    if area:
        query = query.where(Complaint.area.icontains(area, autoescape=True))
    if after:
        query = query.where(Complaint.occurred_at >= after.astimezone(timezone.utc))
    if before:
        query = query.where(Complaint.occurred_at <= before.astimezone(timezone.utc))
    if search:
        query = query.where(or_(*(field.icontains(search, autoescape=True)
                                  for field in (Complaint.title, Complaint.text, Complaint.area, Complaint.id))))
    return query.order_by(Complaint.created_at.desc(), Complaint.id.desc())


@app.get('/api/admin/complaints')
def all_complaints(query=Depends(admin_filters), offset: int = Query(default=0, ge=0),
                   limit: int = Query(default=500, ge=1, le=500), user=Depends(admin), db=Depends(get_db)):
    return [{**serialize(item), "intake": masked_contact(intake)}
            for item, intake in db.execute(query.offset(offset).limit(limit))]


def csv_cell(value):
    text = str(value if value is not None else "")
    return "'" + text if re.match(r"^[\s\u200b-\u200f]*[=+@\-]|^[\t\r\n]", text) else text


@app.get('/api/admin/complaints/export')
def export_complaints(request: Request, offset: int = Query(default=0, ge=0),
                      query=Depends(admin_filters), user=Depends(admin), db=Depends(get_db)):
    throttle(request, "admin-export", 6, identity=str(user.id))
    reports = db.execute(query.offset(offset).limit(5001)).all()
    if len(reports) > 5000:
        raise HTTPException(422, "Filter the report to 5000 complaints or fewer")
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(("Tracking ID", "Title", "Area", "Incident time", "Submission time", "Category",
                     "Priority", "Status", "Language", "Masked mobile", "Mobile verified", "Review flags"))
    for item, intake in reports:
        contact = masked_contact(intake) or {}
        flags = (item.analysis.get("assessment") or {}).get("flags", [])
        writer.writerow(map(csv_cell, (item.id, item.title, item.area, item.occurred_at, item.created_at,
                                       item.category, item.priority, item.status, item.language,
                                       contact.get("mobile"), contact.get("verified"), ", ".join(flags))))
    db.add(AdminExportAudit(actor_id=user.id, count=len(reports)))
    db.commit()
    return Response("\ufeff" + output.getvalue(), media_type="text/csv", headers={
        "Content-Disposition": 'attachment; filename="civicai-complaints.csv"',
    })

def recent_complaints():
    return select(Complaint).order_by(Complaint.created_at.desc(), Complaint.id.desc()).limit(500)

@app.patch('/api/admin/complaints/{complaint_id}')
def review(complaint_id: str, data: ReviewInput, user=Depends(admin), db=Depends(get_db)):
    item = db.get(Complaint, complaint_id, with_for_update=True)
    if not item:
        raise HTTPException(404, 'Complaint not found')
    if data.status == 'Resolved' and item.status != 'Resolved' and db.get(TicketAssignment, item.id):
        raise HTTPException(409, 'Use the resolution form to attach proof for this assigned ticket')
    if data.duplicate_of:
        target = db.get(Complaint, data.duplicate_of)
        if not target or target.id == item.id or target.duplicate_of:
            raise HTTPException(400, 'Select a separate original incident')
        if candidate_context(item, target) is None or target.status == 'Resolved':
            raise HTTPException(400, 'The selected incident has incompatible location, time or status')
        if db.scalar(select(Complaint).where(Complaint.duplicate_of == item.id)):
            raise HTTPException(400, 'Move existing linked reports before linking this incident')
    if item.status != data.status:
        db.add(TicketEvent(complaint_id=item.id, status=data.status))
    previous = {"category": item.category, "priority": item.priority}
    proposal = (item.analysis or {}).get("review_proposal") or previous
    for key in ['status', 'priority', 'duplicate_of']:
        setattr(item, key, getattr(data, key))
    item.category = data.category or item.category
    decision = {"category": item.category, "priority": item.priority}
    note = redact_contact(data.note.strip())
    if len(note) < 5:
        raise HTTPException(422, 'Explain your review decision')
    item.analysis = {**item.analysis, 'requires_review': False, 'review_note': note,
                     'review_proposal': proposal, 'review_decision': decision}
    audit_entry = {**data.model_dump(exclude={'note'}), 'note': note, 'proposal': proposal,
                   'previous': previous, 'decision': decision}
    db.add(Audit(actor_id=user.id, complaint_id=item.id, action=json.dumps(audit_entry)))
    db.commit()
    return {**serialize(item), "intake": masked_contact(db.get(ComplaintIntake, item.id))}

@app.get('/api/admin/duplicates/{complaint_id}')
def duplicates(complaint_id: str, request: Request, user=Depends(admin), db=Depends(get_db)):
    throttle(request,"admin-duplicates",60,identity=str(user.id))
    item = db.get(Complaint, complaint_id)
    if not item:
        raise HTTPException(404, 'Complaint not found')
    window = timedelta(hours=72)
    query = (
        select(Complaint)
        .where(Complaint.id != item.id, Complaint.status != 'Resolved',
               Complaint.occurred_at.between(item.occurred_at - window, item.occurred_at + window))
        .order_by(Complaint.occurred_at.desc(), Complaint.id)
    )
    return duplicate_candidates(item, db.scalars(query).all(), encoder)

@app.get('/api/admin/audit')
def audit(user=Depends(admin), db=Depends(get_db)):
    events = [
        {"id": row.id, "complaint_id": row.complaint_id, "actor_id": row.actor_id,
         "action": row.action, "created_at": row.created_at}
        for row in db.scalars(select(Audit).order_by(Audit.id.desc()).limit(100))
    ]
    events.extend({
        "id": f"export-{row.id}", "complaint_id": None, "actor_id": row.actor_id,
        "action": json.dumps({"event": "complaint_export", "count": row.count}), "created_at": row.created_at,
    } for row in db.scalars(select(AdminExportAudit).order_by(AdminExportAudit.id.desc()).limit(100)))
    return sorted(events, key=lambda event: event["created_at"], reverse=True)[:100]

# Mount only after API routes, so the bundled production frontend shares the origin.
from pathlib import Path
from fastapi.staticfiles import StaticFiles
static_path = Path(__file__).resolve().parents[2] / 'dist'
if static_path.is_dir():
    app.mount('/', StaticFiles(directory=static_path, html=True), name='frontend')
