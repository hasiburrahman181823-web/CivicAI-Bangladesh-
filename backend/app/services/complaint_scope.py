"""Identify public-service issues accepted by the complaint intake."""
import re
import unicodedata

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
        r"illegal dumping|uncollected waste|dust[ -]?bins?|moyla|moila|aborjona)\b"
        r"|বর্জ্য|আবর্জনা|ময়লা|ময়লা|পরিচ্ছন্ন|ডাস্টবিন"
    ),
    "Electricity": (
        r"\b(?:electricity|electrical|power (?:outage|cut|line|failure)|street[ -]?lights?|"
        r"exposed wir(?:e|ing)|load[ -]?shedding|bidyut|biddut|current (?:nai|nei|a(?:sh|s)e\s*na))\b"
        r"|বিদ্যুৎ|বিদ্যুত|লোডশেডিং|সড়কবাতি|সড়কবাতি|বৈদ্যুতিক|কারেন্ট"
    ),
}
UNSUPPORTED_CATEGORY = "Describe an issue in a supported complaint category"


def public_category(text, selected=None, suggestion=None):
    normalized = unicodedata.normalize("NFKC", text).casefold()
    matches = {category: len(set(re.findall(pattern, normalized)))
               for category, pattern in PUBLIC_ISSUE_TERMS.items()}
    if selected is not None:
        return selected if matches.get(selected, 0) else None
    if matches.get(suggestion, 0):
        return suggestion
    category = max(matches, key=matches.get)
    return category if matches[category] else None
