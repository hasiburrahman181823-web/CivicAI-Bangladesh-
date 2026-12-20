"""Meaning, short-description and streetlight regressions from citizen reports."""
import io
import json
import os
from pathlib import Path
import tempfile

os.environ['DATABASE_URL']='sqlite:///'+str(Path(tempfile.mkdtemp())/'meaning.db')
os.environ['ENVIRONMENT']='development'

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from backend.app.main import app
from backend.app.security import limits
from backend.app.services.complaint_scope import public_category
from backend.app.services.civic_triage import normalize_report


@pytest.mark.parametrize('text',[
    'There is no pothole here and the road is fine.',
    'There is no garbage on the street.',
    'No power outage in our area.',
    'There is no waterlogging.',
    'There are not any potholes here.',
    "There aren't any potholes here.",
    'The road is not broken.',
    'The road has no problems.',
    'The streetlights are working normally.',
    'Water supply is working properly.',
    'No garbage collection problem here.',
    'No potholes on the pavement.',
    'I am not reporting potholes. My employer did not pay my salary.',
    'রাস্তায় কোনো গর্ত নেই।',
    'রাস্তা ভালো আছে।',
    'রাস্তার কোনো সমস্যা নেই।',
    'ময়লা নেই।',
    'পানির কোনো সমস্যা নেই।',
    'বিদ্যুতের কোনো সমস্যা নেই।',
    'rasta kharap na',
    'rastar kono shomossha nai',
    'moyla nai',
    'pani r kono problem nai',
])
def test_reports_that_deny_the_problem_do_not_get_a_category(text):
    for candidate in (text,normalize_report(text)):
        for category in (None,'Road','Water','Waste','Electricity'):
            assert public_category(candidate,category) is None,(candidate,category)


@pytest.mark.parametrize('text,expected',[
    ('There is no garbage on the street, but the water supply has stopped.','Water'),
    ('There are no potholes and garbage is piling up.','Waste'),
    ('The streetlights are working normally but the road has potholes.','Road'),
    ('No waterlogging, but the water supply has stopped.','Water'),
    ('The road is fine but there is a power outage.','Electricity'),
    ('ময়লা নেই কিন্তু পানি নেই।','Water'),
    ('রাস্তা ভালো আছে কিন্তু বিদ্যুৎ নেই।','Electricity'),
    ('রাস্তায় গর্ত নেই কিন্তু ড্রেন বন্ধ।','Water'),
    ('moyla nai kintu pani nai','Water'),
    ('rasta kharap na kintu current nai','Electricity'),
    ('No potholes near the broken sidewalk.','Road'),
])
def test_denied_topic_does_not_hide_a_separate_active_problem(text,expected):
    assert public_category(text)==expected
    assert public_category(text,expected)==expected
    for other in {'Road','Water','Waste','Electricity'}-{expected}:
        assert public_category(text,other) is None


@pytest.mark.parametrize('text,expected',[
    ('resta kharep hoi a ace','Road'),
    ('pani nai','Water'),
    ('No water supply for three days.','Water'),
    ('No garbage collection for a week.','Waste'),
    ('There is no electricity.','Electricity'),
    ('No streetlights are working.','Electricity'),
    ('Garbage has not been collected.','Waste'),
    ('The road is not fine and has potholes.','Road'),
    ('রাস্তা ভালো না।','Road'),
    ('রাস্তা ভাঙা।','Road'),
    ('পানি নেই।','Water'),
    ('বিদ্যুৎ নেই।','Electricity'),
    ('rastar batita jole na','Electricity'),
    ('rastar bati jole na','Electricity'),
    ('রাস্তায় বাতি জ্বলে না।','Electricity'),
    ('রাস্তার বাতি নষ্ট।','Electricity'),
    ('streetlight is broken','Electricity'),
])
def test_missing_services_and_real_failures_still_have_the_right_category(text,expected):
    assert public_category(text)==expected,text
    assert public_category(text,expected)==expected,text


def complaint(text,category):
    return {'title':text[:120],'text':text,'category':category,'language':'Banglish',
            'area':'Dhaka','latitude':23.75,'longitude':90.4,'mobile':'01890123456'}


@pytest.mark.parametrize('photo',[False,True])
def test_denied_category_cannot_be_submitted_or_create_receipts(monkeypatch,photo):
    limits.clear()
    monkeypatch.setattr('backend.app.main.in_dhaka_district',lambda *args:True)
    text='There is no garbage on the street, but the water supply has stopped.'
    with TestClient(app) as client:
        before=client.get('/api/public/summary').json()['total']
        report=complaint(text,'Waste')
        if photo:
            data=io.BytesIO();Image.new('RGB',(24,24),'blue').save(data,'PNG')
            response=client.post('/api/complaints/with-evidence',data={'complaint':json.dumps(report)},files={'file':('test.png',data.getvalue(),'image/png')})
        else:
            response=client.post('/api/complaints',json=report)
        assert response.status_code==422,response.text
        assert 'appears to describe Water' in response.json()['detail']
        assert client.get('/api/public/summary').json()['total']==before


@pytest.mark.parametrize('text,category',[('pani nai','Water'),('rastar batita jole na','Electricity'),('resta kharep hoi a ace','Road')])
def test_suggestion_and_submission_accept_the_same_clear_reports(monkeypatch,text,category):
    limits.clear()
    monkeypatch.setattr('backend.app.main.in_dhaka_district',lambda *args:True)
    with TestClient(app) as client:
        suggestion=client.post('/api/analyze',json={'text':text,'category':'Road','language':'Banglish'})
        assert suggestion.status_code==200 and suggestion.json()['category']==category,suggestion.text
        accepted=client.post('/api/complaints',json=complaint(text,category))
        assert accepted.status_code==200 and accepted.json()['category']==category,accepted.text
        if category=='Electricity':
            wrong=client.post('/api/complaints',json=complaint(text,'Road'))
            assert wrong.status_code==422 and 'Electricity' in wrong.json()['detail']


@pytest.mark.parametrize('text',['abcd','    ','nai'])
def test_too_short_reports_are_rejected_consistently(text):
    limits.clear()
    with TestClient(app) as client:
        assert client.post('/api/analyze',json={'text':text}).status_code==422
        assert client.post('/api/complaints',json=complaint(text,'Water')).status_code==422


def test_model_fallback_cannot_resurrect_an_explicit_denial(monkeypatch):
    monkeypatch.setattr('backend.app.services.complaint_scope.classify_head',lambda *args,**kwargs:'Road')
    assert public_category('There is no pothole here and the road is fine.','Road') is None


@pytest.mark.parametrize('text,category',[
    ('There is no pothole here and the road is fine.','Road'),
    ('rasta kharap na','Road'),
    ('রাস্তার কোনো সমস্যা নেই।','Road'),
    ('পানির কোনো সমস্যা নেই।','Water'),
])
def test_denial_is_rejected_by_suggestion_and_submission(monkeypatch,text,category):
    limits.clear()
    monkeypatch.setattr('backend.app.main.in_dhaka_district',lambda *args:True)
    with TestClient(app) as client:
        assert client.post('/api/analyze',json={'text':text,'category':category,'language':'Banglish'}).status_code==422
        assert client.post('/api/complaints',json=complaint(text,category)).status_code==422
