"""Screen overlapping BanglaPSG releases and evaluate a native-text transfer baseline."""
import argparse
import csv
import hashlib
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

from openpyxl import load_workbook

from backend.app.ml.text_features import normalize
from backend.app.privacy import redact_contact

SOURCE = "https://doi.org/10.17632/kcr8zfmtvb.1"
HASHES = {
    "march": "3f83cbb46230dd176fda46e8576115b22b04a21f46652a6246d5a1012dbbcbe7",
    "july": "841064d0704de16f2aecf4adf3d2d042e1cdc3c73f2e790240b76a43c1609768",
}
CATEGORIES = {"Healthcare": "Health", "Road & Transport": "Road"}


def read_rows(path, name):
    if hashlib.sha256(path.read_bytes()).hexdigest() != HASHES[name]:
        raise ValueError(f"{name} does not match the publisher workbook checksum")
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        rows = workbook.active.values
        headers = list(next(rows))
        columns = [headers.index(label) for label in ("Grievance Text", "Category", "Severity")]
        result = []
        for index, row in enumerate(rows, 2):
            text, category, severity = (row[column] for column in columns)
            if not all(isinstance(value, str) and value.strip() for value in (text, category, severity)):
                continue
            category = " ".join(category.split())
            result.append((index, normalize(text), (CATEGORIES.get(category, category), severity.strip().title())))
        return result
    finally:
        workbook.close()


def grams(text, sizes):
    return (text[start:start + size] for size in sizes for start in range(len(text) - size + 1))


class OverlapIndex:
    def __init__(self):
        self.postings = defaultdict(set)
        self.documents = []

    def add(self, text):
        features = set(grams(text, (5,)))
        index = len(self.documents)
        self.documents.append(features)
        for gram in features:
            self.postings[gram].add(index)

    def matches(self, text):
        features = set(grams(text, (5,)))
        if not features:
            return False
        # At Jaccard >= .85 at least 85% of the query features overlap.
        prefix = sorted(features, key=lambda gram: (len(self.postings.get(gram, ())), gram))
        candidates = set().union(*(self.postings.get(gram, ()) for gram in prefix[:len(features) * 15 // 100 + 1]))
        for index in candidates:
            other = self.documents[index]
            if min(len(other), len(features)) * 100 < 85 * max(len(other), len(features)):
                continue
            overlap = len(features & other)
            if overlap * 100 >= 85 * (len(features) + len(other) - overlap):
                return True
        return False


def bangla(text):
    letters = [char for char in text if char.isalpha()]
    return letters and sum("\u0980" <= char <= "\u09ff" for char in letters) * 2 >= len(letters)


class NaiveBayes:
    def __init__(self, samples, label_index):
        counts = defaultdict(Counter)
        prior = Counter()
        for text, labels in samples:
            label = labels[label_index]
            counts[label].update(grams(text, (3, 4, 5)))
            prior[label] += 1
        self.vocabulary = set().union(*(set(c) for c in counts.values()))
        self.majority = prior.most_common(1)[0][0]
        self.weights = {}
        for label in sorted(counts):
            features = counts[label]
            denominator = math.log(features.total() + len(self.vocabulary))
            prior_log = math.log(prior[label] / len(samples))
            self.weights[label] = (prior_log, denominator, {key: math.log(1 + value) for key, value in features.items()})

    def predict(self, text):
        features = Counter(gram for gram in grams(text, (3, 4, 5)) if gram in self.vocabulary)
        length = features.total()
        return max(self.weights, key=lambda label: (
            self.weights[label][0] - length * self.weights[label][1]
            + sum(count * self.weights[label][2].get(gram, 0) for gram, count in features.items())
        ))


def metrics(actual, predicted):
    labels = sorted(set(actual))
    pairs = Counter(zip(actual, predicted, strict=True))
    by_class = {}
    for label in labels:
        tp = pairs[label, label]
        support = sum(n for (gold, _), n in pairs.items() if gold == label)
        predictions = sum(n for (_, result), n in pairs.items() if result == label)
        by_class[label] = {"support": support, "recall": tp / support,
                           "f1": 2 * tp / (support + predictions)}
        if label == "High":
            by_class[label]["missed"] = support - tp
    return {"accuracy": sum(pairs[label, label] for label in labels) / len(actual),
            "macro_f1": sum(entry["f1"] for entry in by_class.values()) / len(labels),
            "by_class": by_class}


def evaluate(march, july, splits, include_release=False, manifest=None):
    external = read_rows(march, "march")
    source = read_rows(july, "july")
    with splits.open(encoding="utf-8-sig", newline="") as file:
        folds = {int(row["row_id"]): row["split"] for row in csv.DictReader(file)}
    assert set(folds) == {index for index, _, _ in source}
    train = [(redact_contact(text), labels) for index, text, labels in source if folds[index] == "train"]
    assert len(train) == 3662
    july_text = {redact_contact(text) for _, text, _ in source}
    overlap = OverlapIndex()
    for text in sorted(july_text):
        overlap.add(text)
    grouped = defaultdict(set)
    exact_originals = {text for _, text, _ in external} & {text for _, text, _ in source}
    first_row = {}
    for index, text, labels in external:
        clean = redact_contact(text)
        grouped[clean].add(labels)
        first_row.setdefault(clean, index)
    screened = Counter()
    test = []
    internal = OverlapIndex()
    for text, labels in sorted(grouped.items()):
        if text in july_text:
            screened["exact_overlap_redacted"] += 1
        elif len(labels) != 1:
            screened["conflicting_labels"] += 1
        elif not bangla(text):
            screened["other_or_uncertain_script"] += 1
        elif overlap.matches(text):
            screened["near_july_overlap"] += 1
        elif internal.matches(text):
            screened["near_march_duplicate"] += 1
        else:
            test.append((text, next(iter(labels))))
            internal.add(text)
    if not test:
        raise ValueError("The overlap screen left no natural Bangla rows")
    if manifest is not None:
        with manifest.open("w", encoding="utf-8", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(("workbook_row", "language", "category", "severity"))
            writer.writerows((first_row[text], "Bangla", *labels) for text, labels in test)
    models = [NaiveBayes(train, index) for index in range(2)] if not include_release else None
    if include_release:
        from backend.app.ml.predict import load_text, predict_text
        model = load_text()
        if model is None:
            raise RuntimeError("Set CIVICAI_ARTIFACTS to the frozen text model")
        release = [predict_text(model, text, "Bangla") for text, _ in test]
    scores = {}
    for index, task in enumerate(("category", "severity")):
        actual = [labels[index] for _, labels in test]
        majority = Counter(labels[index] for _, labels in train).most_common(1)[0][0]
        if include_release:
            predicted = [result[task]["label"] if result else "Abstained" for result in release]
        else:
            predicted = [models[index].predict(text) for text, _ in test]
        scores[task] = {"model": metrics(actual, predicted),
                        "train_majority_label": majority,
                        "train_majority": metrics(actual, [majority] * len(actual))}
    return {"source": SOURCE, "source_hashes": HASHES, "march_labeled_rows": len(external),
            "march_exact_unique_before_redaction": len({text for _, text, _ in external}),
            "july_exact_unique_overlap_before_redaction": len(exact_originals), "exclusions": dict(screened),
            "held_out_bangla": len(test), "training_originals": len(train),
            "screen": "Normalized exact overlap and character-5-gram Jaccard >= 0.85 against all July texts and retained March texts",
            "independence_limit": "Related publication and no verified incident IDs; same incidents with differently worded reports may remain",
            "model": "Frozen CivicAI logistic regression" if include_release else "Character 3-5-gram multinomial Naive Bayes",
            "tasks": scores}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("march", "july", "splits", "output"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--release-model", action="store_true")
    parser.add_argument("--manifest", type=Path, help="Optional row references without complaint text")
    args = parser.parse_args()
    report = evaluate(args.march, args.july, args.splits, args.release_model, args.manifest)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
