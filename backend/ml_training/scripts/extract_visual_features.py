"""Cache CLIP image embeddings from a labelled ZIP without extracting its images."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
from zipfile import ZipFile

import numpy as np
from PIL import Image, ImageOps

from backend.app.ml.evidence_match import MEAN, STD, classifier, normalize


def image_array(blob):
    with Image.open(io.BytesIO(blob)) as source:
        crop = ImageOps.fit(ImageOps.exif_transpose(source).convert("RGB"), (224, 224),
                            method=Image.Resampling.BICUBIC)
        pixels = (np.asarray(crop, dtype=np.float32) / 255 - MEAN) / STD
        return np.ascontiguousarray(pixels.transpose(2, 0, 1))


def records(source):
    names = sorted(name for name in source.namelist()
                   if name.lower().endswith((".jpg", ".jpeg", ".png", ".webp")))
    for name in names:
        parts = name.split("/")
        split = next((part for part in parts if part in ("train", "val", "test")), "unsplit")
        label = parts[parts.index(split) + 1] if split != "unsplit" else parts[0]
        yield name, split, label


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--batch", type=int, default=16)
    parser.add_argument("--shard", type=int, default=256)
    args = parser.parse_args()
    if args.batch < 1 or args.shard < args.batch:
        parser.error("batch must be positive and shard must be at least batch")
    args.output.mkdir(parents=True, exist_ok=True)
    encoder, _ = classifier()
    with ZipFile(args.archive) as source:
        entries = list(records(source))
        manifest = {"archive": args.archive.name, "images": len(entries),
                    "labels": sorted({label for _, _, label in entries}),
                    "embedding_model": "evidence-clip/vision_model_quantized.onnx"}
        (args.output / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        for offset in range(0, len(entries), args.shard):
            shard = args.output / f"part_{offset // args.shard:04d}.npz"
            if shard.is_file():
                print(f"cached {shard.name}", flush=True)
                continue
            subset = entries[offset:offset + args.shard]
            features, hashes = [], []
            for start in range(0, len(subset), args.batch):
                batch = subset[start:start + args.batch]
                blobs = [source.read(name) for name, _, _ in batch]
                images = np.stack([image_array(blob) for blob in blobs])
                vectors = encoder.run(["image_embeds"], {"pixel_values": images})[0]
                features.append(normalize(vectors))
                hashes.extend(hashlib.sha256(blob).hexdigest() for blob in blobs)
            temporary = shard.with_suffix(".partial")
            with temporary.open("wb") as output:
                np.savez_compressed(output, vectors=np.vstack(features),
                                    paths=np.array([name for name, _, _ in subset]),
                                    splits=np.array([split for _, split, _ in subset]),
                                    labels=np.array([label for _, _, label in subset]),
                                    sha256=np.array(hashes))
            os.replace(temporary, shard)
            print(f"saved {shard.name}: {len(subset)}", flush=True)


if __name__ == "__main__":
    main()
