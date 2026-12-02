import math
from datetime import timezone

from ..ml.predict import predict_text, predict_forecast
import re

CATEGORIES = {
    'Water': ['water', 'পানি', 'pani', 'pipe', 'পাইপ', 'পানির'],
    'Electricity': ['electric', 'বিদ্যুৎ', 'bidyut', 'current', 'কারেন্ট', 'wire'],
    'Road': ['road', 'রাস্তা', 'rasta', 'pothole', 'সড়ক', 'গর্ত'],
    'Waste': ['waste', 'garbage', 'বর্জ্য', 'ময়লা', 'moyla', 'drain', 'নর্দমা'],
    'Health': ['health', 'hospital', 'হাসপাতাল', 'স্বাস্থ্য', 'clinic', 'ambulance'],
    'Gas': ['gas', 'গ্যাস'],
    'Safety': ['crime', 'আগুন', 'fire', 'বিপদ', 'চুরি', 'danger', 'accident'],
}

def analyze(text, category_model=None, language="English", occurred_at=None):
    normalized = text.lower()
    matches = {category: [word for word in words if word in normalized] for category, words in CATEGORIES.items()}
    category = max(matches, key=lambda key: len(matches[key]))
    if not matches[category]:
        category = 'Other'
    prediction = predict_text(category_model, text, language) if category_model else None
    if prediction:
        category_label = prediction["category"]["label"]
        # Preserve categories outside the training label set when explicit cues exist.
        if category not in {"Gas", "Safety"}:
            category = category_label
        else:
            prediction["category"]["policy_override"] = category
    severity = prediction["severity"]["label"] if prediction else None
    severity_confidence = prediction["severity"]["confidence"] if prediction else None
    trusted_severity = severity if severity_confidence is not None and severity_confidence >= .70 else None
    base = {"Low": 20, "Medium": 35, "High": 55}.get(trusted_severity, 20)
    evidence = []
    score = base
    for name, words, points in [
        ('Immediate safety cue', ['fire', 'আগুন', 'exposed wire', 'gas leak', 'গ্যাস লিক', 'injured'], 45),
        ('Essential service disruption', ['no water', 'পানি নেই', 'pani nai', 'power outage', 'বিদ্যুৎ নেই'], 20),
        ('Sensitive facility mentioned', ['school', 'hospital', 'স্কুল', 'হাসপাতাল'], 10),
        ('Extended disruption mentioned', ['days', 'দিন', 'din dhore', 'week'], 10),
    ]:
        found = [word for word in words if word in normalized]
        if found:
            score += points
            evidence.append({'label': name, 'points': points, 'keywords': found})
    score = min(score, 100)
    forecast = predict_forecast(category, occurred_at) if occurred_at else None
    category_confidence = prediction["category"]["confidence"] if prediction and not prediction["category"].get("policy_override") else None
    low_confidence = category_confidence is None or category_confidence < .70
    low_confidence = low_confidence or trusted_severity is None
    priority = 'Critical' if score >= 75 else 'High' if score >= 55 else 'Medium' if score >= 35 else 'Low'
    return {
        "category": category, "severity": severity, "priority": priority, "score": score,
        "confidence": category_confidence, "low_confidence": low_confidence,
        "method": "Trained severity plus policy adjustments" if trusted_severity else "Transparent keyword and policy rules",
        "requires_review": True, "keywords": matches.get(category, []),
        "breakdown": [{"label": f"Trained severity: {trusted_severity}" if trusted_severity else "Base review score",
                       "points": base, "keywords": prediction["severity"]["features"] if trusted_severity else []}] + evidence,
        "models": prediction, "forecast": forecast,
        "limitations": "Suggested priority requires human confirmation. Confidence describes text classification, not priority or incident verification.",
    }


def haversine(a, b):
    lat1, lat2 = math.radians(a.latitude), math.radians(b.latitude)
    dlat = lat2 - lat1
    dlon = math.radians(b.longitude - a.longitude)
    return 6371000 * 2 * math.asin(min(1, math.sqrt(math.sin(dlat/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin(dlon/2)**2)))

def _utc(value):
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)

def candidate_context(item, other):
    hours = abs((_utc(item.occurred_at) - _utc(other.occurred_at)).total_seconds()) / 3600
    if hours > 72:
        return None
    has_geo = all(getattr(x, key, None) is not None for x in (item, other) for key in ("latitude", "longitude"))
    distance = haversine(item, other) if has_geo else None
    if distance is not None and distance > 350:
        return None
    if not has_geo and item.area.casefold().strip() != other.area.casefold().strip():
        return None
    return hours, distance

def duplicate_candidates(item, others, encoder=None):
    ready = []
    tokens = set(re.findall(r"\w+", item.text.casefold()))
    for other in others:
        if other.id == getattr(item, "id", None) or other.status == "Resolved":
            continue
        context = candidate_context(item, other)
        if context is not None:
            other_tokens = set(re.findall(r"\w+", other.text.casefold()))
            lexical = len(tokens & other_tokens) / max(1, len(tokens | other_tokens))
            ready.append((other, *context, lexical))
    if not ready:
        return []
    semantic = {}
    if encoder is not None:
        limited = sorted(ready, key=lambda entry: (-entry[3], entry[1], entry[0].id))[:100]
        vectors = encoder.encode([item.text, *[x[0].text for x in limited]], normalize_embeddings=True)
        semantic = {entry[0].id: float(score) for entry, score in zip(limited, vectors[1:] @ vectors[0], strict=True)}
    results = []
    for other, hours, distance, lexical in ready:
        embedding = semantic.get(other.id)
        if lexical < .20 and (embedding is None or embedding < .65):
            continue
        use_embedding = embedding is not None and embedding >= .65
        score = embedding if use_embedding else lexical
        results.append({"id": other.id, "title": other.title, "similarity": round(score, 3),
                        "lexical_similarity": round(lexical, 3), "semantic_similarity": embedding,
                        "distance_m": round(distance) if distance is not None else None,
                        "hours_apart": round(hours, 1),
                        "method": "Multilingual MiniLM similarity" if use_embedding else "Lexical overlap",
                        "requires_review": True})
    return sorted(results, key=lambda x: x["similarity"], reverse=True)[:5]
