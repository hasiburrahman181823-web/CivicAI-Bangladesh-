import argparse
import csv
import json
from pathlib import Path

from sklearn.feature_extraction.text import CountVectorizer
from sklearn.linear_model import LogisticRegression


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("dataset", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    splits = {row["row_id"]: row["split"] for row in rows(args.dataset / "splits.csv")}
    samples = {}
    for column, filename in [("banglish", "banglish_derived.csv"), ("english", "english_derived_rebuilt.csv")]:
        samples[column] = {row["row_id"]: row[column] for row in rows(args.dataset / filename) if row[column].strip()}
    ids = sorted(samples["banglish"].keys() & samples["english"].keys() & splits.keys())

    def partition(test):
        ids_in_split = [key for key in ids if (splits[key] == "test") == test and
                        (test or splits[key] == "train")]
        return ([samples[column][key] for key in ids_in_split for column in samples],
                [label for _ in ids_in_split for label in (1, 0)])

    train_text, train_labels = partition(False)
    test_text, test_labels = partition(True)
    vectorizer = CountVectorizer(analyzer="char_wb", ngram_range=(2, 4), max_features=2200, binary=True)
    model = LogisticRegression(max_iter=300, random_state=0)
    model.fit(vectorizer.fit_transform(train_text), train_labels)
    print(f"{len(train_labels)} training samples, {len(test_labels)} held-out samples, "
          f"{model.score(vectorizer.transform(test_text), test_labels):.1%} accuracy on derived text")
    weights = {gram: round(float(model.coef_[0][i]), 4) for gram, i in sorted(vectorizer.vocabulary_.items())}
    args.output.write_text(json.dumps({"bias": round(float(model.intercept_[0]), 4), "weights": weights},
                                      ensure_ascii=True, separators=(",", ":")) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
