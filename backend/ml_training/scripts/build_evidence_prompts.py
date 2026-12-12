import argparse
import json
from pathlib import Path

import numpy as np
from tokenizers import Tokenizer

from backend.app.ml.evidence_match import PROMPTS, normalize, session
from backend.app.ml.visual_triage import EXTRA_PROMPTS, EXTENT_PROMPTS


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("models", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument('--triage-output', type=Path)
    args = parser.parse_args()
    tokenizer = Tokenizer.from_file(str(args.models / "tokenizer.json"))
    encoder = session(args.models / "text_model_quantized.onnx")
    inputs = {value.name for value in encoder.get_inputs()}
    embeddings = []
    base = [v for k, v in PROMPTS.items() if k not in EXTRA_PROMPTS]
    groups = base + list(EXTRA_PROMPTS.values()) + list(EXTENT_PROMPTS.values())
    for prompts in groups:
        for prompt in prompts:
            text = tokenizer.encode(prompt)
            tokens = {"input_ids": np.array([text.ids], dtype=np.int64),
                      "attention_mask": np.array([text.attention_mask], dtype=np.int64)}
            result = encoder.run(["text_embeds"], {key: value for key, value in tokens.items() if key in inputs})[0]
            embeddings.append(result[0])
    vectors = normalize(np.asarray(embeddings, dtype=np.float32))
    split = sum(map(len, base))
    np.save(args.output, vectors[:split], allow_pickle=False)
    if args.triage_output:
        args.triage_output.write_text(json.dumps(vectors[split:].round(7).tolist()), encoding='utf-8')


if __name__ == "__main__":
    main()
