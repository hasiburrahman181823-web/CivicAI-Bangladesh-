import hashlib
import hmac
import logging
import secrets
from datetime import datetime, timedelta, timezone

import httpx
from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from ..config import JWT_SECRET
from ..db import get_db
from ..models import CitizenContact, CitizenEmailChallenge, User, VerifiedCitizenIdentity
from ..schemas import AccountEmail, Registration
from ..security import guarded_password_operation, hasher, throttle
from ..services.intake import configured_key, vault
from .recovery import deliver_email, mail_settings, utc

router = APIRouter(prefix="/api/auth")
logger = logging.getLogger(__name__)
LIFETIME = timedelta(minutes=10)
RESEND_DELAY = timedelta(seconds=45)
INVALID_CODE = "Invalid or expired verification code"


class VerificationChallenge(AccountEmail):
    challenge: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


class EmailConfirmation(VerificationChallenge):
    code: str = Field(pattern=r"^[0-9]{6}$")


def mobile_digest(mobile):
    return hmac.new((configured_key or JWT_SECRET).encode(),
                    f"civicai:citizen-mobile:{mobile}".encode(), hashlib.sha256).hexdigest()


def otp_digest(challenge, code):
    return hmac.new(JWT_SECRET.encode(), f"civicai:verify-email:{challenge}:{code}".encode(),
                    hashlib.sha256).hexdigest()


def start_verification(db, request, email, password_hash, *, name=None, mobile=None, user_id=None):
    now = datetime.now(timezone.utc)
    db.execute(delete(CitizenEmailChallenge).where(CitizenEmailChallenge.expires_at <= now))
    grant = db.get(CitizenEmailChallenge, email, with_for_update=True) or CitizenEmailChallenge(email=email)
    check_resend_delay(grant, now)
    grant.password_hash = password_hash
    grant.name = name
    grant.sealed_mobile = vault.encrypt(mobile.encode()) if mobile else None
    grant.user_id = user_id
    return send_verification(db, request, grant, now)


def check_resend_delay(grant, now):
    if grant.expires_at and utc(grant.expires_at) > now + LIFETIME - RESEND_DELAY:
        raise HTTPException(429, "Wait before requesting another verification code")


def send_verification(db, request, grant, now):
    email = grant.email
    throttle(request, "verify-email-send", 3)
    throttle(request, "verify-email-send-address", 2, identity=email)
    settings = mail_settings()
    if settings is None:
        raise HTTPException(503, "Email verification is temporarily unavailable")

    challenge = secrets.token_urlsafe(32)
    code = f"{secrets.randbelow(1_000_000):06d}"
    grant.challenge = challenge
    grant.digest = otp_digest(challenge, code)
    grant.expires_at, grant.attempts = now + LIFETIME, 0
    db.add(grant)
    try:
        db.flush()
        deliver_email(settings, email, "CivicAI Bangladesh email verification",
                      f"Your CivicAI Bangladesh verification code is {code}. "
                      "It expires in 10 minutes. If you did not request it, ignore this email.")
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(429, "Wait before requesting another verification code") from None
    except httpx.HTTPError as error:
        db.rollback()
        status = error.response.status_code if isinstance(error, httpx.HTTPStatusError) else type(error).__name__
        logger.warning("Verification email failed through %s (%s)", settings[0], status)
        raise HTTPException(503, "Email verification is temporarily unavailable") from None
    return {"verification_required": True, "email": email, "challenge": challenge}


@router.post("/register")
def register(data: Registration, request: Request, db=Depends(get_db)):
    throttle(request, "register", 3)
    existing = db.scalar(select(User.id).where(User.email == data.email))
    if existing is not None:
        raise HTTPException(409, "Registration could not be started. Sign in or reset your password.")
    password_hash = guarded_password_operation(hasher.hash, data.password)
    return start_verification(db, request, data.email, password_hash, name=data.name, mobile=data.mobile)


@router.post("/resend-verification")
def resend_verification(data: VerificationChallenge, request: Request, db=Depends(get_db)):
    throttle(request, "verify-email-resend", 4)
    now = datetime.now(timezone.utc)
    grant = db.get(CitizenEmailChallenge, data.email, with_for_update=True)
    if (grant is None or not hmac.compare_digest(grant.challenge, data.challenge)
            or utc(grant.expires_at) <= now):
        raise HTTPException(410, "Start email verification again")
    check_resend_delay(grant, now)
    return send_verification(db, request, grant, now)


@router.post("/verify-email")
def verify_email(data: EmailConfirmation, request: Request, db=Depends(get_db)):
    throttle(request, "verify-email-confirm", 10)
    throttle(request, "verify-email-confirm-address", 5, identity=data.email)
    grant = db.get(CitizenEmailChallenge, data.email, with_for_update=True)
    if (grant is None or not hmac.compare_digest(grant.challenge, data.challenge)
            or utc(grant.expires_at) <= datetime.now(timezone.utc) or grant.attempts >= 5):
        raise HTTPException(400, INVALID_CODE)
    if not hmac.compare_digest(grant.digest, otp_digest(data.challenge, data.code)):
        grant.attempts += 1
        db.commit()
        raise HTTPException(400, INVALID_CODE)

    try:
        if grant.user_id is None:
            mobile = vault.decrypt(grant.sealed_mobile).decode()
            user = User(email=grant.email, password_hash=grant.password_hash, role="citizen")
            db.add(user)
            db.flush()
            db.add(CitizenContact(user_id=user.id, name=grant.name, sealed_mobile=grant.sealed_mobile,
                                  mobile_last4=mobile[-4:]))
            db.add(VerifiedCitizenIdentity(user_id=user.id, mobile_digest=mobile_digest(mobile)))
        else:
            user = db.get(User, grant.user_id, with_for_update=True)
            if not user or user.role != "citizen" or user.email != grant.email or user.password_hash != grant.password_hash:
                raise HTTPException(400, INVALID_CODE)
            if db.get(VerifiedCitizenIdentity, user.id) is None:
                contact = db.get(CitizenContact, user.id)
                mobile = vault.decrypt(contact.sealed_mobile).decode() if contact else None
                digest = mobile_digest(mobile) if mobile else None
                if digest and db.scalar(select(VerifiedCitizenIdentity.user_id).where(
                    VerifiedCitizenIdentity.mobile_digest == digest
                )) is not None:
                    digest = None
                db.add(VerifiedCitizenIdentity(user_id=user.id, mobile_digest=digest))
        db.delete(grant)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Email or mobile number is already in use") from None
    except InvalidToken:
        db.rollback()
        raise HTTPException(503, "Contact information is temporarily unavailable") from None
    return {"verified": True}
