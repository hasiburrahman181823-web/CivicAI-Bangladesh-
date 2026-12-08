import hashlib
import shutil
import sys
from pathlib import Path
from urllib.request import urlopen

REVISION = "6b7c523703ae26e39be4b03774966f8571c7f523"
SHA256 = "583fd1110a514667812fee7d684952aaf82a99b959760c8d7dca7e0ab9839299"
FILENAME = "vision_model_quantized.onnx"

directory = Path(sys.argv[1])
directory.mkdir(parents=True, exist_ok=True)
target = directory / FILENAME
temporary = target.with_suffix(".part")
with urlopen(f"https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/{REVISION}/onnx/{FILENAME}?download=true",
             timeout=120) as source, temporary.open("wb") as output:
    shutil.copyfileobj(source, output)
with temporary.open("rb") as downloaded:
    if hashlib.file_digest(downloaded, "sha256").hexdigest() != SHA256:
        raise SystemExit("Evidence vision model checksum does not match")
temporary.replace(target)
