import json
import re
from threading import BoundedSemaphore
from fastapi import HTTPException
from ..ml.predict import ARTIFACTS
from .civic_triage import normalize_report, ROMAN

slot = BoundedSemaphore(1)


def standardize(value, language):
    if language != "English":
        result = normalize_report(value)
        if language == "Banglish":
            import avro
            result = re.sub(r"[A-Za-z]+", lambda m: str(avro.parse(m[0])), result)
        return result
    path = ARTIFACTS / "english-bangla"
    if not (path/"model/model.bin").exists():
        raise HTTPException(503,"English to Bangla model unavailable")
    if not slot.acquire(blocking=False):
        raise HTTPException(429,"Translation is busy")
    try:
        import ctranslate2
        import sentencepiece as sp
        tokenizer = sp.SentencePieceProcessor(model_file=str(path/"sentencepiece.model"))
        model = ctranslate2.Translator(str(path/"model"),device="cpu",compute_type="int8",intra_threads=2)
        parts = [piece.strip() for piece in re.split(r"(?<=[.!?])\s+|\n+", value) if piece.strip()]
        encoded = [tokenizer.encode(piece,out_type=str) for piece in parts]
        metadata = json.loads((path/"metadata.json").read_text())
        prefix = metadata.get("target_prefix")
        args = {"target_prefix":[[prefix] for _ in parts]} if prefix else {}
        output = model.translate_batch(encoded, beam_size=2, max_decoding_length=320, **args)
        translations = []
        for sentence in output:
            pieces = sentence.hypotheses[0][1:] if prefix else sentence.hypotheses[0]
            translations.append("".join(pieces).replace("▁", " ").strip())
        return " ".join(translations)
    finally:
        slot.release()
