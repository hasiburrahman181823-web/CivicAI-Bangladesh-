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
from ..models import CitizenReceiptNotice, Complaint, TicketAssignment, TicketNotice, User
from ..routers.recovery import deliver_email, mail_settings

logger = logging.getLogger(__name__)
_notification_wakeup = None


def notify_receipt_queued():
    """Wake the durable queue worker from a synchronous request thread."""
    wakeup = _notification_wakeup
    if wakeup is None:
        return
    loop, event = wakeup
    try:
        loop.call_soon_threadsafe(event.set)
    except RuntimeError:
        # A shutdown/restart leaves the committed receipt for the next worker.
        logger.info("Receipt queued during notification worker shutdown")




def enabled():
    return os.getenv("TICKET_NOTIFICATIONS_ENABLED", "").strip().lower() == "true"


def worker_enabled():
    return enabled() or mail_settings() is not None


def receipt_url(complaint_id):
    base = os.getenv("CIVICAI_PUBLIC_URL", "https://civicai-bangladesh-live-tivv.onrender.com").strip().rstrip("/")
    if not base.startswith("https://") and not base.startswith("http://localhost"):
        raise ValueError("Set a valid CIVICAI_PUBLIC_URL")
    return f"{base}/#track?ticket={complaint_id}"


def deliver_citizen_receipts():
    settings = mail_settings()
    if settings is None:
        return
    for _ in range(10):
        with SessionLocal() as db:
            now = datetime.now(timezone.utc)
            # Uncertain provider outcomes are held for review so a receipt is not sent twice.
            db.execute(update(CitizenReceiptNotice).where(
                CitizenReceiptNotice.state == "processing",
                CitizenReceiptNotice.send_after <= now - timedelta(minutes=5)
            ).values(state="unknown"))
            next_id = select(CitizenReceiptNotice.complaint_id).where(
                CitizenReceiptNotice.state == "pending", CitizenReceiptNotice.send_after <= now
            ).order_by(CitizenReceiptNotice.send_after).limit(1).scalar_subquery()
            complaint_id = db.execute(update(CitizenReceiptNotice).where(
                CitizenReceiptNotice.complaint_id == next_id,
                CitizenReceiptNotice.state == "pending"
            ).values(state="processing", attempts=CitizenReceiptNotice.attempts + 1, send_after=now)
                .returning(CitizenReceiptNotice.complaint_id)).scalar_one_or_none()
            db.commit()
            if complaint_id is None:
                return
            notice = db.get(CitizenReceiptNotice, complaint_id)
            item = db.get(Complaint, complaint_id)
            person = db.get(User, item.owner_id) if item and item.owner_id else None
            if person is None or person.role != "citizen":
                notice.state = "cancelled"
            else:
                subject = "CivicAI Bangladesh complaint received"
                message = (f"Your complaint has been received.\n"
                           f"Complaint ID: {item.id}\n"
                           f"Current status: Submitted\n"
                           f"Track its latest status: {receipt_url(item.id)}\n\n"
                           "Sign in to your registered account to view it. "
                           "If you did not submit this complaint, contact CivicAI support.")
                try:
                    deliver_email(settings, person.email, subject, message)
                    notice.state = "accepted"
                except (httpx.ConnectError, httpx.ConnectTimeout):
                    if notice.attempts < 3:
                        notice.state = "pending"
                        notice.send_after = now + timedelta(minutes=2 * notice.attempts)
                    else:
                        notice.state = "unknown"
                except httpx.HTTPStatusError as error:
                    if error.response.status_code == 429 and notice.attempts < 3:
                        notice.state = "pending"
                        notice.send_after = now + timedelta(minutes=2 * notice.attempts)
                    else:
                        notice.state = "rejected" if error.response.status_code < 500 else "unknown"
                    logger.warning("Citizen receipt email failed (%s)", error.response.status_code)
                except (httpx.RequestError, ValueError) as error:
                    notice.state = "unknown"
                    logger.warning("Citizen receipt email failed (%s)", type(error).__name__)
            db.commit()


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
    global _notification_wakeup
    event = asyncio.Event()
    handle = (asyncio.get_running_loop(), event)
    _notification_wakeup = handle
    try:
        while True:
            event.clear()
            try:
                # Citizen receipts run first, including on immediate submission wakeups.
                await asyncio.to_thread(deliver_citizen_receipts)
                if enabled():
                    await asyncio.to_thread(deliver_batch)
            except Exception as exc:
                logger.warning("Ticket notice worker paused after %s", type(exc).__name__)
            try:
                await asyncio.wait_for(event.wait(), timeout=30)
            except asyncio.TimeoutError:
                pass
    finally:
        if _notification_wakeup is handle:
            _notification_wakeup = None


async def stop_notifications(task):
    if task is not None:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
