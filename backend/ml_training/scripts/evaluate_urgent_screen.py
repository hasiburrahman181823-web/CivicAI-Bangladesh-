"""Compare urgent-review policies on a frozen BanglaPSG proxy split."""
import argparse
import csv
import json
from pathlib import Path

import numpy as np
from scipy.special import softmax
from sklearn.model_selection import train_test_split

from backend.app.ml.integrity import verify_artifacts
from backend.app.ml.predict import ARTIFACTS, load_text
from backend.app.privacy import redact_contact
from backend.app.services.analysis import analyze
from .evaluate_external_banglapsg import read_rows


def metrics(truth, flags):
    urgent = int(truth.sum())
    nonurgent = len(truth) - urgent
    hits = int(np.sum(truth & flags))
    false = int(np.sum(~truth & flags))
    return {
        "cases": len(truth), "urgent": urgent, "urgent_detected": hits,
        "urgent_missed": urgent - hits, "false_urgent": false,
        "recall": hits / urgent, "precision": hits / (hits + false) if hits + false else None,
        "false_positive_rate": false / nonurgent, "referred": hits + false,
    }


def run(workbook, manifest):
    verify_artifacts(ARTIFACTS)
    bundle = load_text()
    if bundle is None:
        raise ValueError("The frozen CivicAI text model is required")
    all_rows = {index: (text, labels) for index, text, labels in read_rows(workbook, "march")}
    with manifest.open(encoding="utf-8-sig", newline="") as handle:
        screened = list(csv.DictReader(handle))
    indices = [int(row["workbook_row"]) for row in screened]
    if len(set(indices)) != len(indices) or len(indices) != 544:
        raise ValueError("Expected the 544 unique screened March workbook rows")
    corpus, severity = [], []
    for row, index in zip(screened, indices, strict=True):
        text, (category, label) = all_rows[index]
        if (row["language"], row["category"], row["severity"]) != ("Bangla", category, label):
            raise ValueError("The manifest does not match the published workbook")
        corpus.append(redact_contact(text))
        severity.append(label)
    if len(set(corpus)) != len(corpus):
        raise ValueError("Duplicate normalized descriptions would leak across folds")

    truth = np.array([label == "High" for label in severity])
    validation, heldout = train_test_split(
        np.arange(len(truth)), test_size=.5, random_state=42, stratify=truth,
    )
    baseline = [analyze(text, bundle, "Bangla") for text in corpus]
    policy = np.array([row["priority"] in {"High", "Critical"} for row in baseline])
    current = policy | np.array([row["severity"] == "High" for row in baseline])
    severity_model = bundle["tasks"]["severity"]["classifier"]
    logits = severity_model.decision_function(bundle["vectorizer"].transform(corpus))
    high = list(severity_model.classes_).index("High")
    score = softmax(logits, axis=1)[:, high]
    candidates = []
    for threshold in np.unique(score[validation]):
        flags = current[validation] | (score[validation] >= threshold)
        m = metrics(truth[validation], flags)
        if m["recall"] >= .93:
            candidates.append((m["false_urgent"], -m["urgent_detected"], -float(threshold)))
    threshold = -min(candidates)[2]
    expanded = current | (score >= threshold)
    return {
        "reference": "Published BanglaPSG March High severity labels",
        "limit": "Previously screened text overlap with the July corpus; no verified incident IDs, independent workflow urgency labels or human timing observations",
        "split": {"seed": 42, "validation_fraction": .5, "stratified_on": "publisher High severity"},
        "candidate": {"threshold": threshold, "validation_recall_target": .93,
                      "test_target": .90, "heldout_target_met": bool(metrics(truth[heldout], expanded[heldout])["recall"] >= .90)},
        "results": {
            name: {
                "priority_only": metrics(truth[fold], policy[fold]),
                "current_screen": metrics(truth[fold], current[fold]),
                "expanded_screen": metrics(truth[fold], expanded[fold]),
            }
            for name, fold in (("validation", validation), ("heldout", heldout))
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workbook", type=Path)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = run(args.workbook, args.manifest)
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2, allow_nan=False))
