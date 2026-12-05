"""Prepare an incident-grouped Bangladesh holdout or score a blinded reviewer pilot."""
import argparse
import csv
import hashlib
import json
import math
import re
import unicodedata
from collections import defaultdict
from pathlib import Path
from statistics import median
from backend.app.privacy import redact_contact

LANGUAGES = {"Bangla", "English", "Banglish"}
PRIORITIES = {"Low", "Medium", "High", "Critical"}
URGENT = {"High", "Critical"}


def load(path):
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        rows = list(reader)
        if not rows:
            raise ValueError(f"No observations in {path}")
        return reader.fieldnames, rows


def prepare(source, output):
    fields, rows = load(source)
    output.mkdir(parents=True, exist_ok=True)
    partitions = defaultdict(list)
    text_incidents, ids = {}, set()
    for row in rows:
        if (row["source_type"] != "natural" or row["country"] != "BD" or
                row["language"] not in LANGUAGES or row["reviewed_priority"] not in PRIORITIES):
            raise ValueError("Expected locally authored Bangladesh complaints with adjudicated priority")
        if not all(row[key].strip() for key in ("original_id", "incident_id", "text", "category",
                                                 "reviewer_a", "reviewer_b", "review_ref")):
            raise ValueError("Missing incident, text, category or review reference")
        if row["reviewer_a"].strip() == row["reviewer_b"].strip() or row["original_id"] in ids:
            raise ValueError("Use two distinct reviewers and unique original IDs")
        ids.add(row["original_id"])
        row["text"] = redact_contact(row["text"])
        text = " ".join(re.findall(r"\S+", unicodedata.normalize("NFKC", row["text"]).casefold()))
        if text_incidents.setdefault(text, row["incident_id"]) != row["incident_id"]:
            raise ValueError("Identical text has multiple incident IDs; adjudicate before splitting")
        bucket = int(hashlib.sha256(("civicai-bd-v1:" + row["incident_id"]).encode()).hexdigest()[:8], 16) % 10
        fold = "test" if bucket < 2 else "validation" if bucket < 4 else "train"
        partitions[fold, row["language"]].append(row)
    counts = {}
    for split in ("train", "validation", "test"):
        combined = []
        for language in sorted(LANGUAGES):
            examples = partitions[split, language]
            combined.extend(examples)
            counts[f"{split}_{language}"] = len(examples)
            with (output / f"{split}_{language.lower()}.csv").open("w", encoding="utf-8", newline="") as file:
                writer = csv.DictWriter(file, fieldnames=fields)
                writer.writeheader()
                writer.writerows(examples)
        with (output / f"{split}.csv").open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=fields)
            writer.writeheader()
            writer.writerows(combined)
    return counts


def pilot(path):
    _, rows = load(path)
    return summarize_pilot(rows)


def summarize_pilot(rows):
    observations = defaultdict(dict)
    for row in rows:
        case, mode = row["case_id"], row["mode"]
        elapsed = float(row["seconds"])
        if (not case or not row["reviewer_id"] or row["language"] not in LANGUAGES
                or not row["gold_category"] or not row["selected_category"]
                or mode not in {"manual", "assisted"} or mode in observations[case]
                or not math.isfinite(elapsed) or elapsed <= 0
                or row["gold_priority"] not in PRIORITIES or row["selected_priority"] not in PRIORITIES):
            raise ValueError("Invalid or duplicate timed review")
        observations[case][mode] = (row, elapsed)
    results = defaultdict(list)
    differences = defaultdict(list)
    for modes in observations.values():
        if set(modes) != {"manual", "assisted"}:
            raise ValueError("Each pilot case requires both conditions")
        manual, assisted = (modes[name][0] for name in ("manual", "assisted"))
        if (manual["reviewer_id"] == assisted["reviewer_id"] or
                any(manual[key] != assisted[key] for key in ("language", "gold_category", "gold_priority"))):
            raise ValueError("Use different reviewers and identical independent reference labels")
        for group in ("all", manual["language"]):
            differences[group].append(modes["manual"][1] - modes["assisted"][1])
        for mode, (row, elapsed) in modes.items():
            for group in ("all", row["language"]):
                results[group, mode].append((elapsed, row["gold_category"] == row["selected_category"],
                                             row["gold_priority"] in URGENT, row["selected_priority"] in URGENT))
    report = {}
    for group, gains in differences.items():
        report[group] = {"median_paired_seconds_saved": median(gains)}
        for mode in ("manual", "assisted"):
            values = results[group, mode]
            report[group][mode] = {"cases": len(values), "median_seconds": median(v[0] for v in values),
                                   "correct_category": sum(v[1] for v in values),
                                   "urgent_reference": sum(v[2] for v in values),
                                   "urgent_missed": sum(v[2] and not v[3] for v in values),
                                   "false_urgent": sum(not v[2] and v[3] for v in values)}
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=("prepare", "pilot"))
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.task == "prepare":
        result = prepare(args.input, args.output)
        target = args.output / "counts.json"
    else:
        result = pilot(args.input)
        target = args.output
    target.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
