"""Require supervised evidence before accepting Road or Waste prompt predictions."""
import json
from functools import lru_cache
from pathlib import Path

import numpy as np

ENCODER_SHA256 = "583fd1110a514667812fee7d684952aaf82a99b959760c8d7dca7e0ab9839299"


@lru_cache(maxsize=1)
def parameters():
    data = json.loads(Path(__file__).with_name("relevance_gates.json").read_text(encoding="utf-8"))
    if data.get("encoder_sha256") != ENCODER_SHA256:
        raise ValueError("Image relevance model uses an incompatible encoder")
    parsed = {}
    for category, gate in data["gates"].items():
        coef = np.asarray(gate["coef"], dtype=np.float32)
        intercept, threshold = float(gate["intercept"]), float(gate["threshold"])
        if category not in {"Road", "Waste"} or coef.shape != (512,) or not np.isfinite(coef).all():
            raise ValueError("Invalid image relevance model")
        if not np.isfinite(intercept) or not 0 < threshold < 1:
            raise ValueError("Invalid image relevance threshold")
        parsed[category] = coef, intercept, threshold
    if set(parsed) != {"Road", "Waste"}:
        raise ValueError("Incomplete image relevance model")
    return parsed


def confirms(category, embedding):
    coef, intercept, threshold = parameters()[category]
    vector = np.asarray(embedding, dtype=np.float32).reshape(-1)
    if vector.shape != coef.shape or not np.isfinite(vector).all():
        raise ValueError("Invalid image embedding")
    probability = 1 / (1 + np.exp(-np.clip(float(vector @ coef + intercept), -30, 30)))
    return probability >= threshold
