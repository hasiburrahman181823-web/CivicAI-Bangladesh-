"""Identify public-service issues accepted by the complaint intake."""
import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from ..ml.intake import classify_head, index_head
from .complaint_meaning import STREET_LIGHT, active_issue_text

# These terms describe accepted public services.
PUBLIC_ISSUE_TERMS = {
    "Road": (
        r"\b(?:potholes?|traffic|footpaths?|pavement|sidewalks?|"
        r"(?:damaged|broken|blocked|unsafe) (?:main )?roads?|"
        r"road (?:damage|is blocked|is broken|closure|obstruction)|"
        r"rasta (?:bhang[a-z]*|bh[eai]nge|bondho|kharap)|rastay gorto)\b"
        r"|রাস্তা|রাস্তায়|সড়ক|সড়ক|ফুটপাত|যানজট|গর্ত"
    ),
    "Water": (
        r"\b(?:no water|water[ -]?logging|water supply|drainage|drains?|sewage|"
        r"water pipe|pipe (?:broke|broken|leak[a-z]*)|"
        r"pani (?:nai|nei|a(?:sh|s)e\s*na|shomossha)|jol[a-z]*boddho[a-z]*)\b"
        r"|পানি|পানির|জলাবদ্ধ|নিকাশ|ড্রেন|নর্দমা|পয়ঃ|পয়ঃ"
    ),
    "Waste": (
        r"\b(?:garbage|rubbish|trash|litter|waste (?:pile|collection|dumping|pickup)|"
        r"illegal dumping|uncollected waste|dust[ -]?bins?|moylar?|moilar?|aborjona)\b"
        r"|বর্জ্য|আবর্জনা|ময়লা|ময়লা|পরিচ্ছন্ন|ডাস্টবিন"
    ),
    "Electricity": (
        r"\b(?:electricity|electrical|power (?:outage|cut|line|failure)|street[ -]?lights?|"
        r"exposed wir(?:e|ing)|load[ -]?shedding|bidyut|biddut|current (?:nai|nei|a(?:sh|s)e\s*na))\b"
        r"|বিদ্যুৎ|বিদ্যুত|লোডশেডিং|সড়কবাতি|সড়কবাতি|বৈদ্যুতিক|কারেন্ট"
    ),
}
UNSUPPORTED_CATEGORY = "Describe an issue in a supported complaint category"


@lru_cache(maxsize=1)
def scope_model():
    path = Path(__file__).resolve().parents[1] / "ml" / "complaint_scope_model.json"
    return index_head(json.loads(path.read_text(encoding="utf-8")))


BANGLISH_ALIASES = {
    "resta": "rasta", "rastaa": "rasta", "rastha": "rasta", "raasta": "rasta",
    "kharep": "kharap", "kharab": "kharap", "khrp": "kharap",
    "vanga": "bhanga", "venghe": "bhenge",
    "moila": "moyla", "moela": "moyla", "moyela": "moyla",
    "bidhut": "bidyut", "biddut": "bidyut", "bidut": "bidyut",
}
PRIVATE_ISSUE = re.compile(
    r"\b(?:unpaid salary|(?:employer|shop|company).{0,60}(?:did not|didn't|does not|won't).{0,20}pay|"
    r"(?:my|amar) (?:laptop|computer|phone).{0,40}(?:broken|kharap|nosto|not start))\b"
    r"|(?:আমার|কেনা).{0,35}(?:ল্যাপটপ|কম্পিউটার|মোবাইল).{0,20}(?:নষ্ট|খারাপ)"
    r"|(?:বেতন|beton).{0,25}(?:দেয়নি|দেয়নি|পাইনি|dei nai)", re.I)
PUBLIC_FAILURE = re.compile(
    r"\b(?:potholes?|(?:broken|damaged|blocked) (?:road|pavement|footpath)|"
    r"road (?:is broken|is damaged|damage)|rasta (?:kharap|bhanga|bhenge)|"
    r"no water|pani (?:nai|nei)|garbage|rubbish|power outage|exposed wire)\b"
    r"|রাস্তা.{0,15}(?:ভাঙা|ভেঙে|খারাপ)|গর্ত|পানি নেই|ময়লা|ময়লা|বিদ্যুৎ নেই", re.I)


OUTSIDE_SERVICE_ISSUE = re.compile(
    r"\b(?:building (?:is )?on fire|house (?:is )?on fire|fire broke out|building fire|"
    r"gas (?:leak[a-z]*|pipe|supply)|robbery|mugging|burglary|stolen|chintai|dakati)\b"
    r"|অগ্নিকাণ্ড|আগুন (?:লেগেছে|লাগছে)|গ্যাস.{0,15}(?:লিক|পাইপ|সরবরাহ)|ছিনতাই|ডাকাতি", re.I)


def normalize_public_text(text):
    normalized = unicodedata.normalize("NFKC", text).casefold().replace('’', "'")
    normalized = re.sub(r"[a-z]+", lambda match: BANGLISH_ALIASES.get(match[0], match[0]), normalized)
    return STREET_LIGHT.sub('streetlight', normalized)


def public_category(text, selected=None, suggestion=None):
    normalized, denied = active_issue_text(normalize_public_text(text))
    if (PRIVATE_ISSUE.search(normalized) or OUTSIDE_SERVICE_ISSUE.search(normalized)) and not PUBLIC_FAILURE.search(normalized):
        return None
    matches = {category: len(set(re.findall(pattern, normalized)))
               for category, pattern in PUBLIC_ISSUE_TERMS.items()}
    if selected is not None and selected not in matches:
        return None
    if not any(matches.values()):
        # The fallback model must not resurrect a problem that was explicitly
        # denied. A remaining, explicitly described issue still matches above.
        if denied:
            return None
        prediction = classify_head(normalized, scope_model(), minimum_confidence=.75)
        return prediction if prediction in matches and selected in (None, prediction) else None
    if selected is not None:
        return selected if matches[selected] else None
    if matches.get(suggestion, 0):
        return suggestion
    return max(matches, key=matches.get)
