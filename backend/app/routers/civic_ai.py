import json
import os
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from ..db import get_db
from ..models import Complaint, TicketAssignment
from ..security import throttle
from ..services.civic_triage import AUTHORITIES
from ..services.standard_bangla import standardize
from .operations import staff
from .tickets import utc

router = APIRouter(prefix="/api")


class Translation(BaseModel):
    text: str = Field(min_length=2, max_length=1000)
    language: Literal["Bangla","Banglish","English"]


@router.post("/language/standard-bangla")
def translate(body: Translation, request: Request):
    throttle(request,"standard-bangla",6)
    return {"text":standardize(body.text,body.language),"review_required":True}


@router.get("/admin/civic-intelligence")
def dashboard(request: Request, db=Depends(get_db)):
    user = staff(request,db)
    throttle(request,"civic-intelligence",30,identity=str(user.id))
    now = datetime.now(timezone.utc)
    start = now-timedelta(days=28)
    by_area = defaultdict(lambda:[0,0,0,0])
    departments = {}
    query = select(Complaint,TicketAssignment).outerjoin(TicketAssignment).where(Complaint.created_at>=start)
    for item, assignment in db.execute(query.execution_options(yield_per=200)):
        assessment = (item.analysis or {}).get("assessment") or {}
        dep = assignment.department if assignment else AUTHORITIES.get(item.category,(item.category,))[0]
        d = departments.setdefault(dep, {"count":0,"resolved":0,"responses":[],"sentiment":Counter()})
        d["count"] += 1
        d["resolved"] += int(item.status=="Resolved")
        d["sentiment"][assessment.get("sentiment","unassessed")] += 1
        if assignment and assignment.responded_at:
            d["responses"].append(max(0,(utc(assignment.responded_at)-utc(item.created_at)).total_seconds()/3600))
        age = (now-utc(item.created_at)).days
        if item.duplicate_of or not 0<=age<28:
            continue
        area = assignment.ward if assignment else item.area
        if item.latitude is not None and item.longitude is not None and not assignment:
            area = f"{item.latitude:.2f}, {item.longitude:.2f}"
        if area.casefold() not in {"area not provided","map location provided","এলাকা উল্লেখ করা হয়নি","এলাকা উল্লেখ করা হয়নি"}:
            by_area[area][age//7] += 1
    hotspots = [{"area":area,"last_7_days":a,"previous_7_days":b,
                 "next_7_days":round((4*a+3*b+2*c+d)/10,1)}
                for area,(a,b,c,d) in by_area.items() if a+b+c+d>=3]
    ordered = sorted(hotspots,key=lambda h:(-h["next_7_days"],h["area"]))[:20]
    for d in departments.values():
        times = d.pop("responses")
        d["response_hours"] = round(median(times),1) if times else None
        d["response_sample"] = len(times)
    open_items = select(Complaint).where(Complaint.status!="Resolved",
        Complaint.analysis["assessment"]["emergency"].as_boolean().is_(True)).order_by(Complaint.created_at.desc()).limit(30)
    alerts = [{"id":c.id,"category":c.category,"area":c.area,"summary":c.analysis["assessment"]["summary"]}
              for c in db.scalars(open_items)]
    queue = []
    for c, assignment in db.execute(select(Complaint,TicketAssignment).outerjoin(TicketAssignment).where(
            Complaint.status!="Resolved", Complaint.duplicate_of.is_(None)).order_by(Complaint.score.desc(), Complaint.created_at).limit(150)):
        info = (c.analysis or {}).get("assessment") or {}
        queue.append({"id":c.id,"department":assignment.department if assignment else AUTHORITIES.get(c.category,(c.category,))[0],
                      "priority":c.priority,"summary":info.get("summary",c.title)})
    return {"queue":queue,"departments":departments,"hotspots":ordered,"alerts":alerts,
            "llm_configured":bool(os.getenv("OPENAI_API_KEY") and os.getenv("CIVICAI_LLM_MODEL"))}


@router.post("/admin/civic-intelligence/{ticket_id}/review")
def deeper_review(ticket_id: str, request: Request, db=Depends(get_db)):
    user = staff(request,db)
    throttle(request,"llm-review",3,identity=str(user.id))
    item = db.get(Complaint,ticket_id,with_for_update=True)
    if not item: raise HTTPException(404,"Ticket not found")
    key, model = os.getenv("OPENAI_API_KEY"), os.getenv("CIVICAI_LLM_MODEL")
    if not key or not model: raise HTTPException(503,"Staff LLM review is not configured")
    if item.category not in AUTHORITIES: raise HTTPException(422,"Review the category first")
    review = (item.analysis or {}).get("assessment") or {}
    # Only enumerated model signals may leave this server.
    signals = {"category":item.category, "urgency":item.priority if item.priority in ("Low","Medium","High","Critical") else "unknown",
               "score":int(item.score), "emergency":bool(review.get("emergency")),
               "duplicate":bool(item.duplicate_of),"image_match":(review.get("evidence") or {}).get("category_match")=="matched"}
    cached = review.get("llm_review") or {}
    if cached.get("signals")==signals and cached.get("model")==model:
        return cached
    try:
        response = httpx.post("https://api.openai.com/v1/chat/completions", timeout=15,
            headers={"Authorization":"Bearer "+key},
            json={"model":model,"store":False,"max_completion_tokens":350,
                  "messages":[{"role":"system","content":"As a civic review assistant, give two concise review questions in Bangla and English based only on these aggregate case signals. Do not invent facts or claim anyone has been notified."},
                              {"role":"user","content":json.dumps(signals)}]})
        response.raise_for_status()
        note = response.json()["choices"][0]["message"]["content"]
        if not isinstance(note,str) or not note.strip(): raise ValueError()
    except (httpx.HTTPError,KeyError,IndexError,TypeError,ValueError):
        raise HTTPException(503,"Deep review temporarily unavailable")
    entry = {"signals":signals,"model":model,"note":note[:1800]}
    item.analysis = {**item.analysis, "assessment":{**review,"llm_review":entry}}
    db.commit()
    return entry
