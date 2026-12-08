import argparse
from pathlib import Path

import numpy as np
from tokenizers import Tokenizer

from backend.app.ml.evidence_match import PROMPTS, normalize, session


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("models", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    tokenizer = Tokenizer.from_file(str(args.models / "tokenizer.json"))
    encoder = session(args.models / "text_model_quantized.onnx")
    inputs = {value.name for value in encoder.get_inputs()}
    embeddings = []
    for prompts in PROMPTS.values():
        for prompt in prompts:
            text = tokenizer.encode(prompt)
            tokens = {"input_ids": np.array([text.ids], dtype=np.int64),
                      "attention_mask": np.array([text.attention_mask], dtype=np.int64)}
            result = encoder.run(["text_embeds"], {key: value for key, value in tokens.items() if key in inputs})[0]
            embeddings.append(result[0])
    np.save(args.output, normalize(np.asarray(embeddings, dtype=np.float32)), allow_pickle=False)


if __name__ == "__main__":
    main()
