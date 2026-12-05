"""Run a local, counterbalanced manual-versus-assisted complaint review study."""
import argparse
import csv
import hashlib
import html
import json
import random
import secrets
import sqlite3
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .local_study import PRIORITIES, URGENT, load, summarize_pilot

REVIEWERS = ("A", "B")
CATEGORIES = ("Electricity", "Food", "Gas", "Health", "Road", "Safety", "Waste", "Water", "Other")
LEVELS = ("Low", "Medium", "High", "Critical")
REFERENCES = ("case_id", "complaint", "gold_category", "gold_priority", "reviewer_a", "reviewer_b", "review_ref")


def priority_screen(prediction):
    return prediction["priority"] in URGENT or prediction["severity"] == "High"


def queue_metrics(scored, screen):
    true_high = sum(reference == "High" for _, _, reference, _ in scored)
    hits = sum(reference == "High" and screen(prediction) for _, _, reference, prediction in scored)
    return {"reports": len(scored), "high_reference": true_high, "high_referred": hits,
            "high_missed": true_high - hits, "high_recall": hits / true_high if true_high else None,
            "false_urgent": sum(reference != "High" and screen(prediction)
                                for _, _, reference, prediction in scored),
            "referred_total": sum(bool(screen(prediction)) for _, _, _, prediction in scored)}


def prepare(workbook, manifest, output):
    from .evaluate_external_banglapsg import read_rows
    from backend.app.ml.predict import ARTIFACTS, load_text
    from backend.app.privacy import redact_contact
    from backend.app.services.analysis import analyze

    digest = hashlib.sha256((ARTIFACTS / "text.joblib").read_bytes()).hexdigest()
    expected = json.loads((ARTIFACTS / "sha256.json").read_text(encoding="utf-8"))["text.joblib"]
    if not secrets.compare_digest(digest, expected):
        raise ValueError("Expected the frozen release text model")
    model = load_text()
    all_rows = {index: (text, labels) for index, text, labels in read_rows(workbook, "march")}
    _, rows = load(manifest)
    scored, seen = [], set()
    for row in rows:
        source_row = int(row["workbook_row"])
        text, (category, severity) = all_rows[source_row]
        if (source_row in seen or row["language"] != "Bangla"
                or (category, severity) != (row["category"], row["severity"])):
            raise ValueError("The screened manifest contains invalid or duplicate rows")
        seen.add(source_row)
        text = redact_contact(text)
        scored.append((source_row, text, severity, analyze(text, model, "Bangla")))

    rng = random.Random(42)
    cases = []
    for high in (True, False):
        pool = [row for row in scored if (row[2] == "High") == high]
        for index, (source_row, text, _severity, prediction) in enumerate(rng.sample(pool, 12)):
            modes = ("manual", "assisted") if index % 2 == 0 else ("assisted", "manual")
            cases.append({"id": f"march-{source_row}", "text": text, "language": "Bangla",
                          "arms": dict(zip(REVIEWERS, modes, strict=True)),
                          "suggestion": {"category": prediction["category"], "priority": prediction["priority"],
                                         "urgent_review": priority_screen(prediction),
                                         "uncertain": prediction["low_confidence"]}})
    rng.shuffle(cases)
    output.mkdir(parents=True, exist_ok=False)
    write_json(output / "cases.json", {"model_sha256": digest, "cases": cases})
    report = {
        "scope": "March BanglaPSG publisher High severity proxy; no human priority or timing measured",
        "current_priority": queue_metrics(scored, lambda result: result["priority"] in URGENT),
        "pilot_urgent_review_flag": queue_metrics(scored, priority_screen),
    }
    write_json(output / "urgency_screen.json", report)
    with (output / "references.csv").open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(REFERENCES)
        for case in cases:
            text = case["text"]
            safe = "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text
            writer.writerow((case["id"], safe, "", "", "", "", ""))
    return report


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


class Study:
    def __init__(self, root):
        data = (root / "cases.json").read_bytes()
        packet = json.loads(data)
        self.cases = {case["id"]: case for case in packet["cases"]}
        self.database = root / "reviews.sqlite"
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS study (fingerprint TEXT PRIMARY KEY)")
            previous = db.execute("SELECT fingerprint FROM study").fetchone()
            fingerprint = hashlib.sha256(data).hexdigest()
            if previous and previous[0] != fingerprint:
                raise ValueError("Saved reviews belong to a different study packet")
            db.execute("INSERT OR IGNORE INTO study VALUES (?)", (fingerprint,))
            db.execute("""CREATE TABLE IF NOT EXISTS reviews (
                reviewer TEXT, case_id TEXT, started REAL NOT NULL, seconds REAL,
                category TEXT, priority TEXT, PRIMARY KEY (reviewer, case_id)
            )""")

    def next_case(self, reviewer, db):
        completed = {row[0] for row in db.execute(
            "SELECT case_id FROM reviews WHERE reviewer = ? AND seconds IS NOT NULL", (reviewer,))}
        ordered = sorted(self.cases, key=lambda key: hashlib.sha256(f"{reviewer}:{key}".encode()).digest())
        return next((self.cases[key] for key in ordered if key not in completed), None), len(completed)

    def open_case(self, reviewer):
        with closing(sqlite3.connect(self.database)) as db, db:
            case, count = self.next_case(reviewer, db)
            if case:
                db.execute("INSERT OR IGNORE INTO reviews VALUES (?, ?, ?, NULL, NULL, NULL)",
                           (reviewer, case["id"], time.time()))
            return case, count

    def progress(self, reviewer):
        with closing(sqlite3.connect(self.database)) as db:
            return self.next_case(reviewer, db)[1]

    def submit(self, reviewer, case_id, category, priority):
        if reviewer not in REVIEWERS or category not in CATEGORIES or priority not in PRIORITIES:
            return False
        with closing(sqlite3.connect(self.database)) as db, db:
            case, _ = self.next_case(reviewer, db)
            if not case or case["id"] != case_id:
                return False
            ended = time.time()
            result = db.execute("""UPDATE reviews SET seconds = ? - started, category = ?, priority = ?
                WHERE reviewer = ? AND case_id = ? AND seconds IS NULL AND started < ?""",
                                (ended, category, priority, reviewer, case_id, ended))
            return result.rowcount == 1

    def score(self, references):
        _, entries = load(references)
        reference = {}
        for row in entries:
            if row["case_id"] in reference or row["gold_category"] not in CATEGORIES or row["gold_priority"] not in PRIORITIES:
                raise ValueError("Reference rows require unique IDs and valid adjudicated labels")
            reviewers = {row["reviewer_a"].strip().casefold(), row["reviewer_b"].strip().casefold()}
            if len(reviewers) != 2 or reviewers & {"", "a", "b"} or not row["review_ref"].strip():
                raise ValueError("Reference labels require two reviewers separate from pilot participants A/B")
            reference[row["case_id"]] = row
        if set(reference) != set(self.cases):
            raise ValueError("Provide an adjudicated reference for every case")
        with closing(sqlite3.connect(self.database)) as db:
            observations = db.execute("SELECT reviewer, case_id, seconds, category, priority FROM reviews WHERE seconds IS NOT NULL").fetchall()
        if len(observations) != len(self.cases) * len(REVIEWERS):
            raise ValueError(f"Pilot is incomplete: {len(observations)} timed decisions saved")
        return summarize_pilot([
            {**reference[key], "mode": self.cases[key]["arms"][reviewer],
             "language": self.cases[key]["language"], "reviewer_id": reviewer, "seconds": seconds,
             "selected_category": category, "selected_priority": priority}
            for reviewer, key, seconds, category, priority in observations
        ])


def serve(study, port):
    token = secrets.token_urlsafe(32)
    host = f"127.0.0.1:{port}"
    options = lambda values: "".join(f"<option>{html.escape(value)}</option>" for value in values)

    class Handler(BaseHTTPRequestHandler):
        def page(self, body, status=200):
            document = f"""<!doctype html><html lang="bn"><meta charset="utf-8">
                <meta name="viewport" content="width=device-width, initial-scale=1">
                <title>CivicAI review pilot</title><style>
                body{{max-width:42rem;margin:3rem auto;padding:0 1rem;font:1.1rem system-ui;color:#172927;background:#f3f7f5}}
                main{{background:white;border:1px solid #d7e1de;padding:1.6rem;border-radius:12px}}
                label{{display:block;margin:.9rem 0}} select,button{{font:inherit;padding:.55rem}}
                aside{{background:#e5f2ed;padding:.75rem}} a{{color:#145847}}
                </style><main><h1>CivicAI রিভিউ পাইলট</h1>{body}</main></html>""".encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; form-action 'self'")
            self.send_header("Content-Length", str(len(document)))
            self.end_headers()
            self.wfile.write(document)

        def do_GET(self):
            if self.headers.get("Host") != host:
                return self.page("Local access only.", 403)
            request = urlsplit(self.path)
            if request.path == "/":
                return self.page('<p>গবেষণা সমন্বয়কারীর দেওয়া রিভিউয়ার কোড বেছে নিন। অভিযোগ খোলার পর সময় গণনা শুরু হবে।</p>'
                                 '<p><a href="/review?reviewer=A">রিভিউয়ার A</a> · <a href="/review?reviewer=B">রিভিউয়ার B</a></p>')
            reviewer = parse_qs(request.query).get("reviewer", [""])[0]
            if request.path not in {"/review", "/case"} or reviewer not in REVIEWERS:
                return self.page("Unknown reviewer.", 404)
            if request.path == "/review":
                done = study.progress(reviewer)
                if done == len(study.cases):
                    return self.page("<p>সব সিদ্ধান্ত সেভ হয়েছে।</p>")
                return self.page(f"""<p>{reviewer} · {done}/{len(study.cases)} সম্পন্ন।</p>
                    <p>প্রস্তুত হলে অভিযোগ খুলুন। সিদ্ধান্ত সেভ করা পর্যন্ত সময় মাপা হবে।</p>
                    <form method="get" action="/case">
                    <input type="hidden" name="reviewer" value="{reviewer}">
                    <button type="submit">পরের অভিযোগ খুলুন</button></form>""")
            case, done = study.open_case(reviewer)
            if not case:
                return self.page("<p>সব সিদ্ধান্ত সেভ হয়েছে।</p>")
            assisted = case["arms"][reviewer] == "assisted"
            hint = ""
            if assisted:
                suggestion = case["suggestion"]
                urgent = "আগে মানব রিভিউ দরকার।" if suggestion["urgent_review"] else ""
                uncertain = "অনুমান অনিশ্চিত।" if suggestion["uncertain"] else ""
                hint = (f"<aside>AI সাজেশন: {html.escape(suggestion['category'])} · "
                        f"{html.escape(suggestion['priority'])}। {urgent} {uncertain}</aside>")
            return self.page(f"""<p>{reviewer} · {done + 1}/{len(study.cases)}</p>
                <p>{html.escape(case['text'])}</p>{hint}
                <form method="post" action="/review">
                <input type="hidden" name="reviewer" value="{reviewer}">
                <input type="hidden" name="case" value="{html.escape(case['id'], quote=True)}">
                <input type="hidden" name="token" value="{token}">
                <label>বিভাগ <select name="category" required><option value="">বেছে নিন</option>{options(CATEGORIES)}</select></label>
                <label>জরুরিতা <select name="priority" required><option value="">বেছে নিন</option>{options(LEVELS)}</select></label>
                <button type="submit">সিদ্ধান্ত সেভ করুন</button></form>""")

        def do_POST(self):
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return self.page("Invalid request.", 400)
            if self.path != "/review" or self.headers.get("Host") != host or not 0 < length <= 2048:
                return self.page("Invalid request.", 400)
            form = parse_qs(self.rfile.read(length).decode("utf-8", errors="replace"))
            values = {key: form.get(key, [""])[0] for key in ("token", "reviewer", "case", "category", "priority")}
            if not secrets.compare_digest(values["token"].encode(), token.encode()):
                return self.page("Invalid session.", 403)
            if not study.submit(values["reviewer"], values["case"], values["category"], values["priority"]):
                return self.page("This decision was not saved. Return to the reviewer page.", 409)
            self.send_response(303)
            self.send_header("Location", "/review?reviewer=" + values["reviewer"])
            self.end_headers()

    with HTTPServer(("127.0.0.1", port), Handler) as server:
        print(f"Pilot open at http://{host}/", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("prepare")
    for argument in ("workbook", "manifest", "study"):
        setup.add_argument(argument, type=Path)
    run = commands.add_parser("serve")
    run.add_argument("study", type=Path)
    run.add_argument("--port", type=int, default=8765)
    score = commands.add_parser("score")
    score.add_argument("study", type=Path)
    score.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.command == "prepare":
        print(json.dumps(prepare(args.workbook, args.manifest, args.study), indent=2))
    elif args.command == "serve":
        serve(Study(args.study), args.port)
    else:
        write_json(args.output, Study(args.study).score(args.study / "references.csv"))
