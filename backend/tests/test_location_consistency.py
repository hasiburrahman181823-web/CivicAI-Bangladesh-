import io
import json
import os
import tempfile
from pathlib import Path

os.environ['DATABASE_URL']='sqlite:///'+str(Path(tempfile.mkdtemp())/'location-tests.db')
os.environ['ENVIRONMENT']='development'

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image

from backend.app.main import app
from backend.app.security import limits
from backend.app.services.location_consistency import verify_description_location, MISMATCH, UNVERIFIED


@pytest.mark.parametrize('text',[
    'The road in Mirpur is broken', 'মিরপুরের রাস্তা ভেঙে গেছে',
    'mirpure rasta kharap', 'mirpur er rasta kharap', 'মিরপুরে গর্ত হয়েছে',
])
def test_same_named_area_matches_real_pin(text):
    verify_description_location(text,23.80,90.36)


@pytest.mark.parametrize('text',[
    'The road in Mirpur is broken', 'মিরপুরের রাস্তা খারাপ',
    'mirpurer rasta kharap', 'The road in Chattogram is broken',
])
def test_description_cannot_name_a_different_place(text):
    with pytest.raises(HTTPException) as error:
        verify_description_location(text,23.75,90.37)
    assert error.value.status_code==422 and error.value.detail==MISMATCH


def test_bangla_english_spelling_and_numbered_places():
    verify_description_location('ধানমণ্ডির রাস্তা খারাপ',23.75,90.37)
    verify_description_location('dhanmundi te rasta kharap',23.75,90.37)
    verify_description_location('মিরপুর ১০ এ রাস্তা খারাপ',23.81,90.36)
    verify_description_location('Mirpur-10 has potholes',23.81,90.36)
    with pytest.raises(HTTPException):
        verify_description_location('Mirpur 10 has potholes',23.80,90.35)


def test_named_road_is_not_mistaken_for_neighbourhood():
    verify_description_location('Mirpur Road is damaged',23.75,90.37)
    with pytest.raises(HTTPException):
        verify_description_location('Mirpur Road is damaged',23.80,90.36)


def test_no_specific_place_or_broad_dhaka_does_not_invent_a_conflict():
    verify_description_location('The road outside my house in Dhaka is broken',23.75,90.37)
    verify_description_location('resta kharep hoi a ace',23.75,90.37)
    verify_description_location('No water near the school for three days',23.75,90.37)


@pytest.mark.parametrize('text',[
    'norther university er samne rasta kharap',
    'The road near Northern University is broken',
    'nub er samne rasta kharap',
    'নর্দার্ন ইউনিভার্সিটির সামনে রাস্তা ভাঙা',
])
def test_northern_university_cannot_use_malibag_pin(text):
    with pytest.raises(HTTPException) as error:
        verify_description_location(text,23.75,90.42)
    assert error.value.detail==MISMATCH
    verify_description_location(text,23.84,90.41)


def test_unknown_numbered_place_requests_clarification():
    with pytest.raises(HTTPException) as error:
        verify_description_location('Mirpur 99 has potholes',23.80,90.36)
    assert error.value.detail==UNVERIFIED


def test_two_conflicting_places_cannot_be_hidden_behind_one_matching_name():
    with pytest.raises(HTTPException):
        verify_description_location('Mirpur and Dhanmondi roads are broken',23.80,90.36)


@pytest.mark.parametrize('photo',[False,True])
def test_mismatched_pin_is_rejected_before_complaint_or_email_is_created(monkeypatch,photo):
    limits.clear()
    monkeypatch.setattr('backend.app.main.in_dhaka_district',lambda *args:True)
    report={'title':'Road location report','text':'The road in Mirpur is broken', 'area':'Mirpur',
            'language':'English','category':'Road','latitude':23.75,'longitude':90.37,'mobile':'01890123456'}
    with TestClient(app) as client:
        total=client.get('/api/public/summary').json()['total']
        if photo:
            body=io.BytesIO();Image.new('RGB',(24,24),'blue').save(body,'PNG')
            result=client.post('/api/complaints/with-evidence',data={'complaint':json.dumps(report)},files={'file':('proof.png',body.getvalue(),'image/png')})
        else:
            result=client.post('/api/complaints',json=report)
        assert result.status_code==422 and result.json()['detail']==MISMATCH
        assert client.get('/api/public/summary').json()['total']==total


def test_matching_pin_is_accepted(monkeypatch):
    limits.clear()
    monkeypatch.setattr('backend.app.main.in_dhaka_district',lambda *args:True)
    with TestClient(app) as client:
        result=client.post('/api/complaints',json={'title':'Road location report','text':'The road in Mirpur is broken',
            'area':'Mirpur','language':'English','category':'Road','latitude':23.80,'longitude':90.36,'mobile':'01890123456'})
        assert result.status_code==200,result.text


def test_read_only_location_validation_reproduces_northern_university_case():
    limits.clear()
    with TestClient(app) as client:
        before=client.get('/api/public/summary').json()['total']
        bad=client.post('/api/location/validate',json={'text':'norther university er samne rasta kharap','latitude':23.75,'longitude':90.42})
        assert bad.status_code==422 and bad.json()['detail']==MISMATCH
        good=client.post('/api/location/validate',json={'text':'norther university er samne rasta kharap','latitude':23.84,'longitude':90.41})
        assert good.status_code==200 and good.json()['status']=='matched'
        assert client.get('/api/public/summary').json()['total']==before
