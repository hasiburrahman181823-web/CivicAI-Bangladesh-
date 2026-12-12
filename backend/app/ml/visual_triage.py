"""Zero-shot visual extent estimates. Scores describe a photo, not incident severity."""
import json
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

EXTRA_PROMPTS = {
    "Gas": ["a damaged public gas service pipe or a broken gas meter", "an excavated damaged gas pipeline"],
    "Fire": ["visible flames burning a building or a street", "heavy smoke and flames at a building fire"],
    "Safety": ["a damaged public entrance after a break-in", "a violent incident or street robbery"],
}
EXTENT_PROMPTS = {
    "Low": ["a small isolated patch of minor infrastructure damage", "a small amount of litter or water on an otherwise usable street"],
    "Medium": ["localized visible infrastructure damage partially blocking a road", "a moderately flooded street with some access remaining"],
    "High": ["widespread severe destruction or a collapsed road that blocks all access", "an entire street flooded or engulfed in flames"],
}


@lru_cache(maxsize=1)
def features():
    data = json.loads(Path(__file__).with_name("visual_triage_vectors.json").read_text())
    return np.asarray(data, dtype=np.float32)


def extent(image, classifier, normalize, mean, std):
    encoder, _ = classifier()
    crop = ImageOps.fit(image.convert("RGB"), (224,224), method=Image.Resampling.BICUBIC)
    pixels = (np.asarray(crop,dtype=np.float32)/255-mean)/std
    vector = encoder.run(["image_embeds"], {"pixel_values":np.ascontiguousarray(pixels.transpose(2,0,1)[None])})[0]
    scores = (normalize(vector) @ features()[-6:].T)[0].reshape(3,2).max(axis=1)
    ranked = np.argsort(scores)
    if scores[ranked[-1]] < .20 or scores[ranked[-1]] - scores[ranked[-2]] < .022:
        return "uncertain"
    return list(EXTENT_PROMPTS)[ranked[-1]]
