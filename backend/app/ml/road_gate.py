"""Conservative road-evidence check trained on two Bangladesh road archives."""
import json
from functools import lru_cache
from pathlib import Path

import numpy as np


@lru_cache(maxsize=1)
def parameters():
    data = json.loads(Path(__file__).with_name("road_gate.json").read_text(encoding="utf-8"))
    return (np.asarray(data["coef"], dtype=np.float32),
            float(data["intercept"]), float(data["good_reject_threshold"]))


def good_road_probability(embedding):
    coef, intercept, threshold = parameters()
    vector = np.asarray(embedding, dtype=np.float32).reshape(-1)
    if vector.shape != coef.shape:
        raise ValueError("Road evidence embedding has the wrong dimension")
    damage_logit = float(vector @ coef + intercept)
    good_probability = 1 / (1 + np.exp(np.clip(damage_logit, -30, 30)))
    return float(good_probability)


def clearly_good_road(embedding):
    return good_road_probability(embedding) >= parameters()[2]

