"""Train the intake scope fallback with BanglaPSG derivatives and synthetic variants.

BanglaPSG (Rahman et al., V1), CC BY 4.0, doi:10.17632/w6c4zx5t2s.1.
The English and Banglish rows are derived from that dataset. Split by original row ID.
"""
import argparse
import csv
import json
import unicodedata
from pathlib import Path

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score

from backend.app.privacy import redact_contact
from backend.ml_training.scripts.evaluate_external_banglapsg import read_rows


BACKEND = Path(__file__).resolve().parents[2]
PUBLIC = {"Road", "Water", "Waste", "Electricity"}


def normalize(text):
    return unicodedata.normalize("NFKC", redact_contact(text)).casefold()


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def prepare(directory):
    english = {row["row_id"]: row["english"] for row in rows(directory / "english_derived_rebuilt.csv")}
    native = {str(index): text for index, text, _ in
              read_rows(directory / "BanglaPSG-Grievance-Dataset.xlsx", "july")}
    splits = {"train": [], "test": []}
    for row in rows(directory / "banglish_derived.csv"):
        if row["split"] not in splits:
            continue
        category = row["category"] if row["category"] in PUBLIC else "Other"
        for text in (row["banglish"], english.get(row["row_id"]), native.get(row["row_id"])):
            if text and text.strip():
                splits[row["split"]].append((normalize(text), category, 1))
    splits["train"].extend((normalize(row["text"]), row["category"], 14)
                           for row in rows(BACKEND / "ml_training/data/scope_examples.csv"))
    return splits


def train(directory, output):
    splits = prepare(directory)
    texts, categories, weights = zip(*splits["train"], strict=True)
    vectorizer = TfidfVectorizer(analyzer="char", ngram_range=(2, 4), max_features=2300,
                                min_df=2, sublinear_tf=True)
    features = vectorizer.fit_transform(texts)
    classifier = LogisticRegression(C=6, max_iter=750, random_state=42)
    classifier.fit(features, categories, sample_weight=weights)
    held_text, held_category, _ = zip(*splits["test"], strict=True)
    predictions = classifier.predict(vectorizer.transform(held_text))
    print(f"Training examples: {len(texts)}. Held-out examples: {len(held_text)}. "
          f"Macro-F1: {f1_score(held_category, predictions, average='macro'):.4f}.")

    head = {
        "labels": classifier.classes_.tolist(),
        "tokens": vectorizer.get_feature_names_out().tolist(),
        "idf": vectorizer.idf_.round(5).tolist(),
        "weights": classifier.coef_.round(5).tolist(),
        "bias": classifier.intercept_.round(5).tolist(),
    }
    output.write_text(json.dumps(head, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path, help="Directory containing the BanglaPSG derivative CSV files")
    parser.add_argument("--output", type=Path, default=BACKEND / "app/ml/complaint_scope_model.json")
    args = parser.parse_args()
    train(args.dataset, args.output)
