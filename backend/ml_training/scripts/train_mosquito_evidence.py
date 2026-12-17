"""Evaluate mosquito image labels with location-disjoint splits.

This is an experiment. A visual classifier cannot establish the presence of
mosquitoes or a public-health risk from an area photograph by itself.
"""
import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, balanced_accuracy_score, classification_report, confusion_matrix
from sklearn.model_selection import StratifiedGroupKFold


CLASSES = ["Non Prone Area", "Prone Area"]
OUTSIDE_DHAKA = {"magura", "jessore", "narayanganj"}


def location(filename):
    stem = Path(filename).stem
    return re.split(r"(?i)[_ ]+non.?prone|[_ ]+prone|\s*\(", stem, maxsplit=1)[0].lower().strip()


def load(folder):
    vectors, labels, groups, hashes = [], [], [], []
    for part in sorted(folder.glob("part_*.npz")):
        with np.load(part, allow_pickle=False) as data:
            vectors.append(data["vectors"])
            labels.extend(data["labels"].tolist())
            groups.extend(location(path.split("/")[-1]) for path in data["paths"].tolist())
            hashes.extend(data["sha256"].tolist())
    if not vectors or set(labels) != set(CLASSES):
        raise ValueError("Expected both mosquito classes and image features")
    digest_labels = defaultdict(set)
    for digest, label in zip(hashes, labels):
        digest_labels[digest].add(label)
    conflicts = {digest for digest, variants in digest_labels.items() if len(variants) > 1}
    seen, keep = set(), []
    for index, (digest, group) in enumerate(zip(hashes, groups)):
        if digest not in conflicts and digest not in seen and group not in OUTSIDE_DHAKA:
            keep.append(index)
            seen.add(digest)
    audit = {"raw_images": len(labels), "conflicting_image_hashes": len(conflicts),
             "excluded_ambiguous_copies": sum(digest in conflicts for digest in hashes),
             "excluded_outside_dhaka": sum(g in OUTSIDE_DHAKA for g in groups),
             "usable_unique_images": len(keep)}
    return np.vstack(vectors)[keep], np.asarray(labels)[keep], np.asarray(groups)[keep], audit


def evaluate(y, prediction):
    return {"accuracy": float(accuracy_score(y, prediction)),
            "balanced_accuracy": float(balanced_accuracy_score(y, prediction)),
            "confusion_matrix": confusion_matrix(y, prediction, labels=CLASSES).tolist(),
            "per_class": classification_report(y, prediction, labels=CLASSES,
                                               output_dict=True, zero_division=0)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("features", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    X, y, groups, audit = load(args.features)
    split = StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=42)
    train_val, test = next(split.split(X, y, groups))
    inner = StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=43)
    train_relative, val_relative = next(inner.split(X[train_val], y[train_val], groups[train_val]))
    train, val = train_val[train_relative], train_val[val_relative]
    options = []
    for C in (0.01, 0.1, 1.0, 10.0):
        model = LogisticRegression(C=C, class_weight="balanced", max_iter=500, random_state=42)
        model.fit(X[train], y[train])
        score = balanced_accuracy_score(y[val], model.predict(X[val]))
        options.append((score, C, model))
    _, penalty, model = max(options, key=lambda row: row[0])
    report = {"task": "exploratory visual proxy, not a verified mosquito-risk diagnosis",
              "audit": audit, "selected_C": penalty,
              "splits": {name: {"images": len(indices), "groups": sorted(set(groups[indices])),
                                "class_counts": dict(Counter(y[indices]))}
                         for name, indices in (("train", train), ("validation", val), ("test", test))},
              "validation": evaluate(y[val], model.predict(X[val])),
              "test": evaluate(y[test], model.predict(X[test]))}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({"audit": audit,
                      "validation_balanced_accuracy": report["validation"]["balanced_accuracy"],
                      "test_balanced_accuracy": report["test"]["balanced_accuracy"]}, indent=2))


if __name__ == "__main__":
    main()
