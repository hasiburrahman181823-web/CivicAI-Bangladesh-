"""Evaluate the road and overhead-wire archives with held-out source photos.

Run from the repository root with the two ZIP paths and an output directory.
Augmented wire copies are intentionally excluded: they derive from the raw photos.
"""
import argparse
import hashlib
import json
import shutil
import tempfile
from pathlib import Path
from zipfile import ZipFile

import numpy as np
from PIL import Image
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, balanced_accuracy_score, classification_report, confusion_matrix
from sklearn.model_selection import train_test_split

from backend.ml_training.scripts.extract_visual_features import image_array
from backend.app.ml.evidence_match import classifier, normalize


def entries(archive, kind):
    for name in sorted(archive.namelist()):
        if not name.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
            continue
        parts = name.split("/")
        if kind == "wires":
            if "raw" not in parts or parts[-2] not in {"tangled", "not_tangled"}:
                continue
            label = parts[-2]
        else:
            if parts[-2] not in {"Damaged_Roads", "Good_Roads"}:
                continue
            label = parts[-2]
        yield name, label


def features(archive, kind, batch_size=8):
    encoder, _ = classifier()
    rows = list(entries(archive, kind))
    vectors, labels, hashes, names = [], [], [], []
    for start in range(0, len(rows), batch_size):
        batch = rows[start:start + batch_size]
        usable = []
        for name, label in batch:
            blob = archive.read(name)
            try:
                pixels = image_array(blob)
            except (OSError, ValueError, Image.DecompressionBombError):
                continue
            usable.append((name, label, hashlib.sha256(blob).hexdigest(), pixels))
        if not usable:
            continue
        data = np.stack([item[3] for item in usable])
        vectors.append(normalize(encoder.run(["image_embeds"], {"pixel_values": data})[0]))
        for name, label, digest, _ in usable:
            names.append(name)
            labels.append(label)
            hashes.append(digest)
        if start % 128 == 0:
            print(kind, start, "/", len(rows), flush=True)
    return np.vstack(vectors), np.asarray(labels), np.asarray(hashes), names


def report(y, prediction, classes):
    return {
        "accuracy": float(accuracy_score(y, prediction)),
        "balanced_accuracy": float(balanced_accuracy_score(y, prediction)),
        "confusion_matrix": confusion_matrix(y, prediction, labels=classes).tolist(),
        "per_class": classification_report(y, prediction, labels=classes, output_dict=True, zero_division=0),
    }


def train(archive, kind, output):
    X, y, hashes, names = features(archive, kind)
    # Reject ambiguous duplicate photos and retain one copy per digest.
    conflicts = {h for h in set(hashes) if len(set(y[hashes == h])) != 1}
    seen = set()
    keep = []
    for i, digest in enumerate(hashes):
        if digest not in conflicts and digest not in seen:
            keep.append(i)
            seen.add(digest)
    X, y, hashes = X[keep], y[keep], hashes[keep]
    classes = sorted(set(y))
    if len(classes) != 2:
        raise ValueError(f"{kind}: expected two classes, found {classes}")
    train_val, test = train_test_split(np.arange(len(y)), test_size=.2, stratify=y, random_state=42)
    train_idx, val = train_test_split(train_val, test_size=.2, stratify=y[train_val], random_state=43)
    np.savez(output / f"{kind}_features.npz", vectors=X, labels=y,
             train=train_idx, validation=val, test=test)
    choices = []
    for c in (.01, .1, 1, 10):
        model = LogisticRegression(C=c, class_weight="balanced", max_iter=500, random_state=42)
        model.fit(X[train_idx], y[train_idx])
        choices.append((balanced_accuracy_score(y[val], model.predict(X[val])), c, model))
    _, c, model = max(choices, key=lambda item: item[0])
    result = {"dataset": kind, "classes": classes, "raw_candidates": len(names),
              "unique_usable": len(y), "conflicting_hashes": len(conflicts), "selected_C": c,
              "counts": {"train": len(train_idx), "validation": len(val), "test": len(test)},
              "validation": report(y[val], model.predict(X[val]), classes),
              "test": report(y[test], model.predict(X[test]), classes),
              "limits": "Internal random photo split; verify on newly collected complaint photos before automatic rejection."}
    (output / f"{kind}.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    np.savez(output / f"{kind}.npz", classes=model.classes_, coef=model.coef_.astype(np.float32),
             intercept=model.intercept_.astype(np.float32))
    print(json.dumps({kind: {"counts": result["counts"], "test": result["test"]["balanced_accuracy"]}}), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("road_zip", type=Path)
    parser.add_argument("wire_zip", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--only-roads", action="store_true")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as directory:
        inner = Path(directory) / "road.zip"
        with ZipFile(args.road_zip) as outer:
            nested = next(n for n in outer.namelist() if n.lower().endswith(".zip"))
            with outer.open(nested) as source, inner.open("wb") as target:
                shutil.copyfileobj(source, target)
        with ZipFile(inner) as archive:
            train(archive, "roads_bd", args.output)
    if not args.only_roads:
        with ZipFile(args.wire_zip) as archive:
            train(archive, "wires", args.output)


if __name__ == "__main__":
    main()

