"""Resume extraction of all new Parquet images using the deployed encoder."""
import hashlib
import json
import re
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq

from backend.app.ml.evidence_match import classifier, normalize
from backend.ml_training.scripts.extract_visual_features import image_array


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("parquet", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    source = pq.ParquetFile(args.parquet)
    names = json.loads(source.schema_arrow.metadata[b"huggingface"])["info"]["features"]["label"]["names"]
    args.output.mkdir(parents=True, exist_ok=True)
    encoder, _ = classifier()
    rows, groups = [], {}
    for batch in source.iter_batches(batch_size=512):
        for row in batch.to_pylist():
            group = re.split(r"\.rf\.", row["image"]["path"] or "")[0]
            if not group:
                group = hashlib.sha256(row["image"]["bytes"]).hexdigest()
            groups.setdefault(group, []).append(row)
    conflicts = 0
    for group, variants in sorted(groups.items()):
        if len({row["label"] for row in variants}) != 1:
            conflicts += 1
            continue
        row = variants[0]
        row["group"] = group
        rows.append(row)
    (args.output / "audit.json").write_text(json.dumps({"raw": source.metadata.num_rows,
        "source_groups": len(groups), "conflicting_groups_excluded": conflicts,
        "representatives": len(rows)}, indent=2), encoding="utf-8")
    print("unique representatives", len(rows), flush=True)
    for index, offset in enumerate(range(0, len(rows), 128)):
        target = args.output / f"part_{index:04d}.npz"
        if target.exists():
            print("cached", index, flush=True)
            continue
        records = rows[offset:offset+128]
        vectors, hashes, paths, labels = [], [], [], []
        for start in range(0, len(records), 16):
            batch_rows = records[start:start + 16]
            pixels = np.stack([image_array(row["image"]["bytes"]) for row in batch_rows])
            vectors.append(normalize(encoder.run(["image_embeds"], {"pixel_values": pixels})[0]))
            for row in batch_rows:
                hashes.append(hashlib.sha256(row["image"]["bytes"]).hexdigest())
                labels.append(names[row["label"]])
                paths.append(row["image"]["path"] or "")
        with target.with_suffix(".partial").open("wb") as handle:
            np.savez_compressed(handle, vectors=np.vstack(vectors), sha256=np.array(hashes),
                                paths=np.array(paths), labels=np.array(labels))
        target.with_suffix(".partial").replace(target)
        print(f"saved {index}: {min((index+1)*128,len(rows))}/{len(rows)}", flush=True)


if __name__ == "__main__":
    main()
