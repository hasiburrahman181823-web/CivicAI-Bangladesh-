"""Public category and description validation regressions."""
import os
import tempfile
from pathlib import Path

os.environ["DATABASE_URL"] = "sqlite:///" + str(Path(tempfile.mkdtemp()) / "scope.db")
os.environ["ENVIRONMENT"] = "development"

import pytest
from fastapi.testclient import TestClient
from backend.app.main import app
from backend.app.security import limits
from backend.app.services.complaint_scope import public_category

@pytest.mark.parametrize("selected", [None, "Road", "Electricity"])
def test_exact_report_has_road_suggestion_and_action(selected):
    limits.clear()
    with TestClient(app) as client:
        result = client.post("/api/analyze", json={"text":"resta kharep hoi a ace", "category":selected, "language":"Banglish"})
        assert result.status_code == 200, result.text
        assert result.json()["category"] == "Road"
        assert result.json()["suggested_action"]["en"]
        assert result.json()["suggested_action"]["bn"]

@pytest.mark.parametrize("text,expected", [
    ("raasta kharab hoye ache","Road"),
    ("pani nai","Water"),
    ("basar samne moela pore ace","Waste"),
    ("bidut nai amader elakay","Electricity"),
])
def test_spelling_variants_and_suggestion_correction(text, expected):
    limits.clear()
    with TestClient(app) as client:
        result = client.post("/api/analyze", json={"text":text, "category":"Road", "language":"Banglish"})
        assert result.status_code == 200, result.text
        assert result.json()["category"] == expected

@pytest.mark.parametrize("category", ["Safety","Gas","Fire","Health","Food"])
def test_only_four_category_values_are_allowed(category):
    limits.clear()
    with TestClient(app) as client:
        result = client.post("/api/analyze", json={"text":"The road is broken", "category":category})
        assert result.status_code == 422
        assert "Choose Road, Water, Waste or Electricity" in result.json()["detail"]

@pytest.mark.parametrize("text", [
    "My employer did not pay my salary last month",
    "My laptop is broken and does not start",
    "The shop on the road did not pay my salary",
    "রাস্তার পাশের দোকান থেকে কেনা আমার ল্যাপটপ নষ্ট",
    "The market building is on fire and residents are trapped",
    "The gas pipe has a gas leak outside our school",
])
def test_unrelated_reports_are_not_accepted_by_selecting_road(text):
    limits.clear()
    with TestClient(app) as client:
        result = client.post("/api/analyze", json={"text":text, "category":"Road"})
        assert result.status_code == 422, result.text

def test_selected_category_must_match_for_submission(monkeypatch):
    limits.clear()
    monkeypatch.setattr("backend.app.main.in_dhaka_district", lambda *args: True)
    report = {"title":"Road condition report", "text":"resta kharep hoi a ace", "category":"Electricity",
              "language":"Banglish", "area":"Dhaka", "latitude":23.75, "longitude":90.4, "mobile":"01800123456"}
    with TestClient(app) as client:
        result = client.post("/api/complaints", json=report)
        assert result.status_code == 422, result.text
        assert "Complaint text appears to describe Road" in result.json()["detail"]
        result = client.post("/api/complaints", json={**report,"category":"Road"})
        assert result.status_code == 200, result.text
        assert result.json()["category"] == "Road"

def test_saved_drafts_and_public_form_cannot_expose_extra_categories():
    source = Path("frontend/src/citizen/CitizenPortal.jsx").read_text(encoding="utf-8")
    assert "['Safety','Gas','Fire'].map" not in source
    assert "issueCategories.includes(category) ? category : ''" in source
    assert "if (issueCategories.includes(analysis.category))" in source
