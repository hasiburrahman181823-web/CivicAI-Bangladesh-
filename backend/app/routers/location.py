"""Search public map data locally; requests never leave the CivicAI server."""
import math
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..security import throttle


router = APIRouter(prefix="/api/location")
index_path = Path(os.environ.get("CIVICAI_ADDRESS_INDEX", "/app/map/places.sqlite"))


class Search(BaseModel):
    query: str = Field(min_length=2, max_length=200)
    language: Literal["bn", "en"] = "bn"


class Position(BaseModel):
    latitude: float = Field(ge=20.5, le=26.75)
    longitude: float = Field(ge=87.9, le=92.8)
    language: Literal["bn", "en"] = "bn"


class DescriptionPosition(Position):
    text: str = Field(min_length=1, max_length=1000)


def connect():
    if not index_path.is_file():
        raise HTTPException(503, "Local address index unavailable")
    db = sqlite3.connect(index_path.resolve().as_uri()+"?mode=ro&immutable=1", uri=True)
    db.row_factory = sqlite3.Row
    return db


def nearest(db, table, lat, lon, radius):
    dy = radius / 111320
    dx = dy / math.cos(math.radians(lat))
    # Only the two internal spatial tables are used here.
    place_id = "r.id" if table == "locality" else "r.place_id"
    rows = db.execute(f"""SELECT p.*,r.south AS y,r.west AS x FROM {table} r
        JOIN place p ON p.id={place_id}
        WHERE r.south<=? AND r.north>=? AND r.west<=? AND r.east>=?""",
        (lat+dy,lat-dy,lon+dx,lon-dx))
    closest, best = None, radius
    for row in rows:
        distance = radius * math.hypot((row["y"]-lat)/dy, (row["x"]-lon)/dx)
        if table == "nearby" and distance > {"address": 10, "landmark": 35, "street": 70}.get(row["kind"], 0):
            continue
        if distance <= best:
            closest, best = row, distance
    return closest


def formatted(db, row, language):
    parts = [row[language] or row["name"], row["context"]]
    if row["kind"] != "locality":
        local = nearest(db, "locality", row["lat"], row["lon"], 5000)
        if local:
            parts += [local[language] or local["name"], local["context"]]
    parts.append("বাংলাদেশ" if language == "bn" else "Bangladesh")
    address = ", ".join(dict.fromkeys(v.strip() for part in parts if part for v in part.split(",") if v.strip()))
    return {"latitude": row["lat"], "longitude": row["lon"], "address": address}


def in_dhaka_district(latitude, longitude, db=None):
    if db is None:
        with closing(connect()) as index:
            return in_dhaka_district(latitude, longitude, index)
    locality = nearest(db, "locality", latitude, longitude, 5000)
    return bool(locality and locality["context"] and
                locality["context"].split(",", 1)[0].strip().casefold() == "dhaka")


@router.post('/validate')
def validate_description(body: DescriptionPosition, request: Request):
    from ..services.location_consistency import verify_description_location
    throttle(request, 'location_validate', 30)
    if not in_dhaka_district(body.latitude, body.longitude):
        raise HTTPException(422, 'Only mapped locations within Dhaka district are accepted. Select a Dhaka map pin')
    count = verify_description_location(body.text, body.latitude, body.longitude)
    return {'status':'matched' if count else 'no_named_place', 'named_places_checked':count}


@router.post("/search")
def search(body: Search, request: Request):
    throttle(request, "location_lookup", 45)
    words = [w for w in re.split(r"[\s,]+",body.query.strip()) if any(c.isalnum() for c in w)][:12]
    if not words:
        return []
    wanted = [w.casefold() for w in words]
    hits = {}
    with closing(connect()) as db:
        # Try the full address, then allow locality terms to match the nearby district.
        for size in dict.fromkeys([len(words), max(1, len(words)-1), 1]):
            expression = " AND ".join('"'+w.replace('"','""')+'"*' for w in words[:size])
            rows = db.execute("""SELECT p.* FROM names JOIN place p ON p.id=names.rowid
                WHERE names MATCH ? ORDER BY rank LIMIT 45""", (expression,))
            for row in rows:
                place = formatted(db, row, body.language)
                if not in_dhaka_district(place["latitude"], place["longitude"], db):
                    continue
                searchable = " ".join([place["address"], row["name"], row["en"], row["bn"]]).casefold()
                name = (row["en"] or row["name"]).casefold()
                score = sum(w in searchable for w in wanted)
                if score == len(wanted) or size == len(words):
                    key = (place["address"], round(place["latitude"],4), round(place["longitude"],4))
                    hits[key] = (score, name == " ".join(wanted), -len(name), place)
            if len(hits) >= 5:
                break
    return [entry[-1] for entry in sorted(hits.values(), key=lambda e: e[:3], reverse=True)[:5]]


@router.post("/reverse")
def reverse(body: Position, request: Request):
    throttle(request, "location_lookup", 45)
    with closing(connect()) as db:
        if not in_dhaka_district(body.latitude, body.longitude, db):
            return []
        row = nearest(db, "nearby", body.latitude, body.longitude, 70)
        if row is None:
            row = nearest(db, "locality", body.latitude, body.longitude, 5000)
        if row is None:
            return []
        place = formatted(db, row, body.language)
        # Preserve the reported GPS pin even when only its nearest mapped area is known.
        return [{**place, "latitude": body.latitude, "longitude": body.longitude}]
