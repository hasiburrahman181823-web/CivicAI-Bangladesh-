"""Receipt delivery uses the verified owner's email and starts without a polling delay."""
import asyncio
import io
import os
import re
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ['DATABASE_URL'] = 'sqlite:///' + str(Path(tempfile.mkdtemp()) / 'receipt-api.db')
os.environ['ENVIRONMENT'] = 'development'

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from backend.app.db import Base, SessionLocal
from backend.app.main import app
from backend.app.models import CitizenReceiptNotice, Complaint, User, VerifiedCitizenIdentity
from backend.app.routers import citizen_identity
from backend.app.security import limits
from backend.app.services import notifications


@pytest.fixture
def receipt_store(tmp_path, monkeypatch):
    engine = create_engine('sqlite:///' + str(tmp_path / 'receipts.db'))
    Base.metadata.create_all(engine)
    store = sessionmaker(bind=engine)
    monkeypatch.setattr(notifications, 'SessionLocal', store)
    monkeypatch.setattr(notifications, 'mail_settings', lambda: ('test', 'unused', 'sender@example.com'))
    with store() as db:
        person = User(email='receipt-owner@gmail.com', password_hash='unused', role='citizen')
        db.add(person); db.flush()
        db.add(VerifiedCitizenIdentity(user_id=person.id))
        item = Complaint(id=str(uuid.uuid4()), owner_id=person.id, tracking_hash='0' * 64,
                         title='Water supply problem', text='No water near the school', area='Dhaka',
                         language='English', occurred_at=datetime.now(timezone.utc), category='Water',
                         priority='Medium', score=40, analysis={})
        db.add(item); db.flush()
        db.add(CitizenReceiptNotice(complaint_id=item.id)); db.commit()
        ticket = item.id
    yield store, ticket
    engine.dispose()


def test_receipt_contains_private_owner_tracking_link_and_is_not_sent_twice(receipt_store, monkeypatch):
    store, ticket = receipt_store
    outbox = []
    monkeypatch.setattr(notifications, 'deliver_email', lambda *args: outbox.append(args))
    notifications.deliver_citizen_receipts()
    notifications.deliver_citizen_receipts()
    assert len(outbox) == 1
    _, email, subject, message = outbox[0]
    assert email == 'receipt-owner@gmail.com'
    assert ticket in message and f'/#track?ticket={ticket}' in message
    assert 'Sign in to your registered account' in message
    assert 'tracking_key=' not in message
    with store() as db:
        notice = db.get(CitizenReceiptNotice, ticket)
        assert notice.state == 'accepted' and notice.attempts == 1


def test_connection_failure_keeps_receipt_for_retry(receipt_store, monkeypatch):
    store, ticket = receipt_store
    def unavailable(*args):
        raise httpx.ConnectError('offline test')
    monkeypatch.setattr(notifications, 'deliver_email', unavailable)
    notifications.deliver_citizen_receipts()
    with store() as db:
        notice = db.get(CitizenReceiptNotice, ticket)
        assert notice.state == 'pending' and notice.attempts == 1
        assert notice.send_after.replace(tzinfo=timezone.utc) > datetime.now(timezone.utc)


def test_uncertain_delivery_is_not_automatically_sent_again(receipt_store, monkeypatch):
    store, ticket = receipt_store
    with store() as db:
        notice = db.get(CitizenReceiptNotice, ticket)
        notice.state = 'processing'
        notice.send_after = datetime.now(timezone.utc) - timedelta(minutes=6)
        db.commit()
    monkeypatch.setattr(notifications, 'deliver_email', lambda *args: pytest.fail('Do not duplicate an uncertain send'))
    notifications.deliver_citizen_receipts()
    with store() as db:
        assert db.get(CitizenReceiptNotice, ticket).state == 'unknown'


def test_committed_receipt_wakes_worker_from_request_thread(monkeypatch):
    async def scenario():
        loop = asyncio.get_running_loop()
        first, next_batch = asyncio.Event(), asyncio.Event()
        calls = []
        def deliver():
            calls.append(1)
            loop.call_soon_threadsafe((first if len(calls) == 1 else next_batch).set)
        monkeypatch.setattr(notifications, 'enabled', lambda: False)
        monkeypatch.setattr(notifications, 'deliver_citizen_receipts', deliver)
        task = asyncio.create_task(notifications.run_notifications())
        try:
            await asyncio.wait_for(first.wait(), timeout=2)
            await asyncio.to_thread(notifications.notify_receipt_queued)
            await asyncio.wait_for(next_batch.wait(), timeout=2)
            assert len(calls) >= 2
        finally:
            await notifications.stop_notifications(task)
        assert notifications._notification_wakeup is None
    asyncio.run(scenario())


@pytest.mark.parametrize('with_photo', [False, True])
def test_verified_submission_commits_receipt_before_immediate_wakeup(monkeypatch, with_photo):
    limits.clear()
    monkeypatch.setattr(notifications, 'mail_settings', lambda: None)
    monkeypatch.setattr('backend.app.main.in_dhaka_district', lambda *args: True)
    monkeypatch.setattr(citizen_identity, 'mail_settings', lambda: ('test', 'unused', 'sender@example.com'))
    codes = []
    monkeypatch.setattr(citizen_identity, 'deliver_email', lambda _, email, subject, body: codes.append(re.search(r'\b[0-9]{6}\b', body)[0]))
    email = f'receipt-{uuid.uuid4().hex[:12]}@gmail.com'
    woken = []
    def wake():
        with SessionLocal() as db:
            user_id = db.scalar(select(User.id).where(User.email == email))
            ids = list(db.scalars(select(CitizenReceiptNotice.complaint_id).join(Complaint).where(Complaint.owner_id == user_id)))
            assert ids, 'The receipt must be durable before waking the worker'
            woken.extend(ids)
    monkeypatch.setattr('backend.app.main.notify_receipt_queued', wake)
    with TestClient(app) as client:
        mobile = '017' + str(uuid.uuid4().int % 100000000).zfill(8)
        pending = client.post('/api/auth/register', json={'name':'Receipt Test', 'email':email, 'mobile':mobile, 'password':'test-receipt-password'})
        assert pending.status_code == 200, pending.text
        verified = client.post('/api/auth/verify-email', json={**{k:pending.json()[k] for k in ('email','challenge')}, 'code':codes[-1]})
        assert verified.status_code == 200, verified.text
        logged_in = client.post('/api/auth/login', json={'email':email, 'password':'test-receipt-password'})
        assert logged_in.status_code == 200, logged_in.text
        report = {'title':'Water supply problem', 'text':'No water near the school for three days', 'area':'Dhaka',
                  'language':'English', 'category':'Water', 'latitude':23.75, 'longitude':90.4}
        if with_photo:
            import json
            monkeypatch.setattr('backend.app.ml.evidence_match.label_frame', lambda frame: 'Water')
            monkeypatch.setattr('backend.app.services.evidence.extent', lambda *args: 'uncertain')
            photo = io.BytesIO(); Image.new('RGB', (24,24), 'blue').save(photo, 'PNG')
            response = client.post('/api/complaints/with-evidence', data={'complaint':json.dumps(report)},
                                   files={'file':('proof.png', photo.getvalue(), 'image/png')})
        else:
            response = client.post('/api/complaints', json=report)
        assert response.status_code == 200, response.text
        assert woken == [response.json()['id']]


def test_guest_submission_does_not_email_an_unverified_address(monkeypatch):
    limits.clear()
    monkeypatch.setattr(notifications, 'mail_settings', lambda: None)
    monkeypatch.setattr('backend.app.main.in_dhaka_district', lambda *args: True)
    monkeypatch.setattr('backend.app.main.notify_receipt_queued', lambda: pytest.fail('A guest has no verified receipt recipient'))
    with TestClient(app) as client:
        response = client.post('/api/complaints', json={
            'title':'Water supply problem', 'text':'No water near the school for three days',
            'area':'Dhaka', 'language':'English', 'category':'Water',
            'latitude':23.75, 'longitude':90.4, 'mobile':'01890123456'})
        assert response.status_code == 200, response.text
        with SessionLocal() as db:
            assert db.get(CitizenReceiptNotice, response.json()['id']) is None
