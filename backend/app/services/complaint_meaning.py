"""Remove explicit denials of a service problem before category matching.

Absence of a service ("no water") remains a complaint. Absence of a hazard
("no potholes") does not. Only the matched phrase is removed, so a separate
positive issue in the same report still counts.
"""
import re


STREET_LIGHT = re.compile(
    r"(?<!\w)(?:rasta(?:r|y|er)?|rastha(?:r)?|road(?:er)?|রাস্তা(?:র|য়|য়)?|সড়ক(?:ের)?|সড়ক(?:ের)?)\s+"
    r"(?:bati(?:ta|gula|gulo|r)?|batti(?:ta)?|light(?:ta|gulo|s)?|alo|বাতি(?:টা|গুলো|গুলি)?|আলো)(?!\w)", re.I)

# Service names and problem names are deliberately separate: no electricity or
# no garbage collection is a failure, whereas no outage or no garbage is not.
VOCABULARY = {
    "Road": (
        r"(?:roads?|streets?|footpaths?|pavements?|sidewalks?|rasta(?:r|y|e)?|রাস্তা(?:র|য়|য়|তে)?|সড়ক|সড়ক)",
        r"(?:potholes?|cracks?|road damage|road obstructions?|গর্ত|ফাটল|gorto|গর্তগুলো)",
        r"(?:broken|damaged|blocked|unsafe|খারাপ|ভাঙা|ভাঙ্গা|ভেঙে|ভেঙ্গে|kharap|bhanga)",
    ),
    "Water": (
        r"(?:water(?:\s+supply)?|drains?|drainage|pipes?|pani(?:r)?|পানি(?:র)?|ড্রেন|নর্দমা)",
        r"(?:waterlogging|water[ -]logging|flooding|water leaks?|blocked drains?|drainage problems?|জলাবদ্ধতা|জলাবদ্ধ|পানির লিক|পানি জমা)",
        r"(?:contaminated|dirty|blocked|leaking|দূষিত|নোংরা|বন্ধ)",
    ),
    "Waste": (
        r"(?:garbage(?:\s+collection)?|rubbish|trash|litter|waste(?:\s+collection)?|moyla(?:r)?|moila(?:r)?|ময়লা(?:র)?|ময়লা(?:র)?|আবর্জনা|বর্জ্য)",
        r"(?:(?:uncollected\s+)?(?:garbage|rubbish|trash|litter|waste)|illegal dumping|moyla|moila|ময়লা|ময়লা|আবর্জনা|বর্জ্য)",
        r"(?:overflowing|uncollected|নোংরা)",
    ),
    "Electricity": (
        r"(?:electricity|electrical service|power(?:\s+supply)?|street[ -]?lights?|bidyut|biddut|current|বিদ্যুৎ|বিদ্যুত|বাতি|স্ট্রিটলাইট|সড়কবাতি|সড়কবাতি)",
        r"(?:power (?:outages?|cuts?|failures?)|load[ -]?shedding|exposed (?:live )?wires?|electrical faults?|লোডশেডিং|বিদ্যুৎ বিভ্রাট|খোলা তার)",
        r"(?:broken|damaged|faulty|নষ্ট|খারাপ|nosto|kharap)",
    ),
}

ABSENT = r"(?:no(?:\s+(?:more|longer|any|visible))?|without(?:\s+any)?|not any|not a single|zero|(?:is|are|was|were) not(?:\s+any)?|isn't(?:\s+any)?|aren't(?:\s+any)?)"
BE = r"(?:(?:is|are|was|were|has been|have been)\s+)?"
HEALTHY = r"(?:fine|okay|ok|normal|good(?:\s+condition)?|working(?:\s+(?:properly|normally|fine))?|clean|open|unblocked|fixed|repaired|restored)"
PROBLEM = r"(?:problems?|issues?|faults?|সমস্যা|অসুবিধা|ত্রুটি|shomossha|shomosha|somossa|somossha)"
END_NEGATIVE = r"(?:নেই|নাই|নয়|নয়|না|হয়নি|হয়নি|nai|nei|noy|na)"
NOT_HEALTHY = r"(?!\s*(?:না|নয়|নয়|নেই|not\b|na\b|nai\b|nei\b))"


def _denials(service, issue, damaged):
    # A missing collection/supply is an active complaint, not absence of litter.
    collection = r"(?!\s+(?:collection|pickup|removal|supply|সংগ্রহ|অপসারণ)\b)"
    return [
        rf"(?<!\w){ABSENT}\s+(?:a\s+|the\s+)?{issue}(?!\w){collection}",
        rf"(?<!\w){issue}\s+(?:(?:is|are|was|were)\s+)?(?:absent|not present|not there|gone|cleared)(?!\w)",
        rf"(?<!\w){issue}\s+(?:কোনো\s+|আর\s+)?{END_NEGATIVE}(?!\w)",
        rf"(?<!\w){service}\s+(?:(?:condition|service)\s+)?(?:(?:here|there)\s+)?{BE}(?:(?:now|perfectly|completely)\s+)?{HEALTHY}(?!\w){NOT_HEALTHY}",
        rf"(?<!\w){service}\s+(?:works?|operates?)\s+(?:properly|normally|fine|well)(?!\w)",
        rf"(?<!\w){service}\s+(?:(?:is|are|was|were)\s+not|isn't|aren't|no longer)\s+{damaged}(?!\w)",
        rf"(?<!\w){service}\s+(?:is\s+|are\s+)?no longer\s+{damaged}(?!\w)",
        rf"(?<!\w){service}\s+(?:has|have)\s+no\s+{PROBLEM}(?!\w)",
        rf"(?<!\w){ABSENT}\s+{PROBLEM}\s+(?:with|on|in)\s+(?:the\s+)?{service}(?!\w)",
        rf"(?<!\w){ABSENT}\s+{service}\s+{PROBLEM}(?!\w)",
        rf"(?<!\w){ABSENT}\s+{service}\s+{BE}{damaged}(?!\w)",
        rf"(?<!\w){service}\s*(?:এর\s*|ের\s*|এ\s*|তে\s*|er\s+|e\s+|r\s+)?(?:কোনো\s+|কোন\s+|kono\s+)?{PROBLEM}\s+{END_NEGATIVE}(?!\w)",
        rf"(?<!\w){service}\s+(?:এখন\s+|ekhon\s+)?(?:ভালো|ভাল|ঠিকঠাক|ঠিক|পরিষ্কার|সচল|bhalo|valo|thik|porishkar|chalu)(?:\s+(?:আছে|ache|ase|ace))?(?!\w){NOT_HEALTHY}",
        rf"(?<!\w){service}\s+{damaged}\s+{END_NEGATIVE}(?!\w)",
        rf"\bnot (?:reporting|complaining about)\s+(?:(?:any|the|a)\s+)?(?:{issue}|{service})(?!\w)",
    ]


def _compile(pattern):
    # Bengali vowel marks are not Python regex \w characters. Treat the whole
    # Bengali block as word characters to avoid matching ভাল inside ভালো না.
    pattern = pattern.replace(r'(?<!\w)', r'(?<![\w\u0980-\u09ff])')
    pattern = pattern.replace(r'(?!\w)', r'(?![\w\u0980-\u09ff])')
    return re.compile(pattern, re.I)


DENIALS = {category: tuple(_compile(pattern) for pattern in _denials(*vocabulary))
           for category, vocabulary in VOCABULARY.items()}
CLAUSES = re.compile(r'[.!?;\n।,]+|\b(?:but|however|whereas|and|yet)\b|কিন্তু|তবে|অথচ|বরং|\b(?:kintu|tobe)\b', re.I)
FAILURE = {
    'Road': r'potholes?|cracks?|গর্ত|ফাটল',
    'Water': r'no water|without water|water(?: supply)? (?:has |is )?(?:stopped|off|unavailable)|পানি (?:নেই|নাই|আসে না)|pani (?:nai|nei|ashe na|ase na)',
    'Waste': r'garbage|rubbish|trash|litter|moyla|moila|ময়লা|ময়লা|আবর্জনা|বর্জ্য',
    'Electricity': r'no (?:electricity|power)|(?:বিদ্যুৎ|বিদ্যুত) (?:নেই|নাই)|(?:bidyut|biddut|current) (?:nai|nei)|(?:জ্বলে না|jole na)',
}


def _has_failure(category, text):
    service, issue, damaged = VOCABULARY[category]
    pattern = rf'(?:{issue})|(?:{FAILURE[category]})|(?:{damaged})\s+(?:{service})|(?:{service})\s+(?:(?:is|are|has|have)\s+)?(?:{damaged}|not working)'
    return _compile(pattern).search(text) is not None


def active_issue_text(text):
    """Return remaining evidence and categories whose explicit denials were seen."""
    denied = set()
    pieces = []
    for clause in CLAUSES.split(text):
        spans, local_denied = [], set()
        for category, patterns in DENIALS.items():
            for pattern in patterns:
                for match in pattern.finditer(clause):
                    if re.search(r"\b(?:no|without|none of|not any)\s+(?:(?:the|our)\s+)?$", clause[:match.start()]):
                        # "No streetlights are working" is loss of a service.
                        continue
                    spans.append(match.span())
                    local_denied.add(category)
        characters = list(clause)
        for start, end in spans:
            characters[start:end] = ' ' * (end - start)
        remaining = ''.join(characters)
        for category in local_denied:
            if not _has_failure(category, remaining):
                # E.g. "রাস্তায় গর্ত নেই" must not match Road again just
                # because the neutral word রাস্তায় survived the denial span.
                remaining = _compile(VOCABULARY[category][0]).sub(' ', remaining)
        denied.update(local_denied)
        pieces.append(remaining)
    return (' ; '.join(pieces) if denied else text), denied
