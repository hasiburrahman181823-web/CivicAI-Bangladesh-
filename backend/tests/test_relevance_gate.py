"""Regression tests for wrong-category image acceptance and safe abstention."""
import numpy as np
import pytest
from PIL import Image

from backend.app.ml import evidence_match as match
from backend.app.ml import relevance_gate as gate


def fake_image_scores(monkeypatch, winner, runner=None):
    vector = np.zeros((1, 512), dtype=np.float32)
    vector[0, 0] = 1
    features = np.zeros((sum(map(len, match.PROMPTS.values())), 512), dtype=np.float32)
    offset = 0
    for label, prompts in match.PROMPTS.items():
        features[offset:offset + len(prompts), 0] = .35 if label == winner else .1
        if label == runner:
            features[offset:offset + len(prompts), 0] = .345
        offset += len(prompts)

    class Encoder:
        def run(self, *args):
            return [vector]

    monkeypatch.setattr(match, "classifier", lambda: (Encoder(), features))
    return Image.new("RGB", (224, 224), "grey")


@pytest.mark.parametrize("category", ["Road", "Waste"])
def test_prompt_match_requires_supervised_confirmation(monkeypatch, category):
    image = fake_image_scores(monkeypatch, category)
    monkeypatch.setattr(match, "confirms", lambda *args: False)
    assert match.label_frame(image) is None
    monkeypatch.setattr(match, "confirms", lambda label, vector: label == category)
    assert match.label_frame(image) == category


def test_ambiguous_two_supervised_matches_are_not_promoted(monkeypatch):
    image = fake_image_scores(monkeypatch, "Road", "Waste")
    monkeypatch.setattr(match, "confirms", lambda *args: True)
    assert match.label_frame(image) is None


def test_water_does_not_use_unsupported_supervised_gate(monkeypatch):
    image = fake_image_scores(monkeypatch, "Water")
    monkeypatch.setattr(match, "confirms", lambda *args: pytest.fail("Water has no trained relevance gate"))
    assert match.label_frame(image) == "Water"


@pytest.mark.parametrize("vector", [np.zeros(10), np.full(512, np.nan)])
def test_relevance_gate_refuses_invalid_embeddings(vector):
    with pytest.raises(ValueError, match="Invalid image embedding"):
        gate.confirms("Road", vector)
