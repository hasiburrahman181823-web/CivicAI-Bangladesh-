import io
import itertools
import re
import json
import os
import tempfile
import uuid
import httpx
import jwt
import av
import pytest
from argon2 import PasswordHasher
from PIL import Image
from sqlalchemy import select
from pathlib import Path
from datetime import datetime, timezone, timedelta
os.environ['DATABASE_URL'] = 'sqlite:///' + str(Path(tempfile.mkdtemp()) / 'test.db')
from fastapi.testclient import TestClient
from backend.app.main import app, limits, hasher
from backend.app.db import Base, SessionLocal, get_db
from backend.app.models import CitizenContact, Complaint, ComplaintIntake, EmailResetCode, TicketAssignment, TicketEvent, TicketNotice, User
from backend.app.routers import citizen_identity, recovery, tickets
from backend.app.services import notifications
from backend.app.ml import evidence_match
from backend.app.security import JWT_SECRET, SESSION_AUDIENCE, SESSION_ISSUER


def test_emergency_routing_and_private_cluster_tracking(monkeypatch):
    limits.clear()
    report = payload(text="The market building is on fire and residents are trapped", area="Intake fixture market")
    with TestClient(app) as client:
        officer_email = "intake-routing@example.org"
        with SessionLocal() as db:
            db.add(User(email=officer_email, password_hash="unused", role="admin"))
            db.commit()
        monkeypatch.setenv("CIVICAI_DEPARTMENT_OFFICERS", json.dumps({"Fire": officer_email}))
        monkeypatch.setenv("TICKET_NOTIFICATIONS_ENABLED", "true")
        monkeypatch.setattr(notifications, "channels", lambda: ["email"])
        first = client.post("/api/complaints", json=report)
        assert first.status_code == 200, first.text
        parent = first.json()
        assert parent["category"] == "Fire" and parent["priority"] == "High"
        assert parent["analysis"]["emergency"] and parent["analysis"]["summary"]
        second = client.post("/api/complaints", json=report)
        assert second.status_code == 200, second.text
        child = second.json()
        assert child["grouped"] and parent["id"] != child["id"]
        with SessionLocal() as db:
            assert db.get(TicketAssignment, parent["id"]).department == "Fire service liaison"
            assert db.scalar(select(TicketNotice).where(TicketNotice.complaint_id == parent["id"], TicketNotice.kind == "emergency"))
            for notice in db.scalars(select(TicketNotice).where(TicketNotice.complaint_id.in_([parent["id"], child["id"]]))):
                db.delete(notice)
            db.get(Complaint, parent["id"]).status = "In progress"
            db.commit()
        track = "/api/track/" + child["id"]
        assert client.post(track, json={"tracking_key":parent["tracking_key"]}).status_code == 404
        tracked = client.post(track, json={"tracking_key":child["tracking_key"]}).json()
        assert tracked["status"] == "In progress" and parent["id"] not in tracked.values()
        assert client.get("/api/admin/civic-intelligence").status_code in (401,403)


def test_intake_moderation_negation_and_dialect():
    limits.clear()
    with TestClient(app) as client:
        def preview(text):
            return client.post("/api/analyze",json={"text":text,"language":"English"})
        assert preview("There is no gas leak in the gas pipe.").json()["emergency"] is False
        assert preview("The gas pipe has a gas leak outside our school.").json()["emergency"] is True
        assert preview("The road is damaged, fuck you").status_code == 422
        translated = client.post("/api/language/standard-bangla",json={"text":"আমাগো এলাকায় পানি নাই","language":"Bangla"})
        import unicodedata
        assert unicodedata.normalize("NFC", translated.json()["text"]) == unicodedata.normalize("NFC", "আমাদের এলাকায় পানি নেই")


def payload(**changes):
    return {'title': 'Water supply issue', 'text': 'No water near the school for three days', 'area': 'Mirpur 10', 'language': 'English', 'mobile': '01700001234', 'occurred_at': (datetime.now(timezone.utc)-timedelta(hours=1)).isoformat(), **changes}


_test_mobiles = itertools.count(20000000)


def verification_email(monkeypatch, outbox):
    monkeypatch.setattr(citizen_identity, "mail_settings", lambda: ("test", "test", "test@example.org"))
    monkeypatch.setattr(citizen_identity, "deliver_email", lambda _, email, subject, body: outbox.append(
        (email, re.search(r"\b[0-9]{6}\b", body).group())
    ))


def confirm_email(client, pending, code):
    return client.post("/api/auth/verify-email", json={
        "email": pending["email"], "challenge": pending["challenge"], "code": code,
    })


def register_citizen(client, credentials):
    outbox = []
    with pytest.MonkeyPatch.context() as patch:
        verification_email(patch, outbox)
        response = client.post("/api/auth/register", json={
            "name": "Test Citizen", "mobile": f"017{next(_test_mobiles)}", **credentials,
        })
    if response.status_code != 200:
        return response
    return confirm_email(client, response.json(), outbox[-1][1])

def test_urgent_review_filter_includes_high_severity_without_changing_priority():
    limits.clear()
    staff = {"email": "urgent-review@example.org", "password": "test-urgent-review-1234"}
    with TestClient(app) as admin:
        with SessionLocal() as db:
            db.add(User(email=staff["email"], password_hash=hasher.hash(staff["password"]), role="admin"))
            db.commit()
        ids = []
        for i in range(3):
            created = admin.post("/api/complaints", json=payload(title=f"Urgent fixture {i}"))
            assert created.status_code == 200
            ids.append(created.json()["id"])
        with SessionLocal() as db:
            for ticket_id, severity, requires_review in zip(ids, ("High", "Low", "High"), (True, True, False), strict=True):
                item = db.get(Complaint, ticket_id)
                item.priority = "Low"
                item.analysis = {**item.analysis, "severity": severity, "requires_review": requires_review}
            db.commit()
        assert admin.get("/api/admin/complaints?urgent_review=true").status_code == 401
        assert admin.post("/api/auth/admin/login", json=staff).status_code == 200
        rows = admin.get("/api/admin/complaints?urgent_review=true&search=Urgent%20fixture").json()
        assert [(row["id"], row["priority"]) for row in rows] == [(ids[0], "Low")]
        rows = admin.get("/api/admin/complaints?search=Urgent%20fixture").json()
        assert {row["id"] for row in rows} == set(ids)


def test_assignment_deadline_resolution_proof_and_owner_reopen():
    limits.clear()
    staff = {"email": "workflow-officer@example.org", "password": "test-workflow-officer-1234"}
    owner = {"email": "workflow-citizen@example.org", "password": "test-workflow-citizen-1234"}
    with TestClient(app) as citizen, TestClient(app) as admin:
        with SessionLocal() as db:
            db.add(User(email=staff["email"], password_hash=hasher.hash(staff["password"]), role="admin"))
            db.commit()
        assert admin.post("/api/auth/admin/login", json=staff).status_code == 200
        assert register_citizen(citizen, owner).status_code == 200
        assert citizen.post("/api/auth/login", json=owner).status_code == 200
        created = citizen.post("/api/complaints", json=payload())
        assert created.status_code == 200, created.text
        ticket_id = created.json()["id"]
        path = f"/api/tickets/{ticket_id}"
        assignment = {"ward": "10", "department": "Water", "officer_email": staff["email"],
                      "response_due_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()}
        assert citizen.post(path + "/assignment", json=assignment).status_code == 403
        assert admin.post(path + "/assignment", json=assignment).status_code == 200
        assert "officer_email" not in citizen.get(path).json()["workflow"]
        assert admin.post(path + "/assignment", json=assignment).status_code == 200
        request_more = {"body": "Please send the location of the leak", "kind": "information_requested"}
        assert citizen.post(path + "/messages", json=request_more).status_code == 403
        assert admin.post(path + "/messages", json=request_more).status_code == 201
        kinds = [row["kind"] for row in citizen.get("/api/auth/me/updates").json()
                 if row["ticket_id"] == ticket_id]
        assert sorted(kinds) == ["assigned", "information_requested"]
        assert citizen.get("/api/admin/wards").status_code == 403
        assert citizen.get("/api/public/wards").json()["wards"] == []
        assert admin.post(path + "/escalation").status_code == 409
        with SessionLocal() as db:
            db.get(TicketAssignment, ticket_id).response_due_at = datetime.now(timezone.utc) - timedelta(minutes=1)
            db.commit()
        overdue = admin.get("/api/admin/complaints?overdue=true").json()
        assert ticket_id in {item["id"] for item in overdue}
        report = admin.get("/api/admin/wards").json()
        ward = next(row for row in report["wards"] if row["ward"] == "10")
        assert ward["overdue"] >= 1 and ward["first_response_hours"] is not None
        assert admin.post(path + "/escalation").json()["escalated_at"] is not None
        assert admin.post(path + "/response").json()["responded_at"] is not None
        response = admin.patch(f"/api/admin/complaints/{ticket_id}",
                               json={"status": "Resolved", "priority": "High", "note": "Repaired pipe"})
        assert response.status_code == 409
        photo = io.BytesIO()
        Image.new("RGB", (16, 16), "blue").save(photo, "PNG")
        resolution = admin.post(path + "/resolution", data={"note": "Replaced the leaking pipe"},
                                files={"photo": ("repair.png", photo.getvalue(), "image/png")})
        assert resolution.status_code == 200, resolution.text
        proof_id = resolution.json()["resolution_photo_id"]
        assert citizen.get(path + "/evidence/" + proof_id).status_code == 200
        assert admin.post(path + "/feedback", json={"resolved": False}).status_code == 403
        assert citizen.post(path + "/feedback", json={"resolved": False}).json() == {"resolved": False}
        assert citizen.get(path).json()["feedback"]["resolved"] is False
        assert admin.post(path + "/reopen", json={"body": "Pipe still leaking"}).status_code == 403
        assert citizen.post(path + "/reopen", json={"body": "Pipe still leaking"}).json()["status"] == "Under review"
        assert citizen.post(path + "/reopen", json={"body": "Pipe still leaking"}).status_code == 409


def test_assignment_and_deadline_notifications_are_dispatched_once(monkeypatch):
    limits.clear()
    officer = {"email": "notice-officer@example.org", "password": "notification-staff-password"}
    supervisor = "notice-supervisor@example.org"
    delivered = []
    monkeypatch.setenv("TICKET_NOTIFICATIONS_ENABLED", "false")
    with TestClient(app) as admin:
        with SessionLocal() as db:
            for address in (officer["email"], supervisor):
                db.add(User(email=address, password_hash=hasher.hash(officer["password"]), role="admin"))
            db.commit()
        assert admin.post("/api/auth/admin/login", json=officer).status_code == 200
        monkeypatch.setenv("TICKET_NOTIFICATIONS_ENABLED", "true")
        monkeypatch.setenv("TICKET_SUPERVISOR_EMAIL", supervisor)
        monkeypatch.setattr(notifications, "channels", lambda: ["email", "sms"])
        monkeypatch.setattr(notifications, "mail_settings", lambda: ("brevo", "test", "no-reply@example.org"))
        monkeypatch.setattr(notifications, "deliver_email",
                            lambda _, to, subject, body: delivered.append(("email", to, subject, body)))
        monkeypatch.setattr(notifications, "send_sms",
                            lambda to, body: delivered.append(("sms", to, "", body)) or True)
        for acknowledge in (False, True):
            created = admin.post("/api/complaints", json=payload())
            assert created.status_code == 200
            ticket_id = created.json()["id"]
            path = f"/api/tickets/{ticket_id}"
            deadline = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
            report = {"ward": "10", "department": "Water", "officer_email": officer["email"],
                      "response_due_at": deadline}
            for _ in range(2):
                assert admin.post(path + "/assignment", json=report).status_code == 200
            previous = len(delivered)
            notifications.deliver_batch()
            notifications.deliver_batch()
            assert {message[0] for message in delivered[previous:]} == {"email", "sms"}
            assert len(delivered) - previous == 2
            assert all(message[1] == officer["email"] for message in delivered[previous:])
            assert all("school" not in message[3] and "01700001234" not in message[3]
                       for message in delivered[previous:])
            if acknowledge:
                assert admin.post(path + "/response").status_code == 200
            with SessionLocal() as db:
                past = datetime.now(timezone.utc) - timedelta(minutes=1)
                db.get(TicketAssignment, ticket_id).response_due_at = past
                notices = db.scalars(select(TicketNotice).where(
                    TicketNotice.complaint_id == ticket_id, TicketNotice.kind == "overdue")).all()
                assert len(notices) == 2
                for notice in notices:
                    notice.response_due_at = notice.send_after = past
                db.commit()
            previous = len(delivered)
            notifications.deliver_batch()
            notifications.deliver_batch()
            if acknowledge:
                assert len(delivered) == previous
            else:
                assert len(delivered) - previous == 2
                assert all(message[1] == supervisor for message in delivered[previous:])
                assert admin.get(path).json()["workflow"]["escalated_at"] is not None


def test_guest_uploads_are_committed_with_complaints_and_available_to_reviewers(monkeypatch):
    monkeypatch.setattr(evidence_match, "label_frame", lambda frame: "Water")
    limits.clear()
    staff = {"email": "evidence-review@example.org", "password": "test-evidence-review-password"}
    image = io.BytesIO()
    Image.new("RGB", (16, 16), "green").save(image, "PNG")
    clip = io.BytesIO()
    with av.open(clip, "w", format="mp4") as video:
        stream = video.add_stream("libx264", rate=12)
        stream.width = 48
        stream.height = 32
        stream.pix_fmt = "yuv420p"
        video.metadata["comment"] = "private fixture metadata"
        for _ in range(3):
            for packet in stream.encode(av.VideoFrame.from_image(Image.new("RGB", (48, 32), "green"))):
                video.mux(packet)
        for packet in stream.encode():
            video.mux(packet)

    endpoint = "/api/complaints/with-evidence"
    with TestClient(app) as guest, TestClient(app) as admin:
        before = guest.get("/api/public/summary").json()["total"]
        missing_phone = guest.post(endpoint, data={"complaint": json.dumps(payload(mobile=None))},
                                   files={"file": ("proof.png", image.getvalue(), "image/png")})
        assert missing_phone.status_code == 422
        invalid = guest.post(endpoint, data={"complaint": json.dumps(payload())},
                             files={"file": ("proof.mp4", b"\x00\x00\x00\x18ftypmp42", "video/mp4")})
        assert invalid.status_code == 422
        assert guest.get("/api/public/summary").json()["total"] == before
        with SessionLocal() as db:
            db.add(User(email=staff["email"], password_hash=hasher.hash(staff["password"]), role="admin"))
            db.commit()
        assert admin.post("/api/auth/admin/login", json=staff).status_code == 200

        for name, supplied, original, stored in (
            ("proof.png", "image/png", image.getvalue(), "image/jpeg"),
            ("proof.mp4", "video/mp4", clip.getvalue(), "video/mp4"),
        ):
            response = guest.post(endpoint, data={"complaint": json.dumps(payload())},
                                  files={"file": (name, original, supplied)})
            assert response.status_code == 200, response.text
            saved = response.json()
            path = "/api/tickets/" + saved["id"]
            proof = saved["evidence"]
            assert proof["content_type"] == stored
            assert guest.get(path + "/evidence/" + proof["id"]).status_code == 401
            tracked = guest.post("/api/track/" + saved["id"], json={"tracking_key": saved["tracking_key"]})
            assert tracked.json()["status"] == "Submitted"
            assert admin.get(path).json()["evidence"][0]["id"] == proof["id"]
            downloaded = admin.get(path + "/evidence/" + proof["id"])
            assert downloaded.headers["content-type"] == stored
            assert downloaded.headers["content-disposition"].startswith("attachment;")
            assert downloaded.headers["cache-control"] == "no-store"
            assert len(downloaded.content) == proof["size"]
            assert b"private fixture metadata" not in downloaded.content
        assert guest.get("/api/public/summary").json()["total"] == before + 2


@pytest.mark.parametrize(("label", "error_prefix"), [
    ("Waste", "Evidence appears to show Waste"),
    ("unrelated", "Evidence does not show"),
    (None, "Evidence does not clearly show"),
])
def test_mismatched_guest_evidence_does_not_create_complaint(monkeypatch, label, error_prefix):
    limits.clear()
    monkeypatch.setattr(evidence_match, "label_frame", lambda frame: label)
    image = io.BytesIO()
    Image.new("RGB", (48, 48), "red").save(image, "PNG")
    with TestClient(app) as client:
        before = client.get("/api/public/summary").json()["total"]
        response = client.post("/api/complaints/with-evidence",
                               data={"complaint": json.dumps(payload())},
                               files={"file": ("proof.png", image.getvalue(), "image/png")})
        assert response.status_code == 422
        assert response.json()["detail"].startswith(error_prefix)
        assert client.get("/api/public/summary").json()["total"] == before


def test_video_evidence_requires_multiple_matching_frames(monkeypatch):
    monkeypatch.setattr(evidence_match, "label_frame", lambda frame: frame)
    decide = evidence_match.evidence_decision
    assert decide(iter(["Road"]), "Road", minimum_frames=2) == "uncertain"
    assert decide(iter(["Road", "Waste", "Waste"]), "Road", minimum_frames=2) == "Waste"
    assert decide(iter(["Road", "Road", None]), "Road", minimum_frames=2) == "match"


def test_report_explains_category_description_mismatch():
    limits.clear()
    with TestClient(app) as client:
        response = client.post("/api/complaints", json=payload(category="Road"))
        assert response.status_code == 422
        assert "describe Water" in response.json()["detail"]


def test_guest_mobile_encryption_and_audited_contact_access(monkeypatch):
    limits.clear()
    staff = {"email": "contact-reviewer@example.org", "password": "test-contact-review-456"}
    with TestClient(app) as client:
        assert client.post("/api/complaints", json=payload(mobile=None)).status_code == 422
        assert client.post("/api/complaints", json=payload(mobile="01234")).status_code == 422
        created = client.post("/api/complaints", json=payload(mobile="+৮৮০ ১৭০০০০১২৩৪"))
        assert created.status_code == 200
        assert "01700001234" not in created.text and "assessment" not in created.json()["analysis"]
        item = created.json()
        path = "/api/tickets/" + item["id"]
        with SessionLocal() as db:
            sealed = db.get(ComplaintIntake, item["id"])
            assert b"+8801700001234" not in sealed.sealed_data and sealed.mobile_verified_at is None
            db.add(User(email=staff["email"], password_hash=hasher.hash(staff["password"]), role="admin"))
            db.commit()
        assert client.get(path).status_code == 401
        mobile_access = {"reason": "Review the contact details", "mobile_only": True}
        assert client.post(path + "/contact", json=mobile_access).status_code == 401
        assert client.post("/api/auth/admin/login", json=staff).status_code == 200
        assert client.get(path).json()["intake"] == {"mobile": "•••• 1234", "verified": False}
        assert client.get(path).json()["assessment"]["summary"]
        assert client.post(path + "/contact", json={"reason": "Review the contact details"}).status_code == 403
        mobile = client.post(path + "/contact", json=mobile_access)
        assert mobile.status_code == 200 and mobile.json() == {"mobile": "+8801700001234"}
        assert mobile.headers["cache-control"] == "no-store"
        monkeypatch.setattr(tickets, "contact_reviewers", {staff["email"]})
        contact = client.post(path + "/contact", json={"reason": "Review the contact details"})
        assert contact.json()["mobile"] == "+8801700001234"
        exported = client.get("/api/admin/complaints/export", params={"search": item["id"]})
        assert exported.status_code == 200 and item["id"] in exported.text and "•••• 1234" in exported.text
        assert "+8801700001234" not in exported.text and "source_ip" not in exported.text
        audit = client.get("/api/admin/audit").text
        assert "contact_access" in audit and "complaint_export" in audit and "+8801700001234" not in audit


def test_ticket_ownership_evidence_updates_and_legacy_password(monkeypatch):
    limits.clear()
    owner = {"email": "ticket-owner@example.org", "password": "পুরনো-পাসওয়ার্ড" * 7}
    other = {"email": "ticket-other@example.org", "password": "test-ticket-other-456"}
    staff = {"email": "ticket-admin@example.org", "password": "test-ticket-admin-456"}
    with TestClient(app) as client, TestClient(app) as outsider, TestClient(app) as reviewer:
        with SessionLocal() as db:
            db.add(User(email=owner["email"], password_hash=PasswordHasher().hash(owner["password"])))
            db.add(User(email=staff["email"], password_hash=hasher.hash(staff["password"]), role="admin"))
            db.commit()
        outbox = []
        verification_email(monkeypatch, outbox)
        pending = client.post("/api/auth/login", json=owner)
        assert pending.json()["verification_required"] is True
        assert client.get("/api/auth/me").status_code == 401
        assert confirm_email(client, pending.json(), outbox[-1][1]).status_code == 200
        assert client.post("/api/auth/login", json=owner).status_code == 200
        with SessionLocal() as db:
            account = db.scalar(select(User).where(User.email == owner["email"]))
            assert account.password_hash.startswith(hasher.prefix)
        assert client.post("/api/auth/logout").status_code == 200
        assert client.post("/api/auth/login", json=owner).status_code == 200
        created = client.post("/api/complaints", json=payload(title="Ticket with evidence", mobile=None))
        path = "/api/tickets/" + created.json()["id"]
        assert client.get(path).status_code == 200 and client.get(path).json()["estimate"] is None
        assert client.post(path + "/contact", json={"reason": "Review the contact details", "mobile_only": True}).status_code == 403
        assert client.post(path + "/evidence", files={"file": ("unsafe.svg", b"<svg/>")}).status_code == 422
        assert client.post(path + "/evidence", files={"file": ("large.png", b"x" * 2100000)}).status_code == 413
        raw = io.BytesIO()
        Image.new("RGB", (10, 10), "green").save(raw, format="PNG")
        monkeypatch.setattr(evidence_match, "label_frame", lambda frame: "Waste")
        mismatch = client.post(path + "/evidence", files={"file": ("evidence.png", raw.getvalue())})
        assert mismatch.status_code == 422 and "show Waste" in mismatch.json()["detail"]
        assert client.get(path).json()["evidence"] == []
        monkeypatch.setattr(evidence_match, "label_frame", lambda frame: "Water")
        uploaded = client.post(path + "/evidence", files={"file": ("evidence.png", raw.getvalue())})
        assert uploaded.status_code == 201
        evidence_url = path + "/evidence/" + uploaded.json()["id"]
        assert "attachment" in client.get(evidence_url).headers["Content-Disposition"]
        assert register_citizen(outsider, other).status_code == 200
        assert outsider.post("/api/auth/login", json=other).status_code == 200
        assert outsider.get(path).status_code == 404 and outsider.get(evidence_url).status_code == 404
        assert outsider.post(path + "/messages", json={"body": "Unauthorized reply"}).status_code == 404
        assert client.post(path + "/messages", json={"body": "The leak spread. Contact me@example.org."}).status_code == 201
        assert reviewer.post("/api/auth/admin/login", json=staff).status_code == 200
        assert reviewer.post(path + "/messages", json={"body": "An inspection is being arranged."}).status_code == 201
        assert reviewer.patch("/api/admin/complaints/" + created.json()["id"], json={
            "status": "In progress", "priority": "High", "note": "Inspection has been arranged.",
        }).status_code == 200
        ticket = client.get(path).json()
        assert [event["status"] for event in ticket["history"]] == ["Submitted", "In progress"]
        assert "me@example.org" not in str(ticket["messages"]) and "intake" not in ticket
        assert {item["kind"] for item in client.get("/api/auth/me/updates").json()} == {"reply", "In progress"}
        assert outsider.get("/api/auth/me/updates").json() == []


def test_local_resolution_estimate_uses_completed_tickets():
    with TestClient(app), SessionLocal() as db:
        start = datetime.now(timezone.utc) - timedelta(days=30)
        for index in range(20):
            item = Complaint(
                id=str(uuid.uuid4()), tracking_hash="0" * 64, title="Resolution example",
                text="Resolution example description", area="Dhaka", language="English",
                occurred_at=start, created_at=start, category="ETA-test", priority="Medium", score=35,
                status="Resolved", analysis={},
            )
            db.add(item)
            db.flush()
            db.add(TicketEvent(complaint_id=item.id, status="Resolved", created_at=start + timedelta(hours=index + 5)))
        db.commit()
        estimate = tickets.estimate_resolution(db, Complaint(category="ETA-test", created_at=start))
        assert estimate["sample_size"] == 20
        assert estimate["typical_min_hours"] <= estimate["median_hours"] <= estimate["typical_max_hours"]

def test_submission_and_private_tracking():
    limits.clear()
    with TestClient(app) as client:
        result = client.post('/api/complaints', json=payload())
        assert result.status_code == 200
        item = result.json()
        assert item['analysis']['confidence'] is None
        assert item['analysis']['requires_review'] is True
        assert client.post('/api/track/'+item['id'], json={'tracking_key': 'wrong'}).status_code == 404
        tracked = client.post('/api/track/'+item['id'], json={'tracking_key': item['tracking_key']})
        assert tracked.status_code == 200
        assert 'tracking_hash' not in tracked.json()

def test_admin_authorization_and_audit():
    limits.clear()
    with TestClient(app) as client:
        assert client.get('/api/admin/complaints').status_code == 401
        register_citizen(client, {'email':'citizen@example.org','password':'test-password-123'})
        assert client.post('/api/auth/login',json={'email':'citizen@example.org','password':'test-password-123'}).status_code == 200
        assert client.get('/api/admin/complaints').status_code == 403
        assert client.get('/api/admin/audit').status_code == 403
        with SessionLocal() as db:
            db.add(User(email='admin@example.org',password_hash=hasher.hash('test-admin-password'),role='admin'))
            db.commit()
        assert client.post('/api/auth/admin/login',json={'email':'admin@example.org','password':'test-admin-password'}).status_code == 200
        item=client.post('/api/complaints',json=payload()).json()
        response=client.patch('/api/admin/complaints/'+item['id'],json={'status':'In progress','priority':'High','note':'Verified the incident location with the service team.'})
        assert response.status_code == 200
        assert response.json()['analysis']['requires_review'] is False
        review_log = client.get('/api/admin/audit').json()
        assert any(entry['complaint_id'] == item['id'] for entry in review_log)

def test_public_summary_publishes_totals_and_hides_small_categories():
    limits.clear()
    with TestClient(app) as client:
        original = client.get('/api/public/summary').json()
        hidden = 'Dashboard-only test category'
        shown = 'Published test category'
        statuses = ['Submitted', 'Under review', 'In progress', 'Resolved', 'Resolved']
        with SessionLocal() as db:
            for category, status in [(hidden, 'Submitted'), *[(shown, status) for status in statuses]]:
                db.add(Complaint(
                    id=str(uuid.uuid4()), tracking_hash='0' * 64, title='Private complaint title',
                    text='Private complaint description', area='Private location', language='Bangla',
                    latitude=23.8, longitude=90.4, occurred_at=datetime.now(timezone.utc),
                    category=category, priority='Low', score=10, status=status, analysis={},
                ))
            db.commit()
        response = client.get('/api/public/summary')
        assert response.status_code == 200
        summary = response.json()
        assert set(summary) == {'total', 'resolved', 'in_progress', 'awaiting_action', 'categories'}
        assert summary['total'] == original['total'] + 6
        assert summary['resolved'] == original['resolved'] + 2
        assert summary['in_progress'] == original['in_progress'] + 1
        assert summary['awaiting_action'] == original['awaiting_action'] + 3
        categories = {item['name']: item['count'] for item in summary['categories']}
        assert categories[shown] == 5 and hidden not in categories
        assert 'Private complaint title' not in response.text and 'Private location' not in response.text
        assert client.get('/api/admin/complaints').status_code == 401

def test_validation_and_throttle():
    limits.clear()
    with TestClient(app) as client:
        assert client.post('/api/complaints',json=payload(text=' '*20)).status_code == 422
        assert client.post('/api/complaints',json=payload(text='x'*1001)).status_code == 422
        assert client.post('/api/complaints',json=payload(latitude=23.8)).status_code == 422
        assert client.post('/api/complaints',json=payload(occurred_at=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat())).status_code == 422
        for _ in range(5):
            assert client.post('/api/auth/login',json={'email':'bad@example.org','password':'incorrect-password'}).status_code == 401
        assert client.post('/api/auth/login',json={'email':'bad@example.org','password':'incorrect-password'}).status_code == 429

def test_profile_lists_only_signed_in_citizens_complaints():
    limits.clear()
    first = {'email': 'profile-one@example.org', 'password': 'profile-one-password'}
    second = {'email': 'profile-two@example.org', 'password': 'profile-two-password'}
    with TestClient(app) as client:
        assert client.get('/api/auth/me/complaints').status_code == 401
        assert client.post('/api/complaints', json=payload(title='Guest report')).status_code == 200
        assert register_citizen(client, first).status_code == 200
        assert client.post('/api/auth/login', json=first).status_code == 200
        assert client.get('/api/auth/me').json()['email'] == first['email']
        assert client.get('/api/auth/me/complaints').json() == []
        response = client.post('/api/complaints', json=payload(title='Owned report'))
        assert response.status_code == 200
        submitted = response.json()
        profile = client.get('/api/auth/me/complaints')
        assert profile.status_code == 200
        assert profile.headers['Cache-Control'] == 'no-store'
        assert profile.json() == [{
            'id': submitted['id'], 'title': submitted['title'], 'area': submitted['area'],
            'status': submitted['status'], 'created_at': datetime.fromisoformat(submitted['created_at']).isoformat(),
        }]
        assert client.post('/api/auth/logout').status_code == 200
        assert client.get('/api/auth/me/complaints').status_code == 401
        assert register_citizen(client, second).status_code == 200
        assert client.post('/api/auth/login', json=second).status_code == 200
        assert client.get('/api/auth/me/complaints').json() == []
        assert client.get('/api/admin/complaints').status_code == 403

def test_security_boundaries(tmp_path):
    limits.clear()
    with TestClient(app) as client:
        response=client.post('/api/complaints',json=payload(text='Water pipe broken. Contact owner@example.com.'))
        assert response.status_code==200
        assert 'owner@example.com' not in response.text
        item=response.json()
        track=client.post('/api/track/'+item['id'],json={'tracking_key':item['tracking_key']})
        assert set(track.json()) == {'id','title','category','priority','status','created_at'}
        assert track.headers['Cache-Control']=='no-store'
        assert client.post('/api/analyze',json=payload()).json().keys().isdisjoint({'duplicate_candidate_count','duplicates'})
        denied=client.post('/api/complaints',json=payload(),headers={'Origin':'https://elsewhere.invalid'})
        assert denied.status_code==403 and denied.headers['X-Frame-Options']=='DENY'
        assert client.post('/api/analyze',content=b' '*25000).status_code==413
        assert client.get('/api/health',headers={'Host':'elsewhere.invalid'}).status_code==400
        assert client.post('/api/auth/login',json={'email':'incorrect','password':'example-validation-marker'}).status_code==422
        response=client.post('/api/auth/login',json={'email':'bad','password':'example-validation-marker'})
        assert 'example-validation-marker' not in response.text
        register_citizen(client, {'email':'session@example.org','password':'session-pass-123'})
        logged=client.post('/api/auth/login',json={'email':'session@example.org','password':'session-pass-123'})
        assert logged.status_code==200 and 'token' not in logged.json()
        assert 'httponly' in logged.headers['Set-Cookie'].lower() and 'samesite=strict' in logged.headers['Set-Cookie'].lower()
        old=client.cookies.get('civicai_session')
        claims = jwt.decode(old, JWT_SECRET, algorithms=['HS256'], issuer=SESSION_ISSUER, audience=SESSION_AUDIENCE)
        assert claims['exp'] - claims['iat'] == 3600
        assert 'email' not in claims and 'role' not in claims
        assert client.get('/api/auth/me').status_code==200
        assert client.post('/api/auth/logout').status_code==200
        assert client.get('/api/auth/me',headers={'Cookie':'civicai_session='+old}).status_code==401

def test_multilingual_triage_preview_returns_explanation():
    limits.clear()
    reports = [
        ('Bangla', 'স্কুলের কাছে পাইপ ভেঙে পানি নেই'),
        ('English', 'No water near the school because the pipe broke'),
        ('Banglish', 'school er kache pani nai, pipe bhanga'),
    ]
    with TestClient(app) as client:
        for language, text in reports:
            response = client.post('/api/analyze', json=payload(language=language, text=text))
            assert response.status_code == 200
            result = response.json()
            assert set(result).issuperset({'category', 'priority', 'score', 'breakdown'})
            assert result['score'] == min(100, sum(step['points'] for step in result['breakdown']))
            assert result['requires_review'] is True
            assert 'tracking_key' not in result


def test_saved_recovery_code_is_single_use_and_revokes_sessions():
    limits.clear()
    account = {'email': 'backup-recovery@example.org', 'password': 'original-password-123'}
    new_password = 'replacement-password-456'
    with TestClient(app) as client:
        assert client.post('/api/auth/recovery/code', json={'password': account['password']}).status_code == 401
        assert register_citizen(client, account).status_code == 200
        assert client.post('/api/auth/login', json=account).status_code == 200
        old_session = client.cookies.get('civicai_session')
        assert client.post('/api/auth/recovery/code', json={'password': 'wrong-password-456'}).status_code == 401
        first = client.post('/api/auth/recovery/code', json={'password': account['password']}).json()['code']
        second = client.post('/api/auth/recovery/code', json={'password': account['password']}).json()['code']
        assert client.post('/api/auth/recovery/reset', json={'code': first, 'password': new_password}).status_code == 400
        assert client.post('/api/auth/recovery/reset', json={'code': second, 'password': new_password}).status_code == 200
        assert client.post('/api/auth/recovery/reset', json={'code': second, 'password': 'another-password-789'}).status_code == 400
        assert client.get('/api/auth/me', headers={'Cookie': 'civicai_session=' + old_session}).status_code == 401
        assert client.post('/api/auth/login', json=account).status_code == 401
        assert client.post('/api/auth/login', json={**account, 'password': new_password}).status_code == 200


@pytest.mark.parametrize('provider', ['resend', 'brevo'])
def test_email_recovery_has_generic_response_and_expires(monkeypatch, provider):
    limits.clear()
    delivered = []
    monkeypatch.setenv('RECOVERY_EMAIL_PROVIDER', provider)
    monkeypatch.setenv(f'{provider.upper()}_API_KEY', 'test-key')
    monkeypatch.setenv('RECOVERY_FROM_EMAIL', 'CivicAI Bangladesh <test@example.org>')

    def accept_email(url, *, headers, json, timeout):
        if provider == 'brevo':
            assert url == 'https://api.brevo.com/v3/smtp/email'
            assert headers == {'api-key': 'test-key'}
            assert json['sender'] == {'name': 'CivicAI Bangladesh', 'email': 'test@example.org'}
            recipient, text = json['to'][0]['email'], json['textContent']
        else:
            assert url == 'https://api.resend.com/emails'
            assert headers == {'Authorization': 'Bearer test-key'}
            assert json['from'] == 'CivicAI Bangladesh <test@example.org>'
            recipient, text = json['to'][0], json['text']
        code = text.splitlines()[0].rsplit(' ', 1)[-1]
        assert f'password reset code is {code}.' in text
        delivered.append((recipient, code))
        return httpx.Response(201, request=httpx.Request('POST', url))

    monkeypatch.setattr(recovery.httpx, 'post', accept_email)
    account = {'email': f'{provider}-recovery@example.org', 'password': 'mail-password-123'}
    with TestClient(app) as client:
        assert register_citizen(client, account).status_code == 200
        result = client.post('/api/auth/recovery/email', json={'email': account['email']})
        other = client.post('/api/auth/recovery/email', json={'email': 'unknown-email@example.org'})
        assert result.status_code == other.status_code == 202 and result.json() == other.json()
        assert len(delivered) == 1 and delivered[0][0] == account['email']
        code = delivered[0][1]
        assert len(code) == 6 and code.isdigit() and code not in result.text
        with SessionLocal() as db:
            user = db.scalar(select(User).where(User.email == account['email']))
            grant = db.get(EmailResetCode, user.id)
            assert grant.digest == recovery.email_code_digest(user.id, code) and grant.digest != code
            grant.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            grant.issued_at = datetime.now(timezone.utc) - timedelta(minutes=11)
            db.commit()
        confirm = '/api/auth/recovery/email/confirm'
        data = {'email': account['email'], 'code': code, 'password': 'changed-password-456'}
        assert client.post(confirm, json=data).status_code == 400
        assert client.post('/api/auth/recovery/email', json={'email': account['email']}).status_code == 202
        assert len(delivered) == 2
        data['code'] = delivered[1][1]
        assert client.post(confirm, json={**data, 'email': 'unknown-email@example.org'}).status_code == 400
        invalid_code = '000000' if data['code'] != '000000' else '999999'
        assert client.post(confirm, json={**data, 'code': invalid_code}).status_code == 400
        assert client.post(confirm, json=data).status_code == 200
        assert client.post(confirm, json=data).status_code == 400
        assert client.post('/api/auth/login', json={'email': data['email'], 'password': data['password']}).status_code == 200


def test_registration_stores_contact_and_suggestions_need_only_description():
    limits.clear()
    account = {'email': 'registered-details@example.org', 'password': 'valid-test-password'}
    with TestClient(app) as client:
        assert client.post('/api/auth/register', json=account).status_code == 422
        assert register_citizen(client, {**account, 'mobile': 'not-a-number'}).status_code == 422
        assert register_citizen(client, {**account, 'mobile': '01700001234'}).status_code == 200
        assert client.post('/api/auth/admin/login', json=account).status_code == 401
        assert client.post('/api/auth/login', json=account).status_code == 200
        assert client.get('/api/auth/me').json() == {
            'name': 'Test Citizen', 'mobile': '•••• 1234', 'email': account['email'], 'role': 'citizen',
        }
        with SessionLocal() as db:
            user_id = db.scalar(select(User.id).where(User.email == account['email']))
            contact = db.get(CitizenContact, user_id)
            assert b'+8801700001234' not in contact.sealed_mobile
        result = client.post('/api/analyze', json={'text': 'pani nai', 'language': 'Banglish'})
        assert result.status_code == 200 and result.json()['category'] == 'Water'


def test_first_admin_setup_requires_operator_code_and_allows_password_sign_in(monkeypatch, tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    limits.clear()
    owner = 'setup-owner@example.org'
    setup_code = 'a' * 43
    monkeypatch.setenv('CIVICAI_ADMIN_EMAIL', owner)
    monkeypatch.setenv('CIVICAI_ADMIN_SETUP_CODE', setup_code)
    monkeypatch.setenv('CIVICAI_ADMIN_SETUP_EXPIRES', (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat())
    engine = create_engine('sqlite:///' + str(tmp_path / 'admin-setup.db'))
    Base.metadata.create_all(engine)

    def isolated_db():
        with Session(engine) as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_db, isolated_db)
    try:
        with TestClient(app) as client:
            assert client.post('/api/auth/admin-setup/challenge', json={'code': 'b' * 43}).status_code == 400
            challenge = client.post('/api/auth/admin-setup/challenge', json={'code': setup_code})
            assert challenge.status_code == 200 and challenge.json() == {'email': owner}
            credentials = {'code': setup_code, 'password': 'unique-admin-password-123'}
            assert client.post('/api/auth/admin-setup/complete', json={**credentials, 'code': 'b' * 43}).status_code == 400
            assert client.post('/api/auth/admin-setup/complete', json={**credentials, 'password': 'too-short-123'}).status_code == 422
            assert client.post('/api/auth/admin-setup/complete', json=credentials).status_code == 200
            assert client.post('/api/auth/admin-setup/challenge', json={'code': setup_code}).status_code == 409
            assert client.post('/api/auth/admin-setup/complete', json=credentials).status_code == 409
            account = {'email': owner, 'password': credentials['password']}
            assert client.post('/api/auth/admin/login', json={**account, 'password': 'wrong-admin-password'}).status_code == 401
            assert client.post('/api/auth/login', json=account).status_code == 401
            login = client.post('/api/auth/admin/login', json=account)
            assert login.status_code == 200 and login.json()['role'] == 'admin'
            assert 'Max-Age=900' in login.headers['set-cookie']
            assert client.get('/api/admin/complaints').status_code == 200
            assert client.post('/api/auth/recovery/code', json={'password': account['password']}).status_code == 403
    finally:
        engine.dispose()

def test_admin_reset_expires_is_single_use_and_revokes_sessions(monkeypatch):
    limits.clear()
    account = {'email': 'reset-owner@example.org', 'password': 'old-admin-password-123'}
    with SessionLocal() as db:
        db.add(User(email=account['email'], role='admin', password_hash=hasher.hash(account['password'])))
        db.commit()
    now = datetime.now(timezone.utc)
    code = 'sample-operator-key-for-this-test-only-0001'
    body = {'code': code, 'password': 'new-admin-password-123'}
    monkeypatch.setenv('CIVICAI_ADMIN_EMAIL', account['email'])
    monkeypatch.setenv('CIVICAI_ADMIN_RESET_CODE', code)
    monkeypatch.setenv('CIVICAI_ADMIN_RESET_EXPIRES', (now - timedelta(minutes=1)).isoformat())
    path = '/api/auth/admin-reset'
    with TestClient(app) as client, TestClient(app) as second_session:
        assert client.get('/api/auth/recovery/options').json()['admin_reset'] is False
        assert client.post(path, json=body).status_code == 400
        monkeypatch.setenv('CIVICAI_ADMIN_RESET_EXPIRES', (now + timedelta(minutes=60)).isoformat())
        monkeypatch.setenv('CIVICAI_ADMIN_SETUP_CODE', code)
        assert client.get('/api/auth/recovery/options').json()['admin_reset'] is False
        monkeypatch.delenv('CIVICAI_ADMIN_SETUP_CODE')
        assert client.get('/api/auth/recovery/options').json()['admin_reset'] is True
        assert client.post(path, json={**body, 'code': 'x' * 43}).status_code == 400
        assert client.post(path, json={**body, 'password': 'too-short'}).status_code == 422
        assert second_session.post('/api/auth/admin/login', json=account).status_code == 200
        assert client.post(path, json=body).status_code == 200
        assert client.get('/api/auth/recovery/options').json()['admin_reset'] is False
        assert second_session.get('/api/auth/me').status_code == 401
        assert client.post(path, json=body).status_code == 400
        assert client.post('/api/auth/admin/login', json=account).status_code == 401
        assert client.post('/api/auth/admin/login', json={**account, 'password': body['password']}).status_code == 200


def test_previously_enrolled_admin_can_sign_in_with_existing_password():
    from backend.app.models import AdminMFA
    limits.clear()
    with TestClient(app) as client:
        with SessionLocal() as db:
            user=User(email='mfa@example.org',password_hash=hasher.hash('mfa-admin-pass'),role='admin')
            db.add(user)
            db.flush()
            db.add(AdminMFA(user_id=user.id,secret_encrypted='legacy enrollment record'))
            db.commit()
        args={'email':'mfa@example.org','password':'mfa-admin-pass'}
        assert client.post('/api/auth/admin/login',json=args).status_code==200
        assert client.get('/api/admin/complaints').status_code == 200
        assert client.post('/api/auth/logout').status_code==200
        assert client.get('/api/admin/complaints').status_code == 401


def test_unverified_ai_queue_and_audited_category_override():
    limits.clear()
    staff = {"email": "category-review@example.org", "password": "test-category-review-password"}
    with TestClient(app) as client:
        with SessionLocal() as db:
            db.add(User(email=staff["email"], password_hash=hasher.hash(staff["password"]), role="admin"))
            db.commit()
        created = client.post("/api/complaints", json=payload(title="Uncertainty override fixture")).json()
        query = "/api/admin/complaints?uncertain=true&search=Uncertainty%20override"
        assert client.post("/api/auth/admin/login", json=staff).status_code == 200
        assert [row["id"] for row in client.get(query).json()] == [created["id"]]
        reviewed = client.patch("/api/admin/complaints/" + created["id"], json={
            "status": "Under review", "priority": "High", "category": "Road", "note": "Verified a roadway obstruction",
        }).json()
        assert reviewed["category"] == "Road"
        assert reviewed["analysis"]["review_proposal"]["category"] == created["category"]
        assert reviewed["analysis"]["review_decision"] == {"category": "Road", "priority": "High"}
        assert client.get(query).json() == []


def test_pilot_hides_ai_and_reference_from_manual_reviewer(monkeypatch, tmp_path):
    limits.clear()
    a = {"email": "pilot-review-a@example.org", "password": "test-pilot-review-a-password"}
    b = {"email": "pilot-review-b@example.org", "password": "test-pilot-review-b-password"}
    supervisor = {"email": "pilot-supervisor@example.org", "password": "test-pilot-supervisor-password"}
    monkeypatch.setenv("CIVICAI_PILOT_DIR", str(tmp_path))
    monkeypatch.setenv("CIVICAI_PILOT_REVIEWER_A", a["email"])
    monkeypatch.setenv("CIVICAI_PILOT_REVIEWER_B", b["email"])
    (tmp_path / "cases.json").write_text(json.dumps({"cases": [{
        "id": "case-one", "text": "A pipe is broken", "language": "English",
        "arms": {"A": "manual", "B": "assisted"}, "suggestion": {"category": "Water", "priority": "High"},
    }]}), encoding="utf-8")
    (tmp_path / "references.csv").write_text(
        "case_id,gold_category,gold_priority,reviewer_a,reviewer_b,review_ref\n"
        "case-one,Water,High,Ground1,Ground2,checked\n", encoding="utf-8",
    )
    with TestClient(app) as client:
        with SessionLocal() as db:
            for staff in (a, b, supervisor):
                db.add(User(email=staff["email"], password_hash=hasher.hash(staff["password"]), role="admin"))
            db.commit()
        root = "/api/admin/pilot"
        assert client.get(root).status_code == 401
        for staff, assisted in ((a, False), (b, True)):
            assert client.post("/api/auth/admin/login", json=staff).status_code == 200
            decision = {"case_id": "case-one", "category": "Water", "priority": "High" if assisted else "Low"}
            assert client.post(root + "/decision", json=decision).status_code == 409
            case = client.post(root + "/start").json()["case"]
            assert ("suggestion" in case) == assisted and "gold_priority" not in case
            assert client.post(root + "/decision", json=decision).json() == {"completed": 1}
        assert client.post("/api/auth/admin/login", json=supervisor).status_code == 200
        assert client.post(root + "/start").status_code == 403
        summary = client.get(root).json()["results"]["all"]
        assert summary["manual"]["urgent_missed"] == 1
        assert summary["assisted"]["urgent_missed"] == 0

def test_verified_citizen_registration_and_mobile_login(monkeypatch):
    limits.clear()
    outbox = []
    verification_email(monkeypatch, outbox)
    email, mobile, password = "verify-login@example.org", "01800123456", "test-verify-login-password"
    details = {"email": email, "mobile": mobile, "password": password, "name": "Verification Test"}
    with TestClient(app) as client:
        for invalid in ("test..user@example.org", "test@-example.org", "test@example.c"):
            assert client.post("/api/auth/register", json={**details, "email": invalid}).status_code == 422
        assert outbox == []
        start = client.post("/api/auth/register", json=details)
        assert start.status_code == 200
        pending = start.json()
        _, code = outbox[-1]
        assert "code" not in pending and pending["verification_required"]
        with SessionLocal() as db:
            assert db.scalar(select(User.id).where(User.email == email)) is None
        assert client.post("/api/auth/login", json={"email": email, "password": password}).status_code == 401
        wrong = "111111" if code != "111111" else "222222"
        assert confirm_email(client, pending, wrong).status_code == 400
        assert confirm_email(client, {**pending, "challenge": "A" * 43}, code).status_code == 400
        assert confirm_email(client, pending, code).status_code == 200
        assert confirm_email(client, pending, code).status_code == 400
        assert client.get("/api/auth/me").status_code == 401
        assert client.post("/api/auth/login", json={"mobile": mobile, "password": "incorrect-password"}).status_code == 401
        assert client.post("/api/auth/login", json={"mobile": "+88" + mobile, "password": password}).json()["email"] == email
        assert client.post("/api/auth/logout").status_code == 200
        assert client.post("/api/auth/login", json={"email": email, "password": password}).json()["email"] == email


def test_verification_resend_replaces_challenge_and_existing_signup_does_not_claim_delivery(monkeypatch):
    limits.clear()
    outbox = []
    verification_email(monkeypatch, outbox)
    details = {"email": "resend-test@example.org", "mobile": "01800987231",
               "password": "test-resend-verification-password", "name": "Resend Test"}
    with TestClient(app) as client:
        first = client.post("/api/auth/register", json=details)
        assert first.status_code == 200
        pending = first.json()
        assert len(outbox) == 1
        body = {"email": pending["email"], "challenge": pending["challenge"]}
        path = "/api/auth/resend-verification"
        assert client.post(path, json={**body, "challenge": "A" * 43}).status_code == 410
        assert client.post(path, json=body).status_code == 429
        with SessionLocal() as db:
            grant = db.get(citizen_identity.CitizenEmailChallenge, pending["email"])
            grant.expires_at -= citizen_identity.RESEND_DELAY
            db.commit()
        second = client.post(path, json=body)
        assert second.status_code == 200
        assert second.json()["challenge"] != pending["challenge"]
        assert len(outbox) == 2
        assert confirm_email(client, pending, outbox[0][1]).status_code == 400
        assert confirm_email(client, second.json(), outbox[1][1]).status_code == 200
        conflict = client.post("/api/auth/register", json=details)
        assert conflict.status_code == 409
        assert "challenge" not in conflict.json()
        assert len(outbox) == 2


def test_unavailable_signup_mail_does_not_create_an_account(monkeypatch):
    limits.clear()
    monkeypatch.setattr(citizen_identity, "mail_settings", lambda: None)
    with TestClient(app) as client:
        response = client.post("/api/auth/register", json={
            "email": "mail-unavailable@example.org", "mobile": "01800987654",
            "password": "test-mail-outage-password", "name": "Mail Outage Test",
        })
        assert response.status_code == 503
        with SessionLocal() as db:
            assert db.scalar(select(User.id).where(User.email == "mail-unavailable@example.org")) is None


@pytest.mark.parametrize(("category", "description", "language"), [
    ("Road", "A large pothole has blocked traffic since yesterday", "English"),
    ("Road", "Amader elakar rasta bhenge geche", "Banglish"),
    ("Road", "road amer basar samne kharep ace", "Banglish"),
    ("Water", "স্কুলের পাশে দীর্ঘদিন ধরে জলাবদ্ধতা", "Bangla"),
    ("Water", "Mohollay pani ashe na tin din dhore", "Banglish"),
    ("Water", "kol khulle ekdom kichu ase na", "Banglish"),
    ("Waste", "There is uncollected rubbish outside the market", "English"),
    ("Waste", "বাজারের পাশে ডাস্টবিন উপচে পড়ছে", "Bangla"),
    ("Waste", "elakar dustbeen ta puura bhora", "Banglish"),
    ("Electricity", "Amader elakay bidyut nai tin din dhore", "Banglish"),
    ("Electricity", "Amader elakay current ashe na kal theke", "Banglish"),
    ("Electricity", "karent geche fojr theke", "Banglish"),
])
def test_only_supported_report_categories_are_accepted(category, description, language):
    limits.clear()
    with TestClient(app) as client:
        data = payload(category=category, text=description, language=language)
        suggestion = client.post("/api/analyze", json={"text": description, "language": language})
        assert suggestion.status_code == 200, suggestion.text
        assert suggestion.json()["category"] == category
        response = client.post("/api/complaints", json=data)
        assert response.status_code == 200
        assert response.json()["category"] == category


def test_out_of_scope_or_mismatched_reports_are_not_created():
    limits.clear()
    description = "My employer did not pay my salary last month"
    unrelated = payload(text=description)
    with TestClient(app) as client:
        before = client.get("/api/public/summary").json()["total"]
        rejected = (unrelated, {**unrelated, "category": "Road"}, payload(category="Gas"),
                    payload(category="Health", text="The government hospital has no ambulance service"))
        for index, candidate in enumerate(rejected):
            response = client.post("/api/complaints", json={**candidate, "mobile": f"0180012345{index}"})
            assert response.status_code == 422
            assert response.json()["detail"] == "Describe an issue in a supported complaint category"
        response = client.post("/api/complaints/with-evidence", data={"complaint": json.dumps(unrelated)},
                               files={"file": ("image.png", b"invalid image data", "image/png")})
        assert response.status_code == 422
        assert response.json()["detail"] == "Describe an issue in a supported complaint category"
        assert client.post("/api/analyze", json={"text": description}).status_code == 422
        assert client.get("/api/public/summary").json()["total"] == before


def test_scope_model_rejects_unrelated_or_wrongly_categorized_text():
    limits.clear()
    with TestClient(app) as client:
        for text, category in (
            ("amar basar samner laptop kharep ace", "Road"),
            ("amar basha te gas ashe na", "Water"),
            ("road amer basar samne kharep ace", "Electricity"),
        ):
            suggestion = client.post("/api/analyze", json={"text": text, "category": category, "language": "Banglish"})
            assert suggestion.status_code == 422


def test_guest_banglish_report_from_portal_without_optional_time():
    limits.clear()
    text = "basar samne restai moila pore ace"
    data = payload(title=text, text=text, category="Waste", language="Banglish")
    del data["occurred_at"]
    headers = {"Origin": "https://testserver", "Sec-Fetch-Site": "same-origin"}
    with TestClient(app, base_url="https://testserver") as client:
        blocked = client.post("/api/complaints", headers={**headers, "Origin": "null"}, json=data)
        assert blocked.status_code == 403
        before = datetime.now(timezone.utc)
        created = client.post("/api/complaints", headers=headers, json=data)
        assert created.status_code == 200, created.text
        report = created.json()
        assert report["category"] == "Waste"
        assert report["tracking_key"]
        occurred = datetime.fromisoformat(report["occurred_at"]).replace(tzinfo=timezone.utc)
        assert before <= occurred <= datetime.now(timezone.utc)
        future = {**data, "occurred_at": (before + timedelta(days=1)).isoformat()}
        for response in (
            client.post("/api/complaints", headers=headers, json=future),
            client.post("/api/complaints/with-evidence", headers=headers, data={"complaint": json.dumps(future)},
                        files={"file": ("image.png", b"unused", "image/png")}),
        ):
            assert response.status_code == 422
            assert response.json()["fields"][0]["field"].split(".")[-1] == "occurred_at"


def test_registration_returns_field_errors_without_echoing_input():
    invalid = {"name": "X", "mobile": "12345000123", "email": "missing-domain@example",
               "password": "secret-9"}
    with TestClient(app) as client:
        response = client.post("/api/auth/register", json=invalid)
    assert response.status_code == 422
    fields = response.json()["fields"]
    assert {item["field"] for item in fields} == {"body.name", "body.mobile", "body.email", "body.password"}
    assert all(set(item) == {"field", "type"} for item in fields)
    assert all(invalid[key] not in response.text for key in ("mobile", "email", "password"))
