"""Evaluate the exact deployed photo decision on held-out cached images."""
import argparse
import json
from pathlib import Path

import numpy as np

from backend.app.ml import evidence_match as match
from backend.app.ml.road_gate import good_road_probability, parameters as road_parameters
from backend.ml_training.scripts.train_combined_road_gate import pave, bd
from backend.ml_training.scripts.train_relevance_gates import external
from backend.ml_training.scripts.train_mosquito_evidence import load as mosquito


def baseline(vector, features):
    sim = (match.normalize(vector) @ features.T)[0]
    offset, scores = 0, {}
    for label, prompts in match.PROMPTS.items():
        scores[label] = float(sim[offset:offset + len(prompts)].max())
        offset += len(prompts)
    first, second = sorted(scores, key=scores.get, reverse=True)[:2]
    if first == "Road" and good_road_probability(match.normalize(vector)[0]) >= road_parameters()[2]:
        return "unrelated"
    if scores[first] < match.MIN_SIMILARITY or scores[first] - scores[second] < match.MATCH_MARGIN:
        return None
    return first


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    _, prompts = match.classifier()
    ext, _ = external(args.root / "external_unique_features")
    datasets = {}
    X, labels = ext[2]
    mask = ~np.isin(labels, ["Mixed Issues", "Damaged Road issues"])
    truth = np.full(len(labels), "Other", dtype="U12")
    truth[np.isin(labels, ["Pothole Issues", "Broken Road Sign Issues"])] = "Road"
    truth[labels == "Littering Garbage on Public Places Issues"] = "Waste"
    datasets["external_test"] = X[mask], truth[mask], ["Road", "Waste"]
    for name, splits in (("pave_test", pave(args.root / "road_features")),
                         ("road_bd_test", bd(args.root / "four_dataset_results/roads_bd_features.npz"))):
        X, y = splits[2]
        datasets[name] = X, np.where(y, "Road", "Other"), ["Road"]
    with np.load(args.root / "four_dataset_results/wires_features.npz", allow_pickle=False) as data:
        X = data["vectors"][data["test"]]
        datasets["wire_test"] = X, np.full(len(X), "Other"), ["Road", "Waste"]
    mx, _, groups, _ = mosquito(args.root / "mosquito_features")
    mask = np.isin(groups, ["agargaon", "hatirjheel", "purbachal"])
    datasets["mosquito_location_challenge"] = mx[mask], None, ["Road", "Waste"]
    report = {"note": "Mosquito-area photos lack road/waste ground truth; their prediction counts are a challenge, not measured false positives.", "datasets": {}}
    for name, (X, truth, categories) in datasets.items():
        model = {}
        for mode in ("before", "after"):
            decision = baseline if mode == "before" else match.label_embedding
            predicted = np.array([decision(x[None], prompts) or "uncertain" for x in X])
            model[mode] = {"images": len(X), "uncertain": int((predicted == "uncertain").sum())}
            for category in categories:
                accepted = predicted == category
                entry = {"accepted": int(accepted.sum())}
                if truth is not None:
                    positive = truth == category
                    entry.update(positive=int(positive.sum()), negative=int((~positive).sum()),
                                 true_accept=int((accepted & positive).sum()), false_accept=int((accepted & ~positive).sum()))
                model[mode][category] = entry
        report["datasets"][name] = model
        print(name, json.dumps(model), flush=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
