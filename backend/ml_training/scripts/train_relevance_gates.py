"""Train conservative photo relevance gates; select thresholds using validation only."""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import train_test_split

from backend.ml_training.scripts.train_combined_road_gate import pave, bd


def external(folder):
    parts = sorted(folder.glob("part_*.npz"))
    if not parts:
        raise ValueError("External image feature shards missing")
    xs, ys, hashes = [], [], []
    for part in parts:
        with np.load(part, allow_pickle=False) as data:
            xs.append(data["vectors"]); ys.extend(data["labels"]); hashes.extend(data["sha256"])
    X, y = np.vstack(xs), np.asarray(ys)
    audit = json.loads((folder / "audit.json").read_text())
    if len(y) != audit["representatives"]:
        raise ValueError("External feature extraction is incomplete")
    conflicts = {h for h in set(hashes) if len(set(y[np.asarray(hashes) == h])) > 1}
    seen, keep = set(), []
    for i, digest in enumerate(hashes):
        if digest not in conflicts and digest not in seen:
            keep.append(i); seen.add(digest)
    X, y = X[keep], y[keep]
    train_val, test = train_test_split(np.arange(len(y)), stratify=y, test_size=.2, random_state=1701)
    train, val = train_test_split(train_val, stratify=y[train_val], test_size=.2, random_state=1702)
    return [(X[i], y[i]) for i in (train, val, test)], audit


def counts(prob, truth, threshold):
    accept = prob >= threshold
    return {"images": len(truth), "positive": int(truth.sum()), "negative": int((~truth).sum()),
            "true_accept": int((accept & truth).sum()), "false_accept": int((accept & ~truth).sum()),
            "positive_not_confirmed": int((~accept & truth).sum())}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    ext, audit = external(args.root / "external_unique_features")
    p = pave(args.root / "road_features")
    b = bd(args.root / "four_dataset_results/roads_bd_features.npz")
    with np.load(args.root / "four_dataset_results/wires_features.npz", allow_pickle=False) as data:
        wires = [(data["vectors"][data[k]], np.zeros(len(data[k]), dtype=bool))
                 for k in ("train", "validation", "test")]
    gates, report = {}, {"external_audit": audit, "selection": "Validation only; max 1% false acceptance per validation source", "tasks": {}}
    for task in ("Road", "Waste"):
        sources = {"external": []}
        for X, labels in ext:
            # Mixed and generic damaged-road labels include speed bumps and ambiguous scenes.
            mask = ~np.isin(labels, ["Mixed Issues", "Damaged Road issues"])
            positive = np.isin(labels, ["Pothole Issues", "Broken Road Sign Issues"]) if task == "Road" else labels == "Littering Garbage on Public Places Issues"
            sources["external"].append((X[mask], positive[mask]))
        if task == "Road":
            sources.update(pave=p, road_bd=b)
        sources["overhead_wires"] = wires
        X = np.vstack([s[0][0] for s in sources.values()])
        y = np.concatenate([s[0][1] for s in sources.values()])
        weights = np.concatenate([np.full(len(s[0][1]), 1/len(s[0][1])) for s in sources.values()])
        weights *= len(weights) / weights.sum()
        options = []
        for c in (.1, 1., 10.):
            model = LogisticRegression(C=c, class_weight="balanced", max_iter=1000, random_state=42).fit(X, y, sample_weight=weights)
            vals = [(model.predict_proba(s[1][0])[:, 1], s[1][1]) for s in sources.values()]
            for threshold in (.5, .6, .7, .8, .85, .9, .95, .98, .995):
                if all(((prob >= threshold) & ~truth).sum() <= .01 * max(1, (~truth).sum()) for prob, truth in vals):
                    recall = float(np.mean([((prob >= threshold) & truth).sum()/max(1, truth.sum()) for prob, truth in vals]))
                    options.append((recall, -threshold, c, model, threshold))
                    break
        if not options:
            raise ValueError(f"{task}: No validation threshold satisfies false acceptance limit")
        _, _, c, model, threshold = max(options, key=lambda row: (row[0], row[1]))
        gates[task] = {"coef": model.coef_[0].tolist(), "intercept": float(model.intercept_[0]), "threshold": threshold}
        task_report = {"C": c, "threshold": threshold, "train": {name: len(s[0][1]) for name,s in sources.items()}, "validation": {}, "test": {}}
        for name, source in sources.items():
            for index, split in ((1, "validation"), (2, "test")):
                xx, yy = source[index]
                task_report[split][name] = counts(model.predict_proba(xx)[:,1], yy, threshold)
        report["tasks"][task] = task_report
    encoder = Path("backend/ml_training/artifacts/evidence-clip/vision_model_quantized.onnx")
    with encoder.open("rb") as handle:
        encoder_hash = hashlib.file_digest(handle, "sha256").hexdigest()
    gates = {"encoder_sha256": encoder_hash, "gates": gates}
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "relevance_gates.json").write_text(json.dumps(gates), encoding="utf-8")
    (args.output / "relevance_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
