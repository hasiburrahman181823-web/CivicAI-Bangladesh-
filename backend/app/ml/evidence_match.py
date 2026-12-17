import math
from collections import Counter
from functools import lru_cache
from pathlib import Path
from threading import BoundedSemaphore

import numpy as np
from PIL import Image, ImageOps

from .predict import ARTIFACTS
from .visual_triage import EXTRA_PROMPTS, features as triage_vectors
from .road_gate import good_road_probability, parameters as road_parameters

PROMPTS = {
    "Road": (
        "a photo documenting a pothole, a crack or broken pavement on a public road",
        "a photo of damaged asphalt or a broken sidewalk",
        "a photo of damaged or barricaded road infrastructure obstructing traffic",
    ),
    "Water": (
        "a photo documenting a flooded street or urban waterlogging",
        "a photo of cars and pedestrians wading through standing rainwater on a flooded city street",
        "a photo of floodwater covering a city road after heavy rain",
        "a photo of a blocked storm drain, overflowing sewer, or broken water pipe",
        "a photo of a water leak from a pipe or a broken public water tap",
    ),
    "Waste": (
        "a photo of a pile of uncollected garbage on a street",
        "a photo documenting overflowing public trash bins or illegal dumping",
        "a photo of scattered litter, rubbish bags and municipal waste",
    ),
    "Electricity": (
        "a photo documenting damaged power lines, exposed electrical wires or a utility pole",
        "a photo of a broken or unlit public streetlight",
        "a photo of a broken electricity meter, electrical transformer or utility box",
    ),
    "unrelated": (
        "a photo of a person, selfie, face, group portrait or pet",
        "a screenshot, document, drawing, text, chart, or a blank image",
        "a photo of food, a household item, clothing or a product",
        "a photo of a landscape, trees, river, lake or beach without an infrastructure problem",
        "a photo of a healthy paved road, a car, or a clean indoor scene",
    ),
}

PROMPTS.update(EXTRA_PROMPTS)

MATCH_MARGIN = 0.018
MIN_SIMILARITY = 0.21
slot = BoundedSemaphore(1)
MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)


class ModelUnavailable(RuntimeError):
    pass


def normalize(vectors):
    return vectors / np.maximum(np.linalg.norm(vectors, axis=-1, keepdims=True), 1e-12)


def session(path):
    import onnxruntime as ort

    ort.disable_telemetry_events()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    options.enable_cpu_mem_arena = False
    return ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])


@lru_cache(maxsize=1)
def classifier():
    path = ARTIFACTS / "evidence-clip" / "vision_model_quantized.onnx"
    if not path.is_file():
        raise ModelUnavailable("Evidence model weights are missing")
    features = np.load(Path(__file__).with_name("evidence-prompts.npy"), allow_pickle=False)
    return session(path), np.vstack((features, triage_vectors()[:sum(map(len, EXTRA_PROMPTS.values()))]))


def label_frame(image):
    encoder, features = classifier()
    crop = ImageOps.fit(image.convert("RGB"), (224, 224), method=Image.Resampling.BICUBIC)
    pixels = (np.asarray(crop, dtype=np.float32) / 255 - MEAN) / STD
    vector = encoder.run(["image_embeds"], {"pixel_values": np.ascontiguousarray(pixels.transpose(2, 0, 1)[None])})[0]
    similarities = (normalize(vector) @ features.T)[0]
    scores = {}
    offset = 0
    for label, prompts in PROMPTS.items():
        scores[label] = float(similarities[offset:offset + len(prompts)].max())
        offset += len(prompts)
    first, second = sorted(scores, key=scores.get, reverse=True)[:2]
    road_score = scores["Road"]
    # Require visual Road similarity before the trained head resolves a prompt tie.
    road_candidate = road_score >= 0.24 and road_score >= scores[first] - 0.02
    if first == "Road" or road_candidate:
        good_probability = good_road_probability(normalize(vector)[0])
        if good_probability >= road_parameters()[2]:
            return "unrelated"
        if road_candidate and good_probability < 0.2:
            return "Road"
    if scores[first] < MIN_SIMILARITY or scores[first] - scores[second] < MATCH_MARGIN:
        return None
    return first


def evidence_decision(frames, category, *, minimum_frames=1):
    labels = Counter(label_frame(frame) for frame in frames)
    count = sum(labels.values())
    if count < minimum_frames:
        return "uncertain"
    if labels[category] >= math.ceil(count * 0.6):
        return "match"
    other = next((label for label, votes in labels.items() if label not in (category, None) and votes > count / 2), None)
    return other or "uncertain"
