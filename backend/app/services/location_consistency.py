"""Validate named places against the actual pin using the server's offline map."""
import math
import re
import unicodedata
from contextlib import closing

from fastapi import HTTPException

from ..routers import location


MISMATCH = "Description location does not match the selected map pin. Correct the description or select the matching place on the map."
UNVERIFIED = "The named location in the description could not be verified. Use the place name shown on the map and select its pin."
AREA_ALIASES = (
    ('mirpur', 'মিরপুর'), ('dhanmondi', 'dhanmundi', 'ধানমন্ডি', 'ধানমণ্ডি'),
    ('gulshan', 'গুলশান'), ('banani', 'বানানী', 'বনানী', 'বনানী'),
    ('uttara', 'uttora', 'উত্তরা'), ('mohammadpur', 'mohammodpur', 'মোহাম্মদপুর'),
    ('mohakhali', 'mahakhali', 'মহাখালী'), ('badda', 'বাড্ডা'),
    ('rampura', 'রামপুরা'), ('khilgaon', 'খিলগাঁও', 'খিলগাও'),
    ('malibag', 'malibagh', 'মালিবাগ'),
    ('tejgaon', 'তেজগাঁও'), ('shahbag', 'shahbagh', 'শাহবাগ'),
    ('jatrabari', 'যাত্রাবাড়ী', 'যাত্রাবাড়ী'), ('demra', 'ডেমরা'),
    ('savar', 'সাভার'), ('keraniganj', 'কেরানীগঞ্জ'),
    ('dohar', 'দোহার'), ('nawabganj', 'নবাবগঞ্জ'),
    ('chattogram', 'chittagong', 'চট্টগ্রাম'), ('sylhet', 'সিলেট'),
    ('rajshahi', 'রাজশাহী'), ('khulna', 'খুলনা'),
    ('barishal', 'barisal', 'বরিশাল'), ('rangpur', 'রংপুর'),
)
BROAD = {'dhaka', 'dacca', 'ঢাকা', 'bangladesh', 'বাংলাদেশ', 'dhaka division'}
INSTITUTION_ALIASES = ('নর্দার্ন ইউনিভার্সিটি', 'নর্দান ইউনিভার্সিটি', 'নর্থার্ন ইউনিভার্সিটি', 'নর্দার্ন বিশ্ববিদ্যালয়')
MARKERS = {'university','college','school','hospital','clinic','market','station','mosque','bank',
           'বিশ্ববিদ্যালয়','বিশ্ববিদ্যালয়','ইউনিভার্সিটি','কলেজ','স্কুল','হাসপাতাল','বাজার','স্টেশন','মসজিদ','ব্যাংক'}
CONNECTORS = {'of','and','for','the','অফ'}
GENERIC = {'the','a','an','my','our','local','public','government','near','outside','beside','in','at','on',
           'is','are','has','have','there','broken','damaged','unsafe','danger','no','water','waste','road','roads',
           'day','days','three','two','week','weeks','hours','since','last','every','building','street','students','children',
           'rasta','kharap','kharep','pani','nai','er','e','samne','ashe','ace','hoi','here',
           'আমার','আমাদের','সরকারি','সামনে','পাশে','কাছে','পানি','রাস্তা','রাস্তার','খারাপ','বন্ধ','ভেঙে','ময়লা','আবর্জনা'}


def normalized(value):
    value = unicodedata.normalize('NFKD', value).casefold()
    # Strip Latin accents, retaining Bengali vowel marks.
    value = ''.join(c for c in value if not '\u0300' <= c <= '\u036f')
    value = unicodedata.normalize('NFC', value)
    value = value.translate(str.maketrans('০১২৩৪৫৬৭৮৯', '0123456789'))
    value = ' '.join(re.sub(r'[-_,।]', ' ', value).split())
    value = re.sub(r'\bnorth(?:ern|er|en)\s*univer(?:sity|city)\b', 'northern university', value)
    value = re.sub(r'\bnub\b', 'northern university', value)
    value = re.sub(r'\bnorther\b', 'northern', value)
    value = re.sub(r'\b(?:univercity|univeristy)\b', 'university', value)
    for alias in INSTITUTION_ALIASES:
        value = value.replace(unicodedata.normalize('NFC', alias), 'northern university')
    return value


def distance(lat, lon, row):
    dy = math.radians(row['lat'] - lat)
    dx = math.radians(row['lon'] - lon)
    a = math.sin(dy/2)**2 + math.cos(math.radians(lat))*math.cos(math.radians(row['lat']))*math.sin(dx/2)**2
    return 6371000 * 2 * math.asin(min(1, math.sqrt(a)))


def gazetteer(value):
    # Reuse the same read-only map as search/reverse; never geocode complaint text externally.
    with closing(location.connect()) as db:
        trusted = {normalized(alias) for group in AREA_ALIASES for alias in group}
        wanted = set()
        for word in re.findall(r'[a-z0-9\u0980-\u09ff]+', value):
            if word in BROAD|MARKERS|GENERIC|CONNECTORS:
                continue
            wanted.add(word)
            wanted.add(re.sub(r'[0-9]+$', '', word))
            for suffix in ('er', 'te', 'e', 'r', '\u09c7\u09b0', '\u09a4\u09c7', '\u098f', '\u09c7', '\u09b0'):
                if word.endswith(suffix):
                    wanted.add(word[:-len(suffix)])
        # Resolve spelling aliases before querying, including Banglish suffixes.
        for group in AREA_ALIASES:
            if any(normalized(alias) in wanted for alias in group):
                wanted.update(normalized(alias) for alias in group)
        wanted = {word for word in wanted if len(word)>=3 and word not in BROAD|GENERIC|MARKERS}
        rows = []
        if wanted:
            expression = ' OR '.join('"'+word.replace('"','""')+'"' for word in sorted(wanted))
            slots = ','.join('?' for _ in trusted)
            # FTS narrows the map to names actually present in this description.
            # Do not construct a country-wide dictionary/regex on each cold boot.
            query = f"SELECT p.*,n.terms FROM names n JOIN place p ON p.id=n.rowid WHERE names MATCH ? AND (p.kind='locality' OR (p.kind='landmark' AND (lower(p.name) IN ({slots}) OR lower(p.en) IN ({slots}) OR p.bn IN ({slots}))))"
            rows = [dict(row) for row in db.execute(query, (expression, *trusted, *trusted, *trusted))]
    aliases = {}
    for row in rows:
        context = {normalized(s) for s in (row['context'] or '').split(',')}
        values = [row['name'], row['en'], row['bn'], *(row['terms'] or '').split(',')]
        for value in values:
            key = normalized(value or '')
            if key in BROAD|MARKERS|GENERIC|{'bazar','bazaar','para','town','city','গ্রাম','পাড়া','পাড়া'} or key in context or len(key) < 4 or not any(c.isalpha() for c in key):
                continue
            aliases.setdefault(key, {})[row['id']] = row
    for group in AREA_ALIASES:
        linked = {}
        for alias in group:
            linked.update(aliases.get(normalized(alias), {}))
        if linked:
            for alias in group:
                aliases.setdefault(normalized(alias), {}).update(linked)
    suffix = r'(?:er|e|te|r|এর|ের|তে|ে|র)?'
    pattern = re.compile(r'(?<!\w)(?P<place>' + '|'.join(re.escape(k) for k in sorted(aliases, key=len, reverse=True)) + ')' + suffix + r'(?=$|\W|[0-9])') if aliases else re.compile(r'(?!)')
    return aliases, pattern


def specific_places(db, alias, number=None, road=False):
    # Exact named roads and numbered sectors need their own mapped anchors.
    variants = next((group for group in AREA_ALIASES if alias in map(normalized, group)), (alias,))
    found = {}
    for variant in variants:
        words = [variant, 'road' if road else str(number)]
        if any('\u0980' <= c <= '\u09ff' for c in variant):
            words[1] = 'রোড' if road else str(number).translate(str.maketrans('0123456789', '০১২৩৪৫৬৭৮৯'))
        expression = ' AND '.join('"'+w.replace('"','""')+'"' for w in words)
        for row in db.execute("SELECT p.* FROM names JOIN place p ON p.id=names.rowid WHERE names MATCH ? LIMIT 100", (expression,)):
            variants_in_name = ' '.join(normalized(row[k] or '') for k in ('name','en','bn'))
            base = re.escape(normalized(variant))
            if road:
                exact = re.search(r'(?<!\w)'+base+r'\s+(?:road|rd|রোড)(?!\w)', variants_in_name)
            else:
                exact = re.search(r'(?<!\w)'+base+r'\s*(?:(?:section|sector|সেকশন|সেক্টর)\s*)?'+str(number)+r'(?![0-9])', variants_in_name)
            if exact:
                found[row['id']] = dict(row)
    return list(found.values())


def named_institutions(db, value):
    tokens = list(re.finditer(r'[a-z0-9\u0980-\u09ff]+', value))
    results, lookups = [], 0
    for index, marker in enumerate(tokens):
        root = re.sub(r'(?:ের|এর|তে|ে|র)$', '', marker[0]) if marker[0] not in MARKERS else marker[0]
        if root not in MARKERS:
            continue
        candidates = []
        for start in range(max(0,index-4),index+1):
            for end in range(index+1,min(len(tokens),index+4)+1):
                if start==index and (end-index<3 or tokens[index+1][0] not in CONNECTORS):
                    continue
                words = [t[0] if i != index else root for i,t in enumerate(tokens[start:end],start)]
                if len(words)<2 or words[0] in GENERIC or words[-1] in GENERIC:
                    continue
                if any(w in GENERIC and w not in CONNECTORS for w in words):
                    continue
                if not any(w not in MARKERS|CONNECTORS and len(w)>=3 for w in words):
                    continue
                candidates.append((start,end,words))
        if not candidates:
            continue  # Generic "near the school" names no particular institution.
        found = None
        for start,end,words in sorted(candidates,key=lambda item:len(item[2]),reverse=True):
            queries = [words]
            if words == ['northern','university']:
                queries += [alias.split() for alias in INSTITUTION_ALIASES]
            hits = {}
            for query in queries:
                lookups += 1
                if lookups>60:
                    raise HTTPException(422, UNVERIFIED)
                expression = ' AND '.join('"'+w.replace('"','""')+'"' for w in query)
                for row in db.execute("SELECT p.* FROM names JOIN place p ON p.id=names.rowid WHERE names MATCH ? AND p.kind IN ('landmark','address') LIMIT 100",(expression,)):
                    searchable = ' '.join(normalized(row[k] or '') for k in ('name','en','bn'))
                    name_words = re.findall(r'[a-z0-9\u0980-\u09ff]+',searchable)
                    if all(w in name_words for w in words):
                        hits[row['id']]=dict(row)
            if hits:
                found=(tokens[start].start(),tokens[end-1].end(),list(hits.values()))
                break
        if found is None:
            raise HTTPException(422, UNVERIFIED)
        if not any(first<=marker.start()<last for first,last,_ in results):
            results.append(found)
    return results


def verify_description_location(text, latitude, longitude):
    value = normalized(text)
    aliases, pattern = gazetteer(value)
    with closing(location.connect()) as db:
        institutions = named_institutions(db,value)
        for _,_,rows in institutions:
            if not any(distance(latitude,longitude,row)<=500 for row in rows):
                raise HTTPException(422,MISMATCH)
        mentions = [m for m in pattern.finditer(value) if not any(start<=m.start()<end for start,end,_ in institutions)]
        for mention in mentions:
            alias = mention['place']
            following = value[mention.end():]
            road = re.match(r'\s+(?:road|rd|রোড)(?!\w)', following)
            sector = re.match(r'\s*(?:(?:section|sector|সেকশন|সেক্টর)\s*)?([0-9]{1,2})(?![0-9])', following)
            rows = list(aliases[alias].values())
            radius = 4000 if alias in {'mirpur','মিরপুর','uttara','uttora','উত্তরা'} else 2000
            if road or sector:
                rows = specific_places(db, alias, number=int(sector[1]) if sector else None, road=bool(road))
                radius = 250 if road else 800
                if not rows:
                    raise HTTPException(422, UNVERIFIED)
            matched = False
            for row in rows:
                if road and row['kind'] == 'street':
                    dy = radius / 111320
                    dx = dy / math.cos(math.radians(latitude))
                    points = db.execute('SELECT south AS lat, west AS lon FROM nearby WHERE place_id=? AND south BETWEEN ? AND ? AND west BETWEEN ? AND ?',
                        (row['id'],latitude-dy,latitude+dy,longitude-dx,longitude+dx))
                    if any(distance(latitude, longitude, point) <= radius for point in points):
                        matched = True; break
                elif distance(latitude, longitude, row) <= radius:
                    matched = True; break
            if not matched:
                raise HTTPException(422, MISMATCH)
    return len(mentions) + len(institutions)
