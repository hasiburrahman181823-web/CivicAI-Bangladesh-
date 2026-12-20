"""Build the offline Bangladesh address index from public country extracts."""
import csv
import io
import math
import socket
import sqlite3
import sys
import time
import urllib.request
import zipfile
from contextlib import contextmanager
from pathlib import Path

import osmium


@contextmanager
def download_network(ipv4=False):
    """Keep normal TLS verification; retry IPv4 when build-host IPv6 is unroutable."""
    original = socket.getaddrinfo
    if ipv4:
        def lookup(host, port, family=0, type=0, proto=0, flags=0):
            return original(host, port, socket.AF_INET, type, proto, flags)
        socket.getaddrinfo = lookup
    try:
        yield
    finally:
        socket.getaddrinfo = original


def download(url, target):
    for attempt in range(3):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "CivicAI offline index builder/1.0"})
            with download_network(ipv4=attempt>0):
                with urllib.request.urlopen(request, timeout=120) as response, target.open("wb") as out:
                    while chunk := response.read(1024 * 1024):
                        out.write(chunk)
            return target
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def joined(values):
    return ", ".join(dict.fromkeys(v.strip() for v in values if v and v.strip()))


def main(folder):
    folder.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(folder / "places.sqlite")
    db.executescript("""
        PRAGMA journal_mode=OFF;
        PRAGMA synchronous=OFF;
        CREATE TABLE place(id INTEGER PRIMARY KEY, kind TEXT, name TEXT, bn TEXT, en TEXT,
                           context TEXT, lat REAL, lon REAL);
        CREATE VIRTUAL TABLE nearby USING rtree(id,south,north,west,east,+place_id);
        CREATE VIRTUAL TABLE locality USING rtree(id,south,north,west,east);
        CREATE VIRTUAL TABLE names USING fts5(terms, tokenize="unicode61 remove_diacritics 0");
    """)
    def insert(kind, name, bn, en, context, points, aliases=""):
        lat, lon = points[len(points)//2]
        ident = db.execute("INSERT INTO place VALUES(NULL,?,?,?,?,?,?,?)",
                           (kind, name, bn, en, context, lat, lon)).lastrowid
        db.execute("INSERT INTO names(rowid,terms) VALUES(?,?)",
                   (ident, joined([name, bn, en, aliases, context])))
        if kind == "locality":
            db.execute("INSERT INTO locality VALUES(?,?,?,?,?)", (ident, lat, lat, lon, lon))
        else:
            previous = None
            for i, (y,x) in enumerate(points):
                if previous and i != len(points)-1 and math.hypot(y-previous[0],x-previous[1]) < .00035:
                    continue
                db.execute("INSERT INTO nearby VALUES(NULL,?,?,?,?,?)", (y,y,x,x,ident))
                previous = (y,x)

    base = "https://download.geonames.org/export/dump/"
    admins = {}
    for fname in ["admin1CodesASCII.txt", "admin2Codes.txt"]:
        path = download(base+fname, folder/fname)
        with path.open(encoding="utf-8") as inp:
            for row in csv.reader(inp, delimiter="\t"):
                if row and row[0].startswith("BD."):
                    admins[row[0]] = row[1]
    country = download(base+"BD.zip", folder/"BD.zip")
    with zipfile.ZipFile(country) as archive, archive.open("BD.txt") as raw:
        for r in csv.reader(io.TextIOWrapper(raw, encoding="utf-8"), delimiter="\t", quoting=csv.QUOTE_NONE):
            if r[6] != "P":
                continue
            adm1 = "BD."+r[10]
            context = joined([admins.get(adm1+"."+r[11]), admins.get(adm1)])
            aliases = r[3].split(",")
            bn = next((n for n in aliases if any("\u0980" <= c <= "\u09ff" for c in n)), "")
            insert("locality", r[1], bn, r[2], context, [(float(r[4]),float(r[5]))], r[3])
    db.commit()
    print("Locality index ready", flush=True)
    source = download("https://download.geofabrik.de/asia/bangladesh-latest.osm.pbf", folder/"bd.osm.pbf")
    # The C++ location table and tag filter keep untagged map nodes out of Python.
    reader = osmium.FileProcessor(str(source)).with_locations("sparse_mem_array").with_filter(
        osmium.filter.KeyFilter("name", "name:en", "name:bn", "addr:housenumber", "addr:street"))
    for item in reader:
        if item.is_relation():
            continue
        tags = item.tags
        house = tags.get("addr:housenumber", "")
        bn, en = tags.get("name:bn", ""), tags.get("name:en", "")
        name = tags.get("name") or bn or en or ""
        street = tags.get("addr:street", "")
        if not (house or street or name) or tags.get("boundary"):
            continue
        kind = "street" if tags.get("highway") and name else "address" if house or street else "landmark"
        if kind == "landmark" and not any(tags.get(k) for k in ("place","amenity","shop","tourism","station","railway","building","office","leisure")):
            continue
        if item.is_node():
            points = [(item.location.lat, item.location.lon)]
        elif item.is_way():
            points = [(n.lat,n.lon) for n in item.nodes if n.location.valid()]
            if not points:
                continue
            if kind != "street":
                points = [(sum(y for y,x in points)/len(points), sum(x for y,x in points)/len(points))]
        else:
            continue
        address_line = " ".join(v for v in [house, street] if v)
        context = joined([address_line, *(tags.get(k, "") for k in (
            "addr:suburb","addr:city","addr:district","addr:postcode"))])
        insert(kind, name or address_line, bn, en, context, points)
    db.execute("INSERT INTO names(names) VALUES('optimize')")
    db.commit()
    print("Offline address records:", db.execute("SELECT count(*) FROM place").fetchone()[0], flush=True)
    db.close()


if __name__ == "__main__":
    main(Path(sys.argv[1]))
