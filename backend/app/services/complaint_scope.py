"""Identify public-service issues accepted by the complaint intake."""
import re
import unicodedata

# These terms describe accepted public services.
PUBLIC_ISSUE_TERMS = {
    "Road": r"\b(?:potholes?|traffic|footpaths?|pavement|sidewalks?|(?:damaged|broken|blocked|unsafe) (?:main )?roads?|road (?:damage|is blocked|is broken|closure|obstruction)|rasta (?:bhanga|bhang[a-z]*|bondho|kharap)|rastay gorto)\b|রাস্তা|রাস্তায়|সড়ক|সড়ক|ফুটপাত|যানজট|গর্ত",
    "Water": r"\b(?:no water|waterlogging|water supply|drainage|drains?|sewage|water pipe|pipe (?:broke|broken|leak[a-z]*)|pani (?:nai|nei|ashena|shomossha)|jol[a-z]*boddho[a-z]*)\b|পানি|পানির|জলাবদ্ধ|নিকাশ|ড্রেন|পয়ঃ|পয়ঃ",
    "Waste": r"\b(?:garbage|rubbish|trash|litter|waste (?:pile|collection|dumping|pickup)|illegal dumping|uncollected waste|moyla|moila|aborjona)\b|বর্জ্য|আবর্জনা|ময়লা|ময়লা|পরিচ্ছন্ন",
    "Electricity": r"\b(?:electricity|electrical|power (?:outage|cut|line|failure)|street[ -]?lights?|exposed wir(?:e|ing)|load[ -]?shedding|bidyut|biddut|current (?:nai|nei))\b|বিদ্যুৎ|বিদ্যুত|লোডশেডিং|সড়কবাতি|সড়কবাতি|বৈদ্যুতিক|কারেন্ট",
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
