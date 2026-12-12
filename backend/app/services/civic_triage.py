"""Civic intake decisions shared by preview, submission and department queues."""
import hashlib
import json
import os
import re
import unicodedata
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import select, text as sql

from ..ml.intake import assess, DIRECTED_ABUSE, PROMOTION
from ..models import Complaint, TicketAssignment, User
from .analysis import candidate_context
from .notifications import queue_assignment_notices

AUTHORITIES = {
    "Road": ("Municipal engineering", "পৌর প্রকৌশল বিভাগ"),
    "Waste": ("Municipal sanitation", "পৌর পরিচ্ছন্নতা বিভাগ"),
    "Water": ("Local water and drainage authority", "স্থানীয় পানি ও নিষ্কাশন কর্তৃপক্ষ"),
    "Electricity": ("Power distribution", "বিদ্যুৎ বিতরণ বিভাগ"),
    "Safety": ("Police liaison", "পুলিশ সমন্বয় বিভাগ"),
    "Gas": ("Gas distribution", "গ্যাস বিতরণ বিভাগ"),
    "Fire": ("Fire service liaison", "ফায়ার সার্ভিস সমন্বয় বিভাগ"),
}
EXTRA = {
    "Fire": r"building (?:is )?on fire|house (?:is )?on fire|fire broke out|fire (?:at|in) (?:a |the )?(?:house|building|school|market)|(?:building|house) is burning|building fire|আগুন লেগেছে|আগুন লাগছে|agun (?:legeche|lagse|lagche)",
    "Safety": r"\b(?:robbery|mugging|burglary|assault|stolen|chintai|dakati|churi)\b|ছিনতাই|ডাকাতি|চুরি|হামলা",
    "Gas": r"\bgas (?:leak\w*|smell|pipe|outage|nai)\b|গ্যাস(?:ের)?\s*(?:লিক|গন্ধ|পাইপ|নেই)",
}
DANGER = re.compile(r"\b(?:electrocut\w*|live wire|exposed (?:live )?wire|gas leak\w*|trapped|on fire|seriously injured|armed robbery)\b|আগুন লেগেছে|গ্যাস লিক|বিদ্যুৎস্পৃষ্ট|প্রাণহানির ঝুঁকি|সশস্ত্র ডাকাতি|agun lagse|khola tar",re.I)
NEGATED_DANGER = re.compile(r"\b(?:no|without) (?:signs? of |a |any )?(?:gas leaks?|live wires?|injuries|fire)\b|\b(?:no one|nobody) (?:is |was )?(?:trapped|injured)\b|গ্যাস লিক (?:হয়নি|হয়নি|নেই)|আগুন (?:লাগেনি|নেই)",re.I)
DIALECT = {"আমাগো":"আমাদের","আমগো":"আমাদের","আমাগের":"আমাদের","হইছে":"হয়েছে","হইসে":"হয়েছে",
           "হইতেছে":"হচ্ছে","পাইতেছি":"পাচ্ছি","আইতেছে":"আসছে","আসে নাই":"আসেনি","নাই":"নেই",
           "ভাইঙ্গা":"ভেঙে","ভাইঙা":"ভেঙে","রাইতে":"রাতে","যাইতেছে":"যাচ্ছে","আঁরার":"আমাদের"}
ROMAN = {"amago":"আমাদের","amader":"আমাদের","elakay":"এলাকায়","elakai":"এলাকায়","pani":"পানি",
         "nai":"নেই","nei":"নেই","rasta":"রাস্তা","rastay":"রাস্তায়","rastar":"রাস্তার","gorto":"গর্ত",
         "bhenge":"ভেঙে","bhanga":"ভাঙা","bhengese":"ভেঙেছে","hoise":"হয়েছে","hoiche":"হয়েছে",
         "ase":"আছে","ashe":"আসে","na":"না","moyla":"ময়লা","moila":"ময়লা","bidyut":"বিদ্যুৎ",
         "current":"বিদ্যুৎ","jome":"জমে","ache":"আছে","agun":"আগুন","lagse":"লেগেছে","chintai":"ছিনতাই"}
ECHO = re.compile(r"\b(?:he said|she said|they said|threatened|someone called|they called)\b|আমাকে|হুমকি দিয়েছে|হুমকি দিয়েছে",re.I)


def normalize_report(value):
    value = unicodedata.normalize("NFKC", value)
    value = re.sub(r"[A-Za-z]+", lambda m: ROMAN.get(m[0].lower(), m[0]), value)
    for word, standard in DIALECT.items():
        value = re.sub(r"(?<!\S)"+re.escape(word)+r"(?=\s|[।,.!?]|$)", standard, value)
    return " ".join(value.split())


def category_hint(value):
    return next((key for key, pattern in EXTRA.items() if re.search(pattern, value, re.I)), None)


def screen(value, analysis):
    flags = analysis["flags"]
    quoted = ECHO.search(value) or any(q in value for q in ('“','”','"','‘','’'))
    promotion = PROMOTION.search(value) or ("promotional_language" in flags and re.search(r"https?://|www\.", value))
    abusive = DIRECTED_ABUSE.search(value) or re.search(r"\b(?:fuck you|you fucking idiot)\b|তুই শুয়োর", value, re.I)
    if (promotion and not quoted) or ("automated_pattern" in flags and len(set(value.casefold().split())) <= 3):
        raise HTTPException(422, "Remove advertising or repeated spam before submitting")
    if abusive and not quoted:
        raise HTTPException(422, "Remove directed abuse and describe the incident")


def triage(value, result, title):
    normalized = normalize_report(value)
    risk = DANGER.search(NEGATED_DANGER.sub(' ', value)) or DANGER.search(NEGATED_DANGER.sub(' ', normalized))
    if not risk and category_hint(value) == 'Fire' and not NEGATED_DANGER.search(value):
        risk = re.search(EXTRA['Fire'], value, re.I)
    if risk:
        old = result["score"]
        result["score"] = max(old, 85)
        if result["score"] > old:
            result["breakdown"].append({"label":"Immediate danger reported", "points":result["score"]-old, "keywords":[risk[0]]})
    result["priority"] = "High" if result["score"] >= 55 else "Medium" if result["score"] >= 35 else "Low"
    review = assess(title, value, result["category"], result["priority"])
    screen(value, review)
    department = AUTHORITIES[result["category"]]
    review.update(department=dict(zip(("en","bn"),department)), emergency=bool(risk),
                  normalized_text=normalized, route=result["category"])
    result["assessment"] = review
    return result


def route_and_link(db, item):
    # Serialize competing root selections within one category in production.
    if db.get_bind().dialect.name == "postgresql":
        db.execute(sql("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key":"civic-cluster:"+item.category})
    db.add(item)
    db.flush()
    window = timedelta(hours=72)
    candidates = select(Complaint).where(
        Complaint.id != item.id, Complaint.category == item.category,
        Complaint.status != "Resolved", Complaint.duplicate_of.is_(None),
        Complaint.occurred_at.between(item.occurred_at-window, item.occurred_at+window))
    area = item.area.strip().casefold()
    usable_area = area not in {"unspecified","area not specified","area not provided","map location provided","এলাকা উল্লেখ করা হয়নি","এলাকা উল্লেখ করা হয়নি","অবস্থান উল্লেখ করা হয়নি","location not provided"} and len(area)>2
    if item.latitude is None:
        candidates = candidates.where(Complaint.area == item.area)
    else:
        candidates = candidates.where(Complaint.latitude.between(item.latitude-.004,item.latitude+.004),
                                      Complaint.longitude.between(item.longitude-.004,item.longitude+.004))
    words = set(normalize_report(item.text).casefold().split())
    if item.latitude is not None or usable_area:
        for other in db.scalars(candidates.order_by(Complaint.created_at,Complaint.id).limit(250)):
            if candidate_context(item,other) is None:
                continue
            other_words = set(normalize_report(other.text).casefold().split())
            if len(words) >= 4 and len(words & other_words)/len(words | other_words) >= .9:
                item.duplicate_of = other.id
                break
    try:
        officers = json.loads(os.getenv("CIVICAI_DEPARTMENT_OFFICERS","{}"))
    except ValueError:
        officers = {}
    email = officers.get(item.category) if isinstance(officers,dict) else None
    officer = db.scalar(select(User).where(User.role=="admin",User.email==email)) if isinstance(email,str) else None
    if officer:
        hours = 1 if item.analysis["assessment"]["emergency"] else {"High":4,"Medium":24,"Low":72}[item.priority]
        assignment = TicketAssignment(complaint_id=item.id, ward=item.area[:120],
            department=AUTHORITIES[item.category][0], officer_id=officer.id,
            response_due_at=datetime.now(timezone.utc)+timedelta(hours=hours))
        db.add(assignment)
        queue_assignment_notices(db, assignment)


def evidence_assessment(db, media, category):
    digest = hashlib.sha256(media[0]).hexdigest()
    previous = db.scalar(select(Complaint.id).where(
        Complaint.analysis["assessment"]["evidence"]["fingerprint"].as_string()==digest).limit(1))
    return {"fingerprint":digest, "previously_seen":previous is not None,
            "authenticity":"unverified", "category_match":"matched",
            "severity":"unassessed"}
