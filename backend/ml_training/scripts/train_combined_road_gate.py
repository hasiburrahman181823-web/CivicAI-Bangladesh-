"""Train a good/damaged road gate across both independent Bangladesh archives."""
import argparse
import json
from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import balanced_accuracy_score, confusion_matrix


def pave(folder):
    pieces = [[], [], []]
    for part in sorted(folder.glob("part_*.npz")):
        with np.load(part, allow_pickle=False) as data:
            for index, split in enumerate(("train", "val", "test")):
                mask = data["splits"] == split
                pieces[index].append((data["vectors"][mask], data["labels"][mask] != "Good"))
    if not pieces[0]:
        raise ValueError("No PaveSurface features")
    return [(np.vstack([p[0] for p in split]), np.concatenate([p[1] for p in split])) for split in pieces]


def bd(path):
    with np.load(path, allow_pickle=False) as data:
        return [(data["vectors"][data[k]], data["labels"][data[k]] == "Damaged_Roads")
                for k in ("train", "validation", "test")]


def metrics(model, pair):
    X, y = pair
    scores = model.predict_proba(X)[:, list(model.classes_).index(True)]
    prediction = scores >= .5
    return {"n": len(y), "balanced_accuracy": float(balanced_accuracy_score(y, prediction)),
            "confusion_matrix_good_damaged": confusion_matrix(y, prediction, labels=[False, True]).tolist()}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("pave_features", type=Path)
    parser.add_argument("bd_features", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    p, b = pave(args.pave_features), bd(args.bd_features)
    X = np.vstack((p[0][0], b[0][0]))
    y = np.concatenate((p[0][1], b[0][1]))
    candidates = []
    for c in (.01, .1, 1, 10, 100):
        model = LogisticRegression(C=c, class_weight="balanced", max_iter=500, random_state=42)
        model.fit(X, y)
        scores = [balanced_accuracy_score(v[1], model.predict(v[0])) for v in (p[1], b[1])]
        candidates.append((min(scores), np.mean(scores), c, model))
    _, _, c, model = max(candidates, key=lambda item: (item[0], item[1]))
    report = {"selected_C": c, "train": {"pave": len(p[0][1]), "bd": len(b[0][1])},
              "validation": {"pave": metrics(model, p[1]), "bd": metrics(model, b[1])},
              "test": {"pave": metrics(model, p[2]), "bd": metrics(model, b[2])}}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.with_suffix(".json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    np.savez(args.output, coef=model.coef_.astype(np.float32), intercept=model.intercept_.astype(np.float32),
             classes=model.classes_)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

