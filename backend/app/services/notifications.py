import asyncio
import json
import logging
import os
import re
from contextlib import suppress
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import select, update

from ..db import SessionLocal
from ..models import Complaint, TicketAssignment, TicketNotice, User
from ..routers.recovery import deliver_email, mail_settings

logger = logging.getLogger(__name__)


def enabled():
    return os.getenv("TICKET_NOTIFICATIONS_ENABLED", "").strip().lower() == "true"


def channels():
    result = []
    if mail_settings():
        result.append("email")
    if os.getenv("BREVO_API_KEY", "").strip() and os.getenv("TICKET_SMS_SENDER", "").strip():
        result.append("sms")
    return result


def queue_assignment_notices(db, assignment):
    db.execute(update(TicketNotice).where(
        TicketNotice.complaint_id == assignment.complaint_id, TicketNotice.state == "pending"
    ).values(state="cancelled"))
    if not enabled():
        return
    now = datetime.now(timezone.utc)
    for channel in channels():
        complaint = db.get(Complaint, assignment.complaint_id)
        emergency = complaint and (complaint.analysis or {}).get("assessment", {}).get("emergency")
        db.add(TicketNotice(complaint_id=assignment.complaint_id, kind="emergency" if emergency else "assigned",
                            channel=channel, officer_id=assignment.officer_id,
                            response_due_at=assignment.response_due_at, send_after=now))
        if os.getenv("TICKET_SUPERVISOR_EMAIL", "").strip():
            db.add(TicketNotice(complaint_id=assignment.complaint_id, kind="overdue",
                                channel=channel, officer_id=assignment.officer_id,
                                response_due_at=assignment.response_due_at, send_after=assignment.response_due_at))


def claim_notice(db, now):
    stale = now - timedelta(minutes=5)
    db.execute(update(TicketNotice).where(
        TicketNotice.state == "processing", TicketNotice.send_after <= stale
    ).values(state="unknown"))
    next_id = select(TicketNotice.id).where(
        TicketNotice.state == "pending", TicketNotice.send_after <= now
    ).order_by(TicketNotice.send_after, TicketNotice.id).limit(1).scalar_subquery()
    row = db.execute(update(TicketNotice).where(
        TicketNotice.id == next_id, TicketNotice.state == "pending"
    ).values(state="processing", attempts=TicketNotice.attempts + 1, send_after=now)
        .returning(TicketNotice.id)).scalar_one_or_none()
    db.commit()
    return row


def utc(value):
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


def recipient(db, notice, assignment):
    if notice.kind in {"assigned","emergency"}:
        person = db.get(User, assignment.officer_id)
    else:
        email = os.getenv("TICKET_SUPERVISOR_EMAIL", "").strip().lower()
        person = db.scalar(select(User).where(User.email == email, User.role == "admin"))
    return person.email if person and person.role == "admin" else None


def send_sms(email, message):
    raw = json.loads(os.getenv("TICKET_STAFF_SMS_NUMBERS", "{}"))
    mobile = raw.get(email) if isinstance(raw, dict) else None
    sender = os.getenv("TICKET_SMS_SENDER", "").strip()
    key = os.getenv("BREVO_API_KEY", "").strip()
    if not isinstance(mobile, str) or not re.fullmatch(r"\+8801[3-9]\d{8}", mobile) or not sender or not key:
        return False
    response = httpx.post(
        "https://api.brevo.com/v3/transactionalSMS/send",
        headers={"api-key": key}, timeout=8.0,
        json={"sender": sender, "recipient": mobile, "content": message, "type": "transactional"},
    )
    response.raise_for_status()
    return True


def dispatch_notice(db, notice, now):
    assignment = db.get(TicketAssignment, notice.complaint_id)
    item = db.get(Complaint, notice.complaint_id)
    if not assignment or not item or item.status == "Resolved":
        return "cancelled"
    if (notice.officer_id != assignment.officer_id
            or utc(notice.response_due_at) != utc(assignment.response_due_at)):
        return "cancelled"
    overdue = notice.kind == "overdue"
    if overdue and (assignment.responded_at is not None or utc(assignment.response_due_at) > now):
        return "cancelled"
    email = recipient(db, notice, assignment)
    if not email:
        return "unconfigured"
    subject = "CivicAI emergency review" if notice.kind == "emergency" else ("CivicAI ticket overdue" if overdue else "CivicAI ticket assigned")
    message = f"{subject}: {item.id}. Open CivicAI's staff workspace to review."
    if notice.channel == "sms":
        if not send_sms(email, message):
            return "unconfigured"
    else:
        settings = mail_settings()
        if not settings:
            return "unconfigured"
        deadline = utc(assignment.response_due_at).isoformat()
        deliver_email(settings, email, subject, f"{message}\nResponse deadline (UTC): {deadline}")
    if overdue and assignment.escalated_at is None:
        db.execute(update(TicketAssignment).where(
            TicketAssignment.complaint_id == item.id,
            TicketAssignment.response_due_at == assignment.response_due_at,
            TicketAssignment.responded_at.is_(None), TicketAssignment.escalated_at.is_(None)
        ).values(escalated_at=now))
    return "accepted"


def deliver_batch():
    for _ in range(10):
        with SessionLocal() as db:
            now = datetime.now(timezone.utc)
            notice_id = claim_notice(db, now)
            if notice_id is None:
                return
            notice = db.get(TicketNotice, notice_id)
            retryable = False
            try:
                state = dispatch_notice(db, notice, now)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                state, retryable = "rejected", True
            except httpx.HTTPStatusError as error:
                code = error.response.status_code
                state, retryable = ("unknown" if code >= 500 else "rejected"), code == 429
            except httpx.RequestError:
                state = "unknown"
            except ValueError:
                state = "unconfigured"
            if retryable and notice.attempts < 3:
                state = "pending"
                notice.send_after = now + timedelta(minutes=2 * notice.attempts)
            notice.state = state
            db.commit()


async def run_notifications():
    while True:
        try:
            await asyncio.to_thread(deliver_batch)
        except Exception as exc:
            logger.warning("Ticket notice worker paused after %s", type(exc).__name__)
        await asyncio.sleep(30)


async def stop_notifications(task):
    if task is not None:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
