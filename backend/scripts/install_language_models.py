"""Install versioned language models at image build time; inference stays local."""
import hashlib
import json
import shutil
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from urllib.request import urlopen


def download(url, target):
    for attempt in range(3):
        try:
            with urlopen(url,timeout=120) as source, target.open("wb") as dest:
                shutil.copyfileobj(source,dest)
            return
        except OSError:
            if attempt == 2: raise
            time.sleep(2**attempt)


root = Path(sys.argv[1])
whisper = root/"whisper"
whisper.mkdir(parents=True,exist_ok=True)
base = "https://huggingface.co/Systran/faster-whisper-tiny/resolve/d90ca5fe260221311c53c58e660288d3deb8d356/"
for name in ("model.bin","tokenizer.json","config.json","vocabulary.txt","README.md"):
    download(base+name+"?download=true", whisper/name)
target = root/"english-bangla"
target.mkdir(exist_ok=True)
with tempfile.TemporaryDirectory() as temp:
    archive = Path(temp)/"en-bn.zip"
    download("https://huggingface.co/TiberiuCristianLeon/Argostranslate/resolve/40bb9c0cbfbd77da002f137bdcc790e178a157b8/translate-en_bn-1_9.argosmodel?download=true",archive)
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != "2b70f590df0170315323442816391552519b6f0d3aa6c2d1184b562a682465a7":
            raise RuntimeError("Translation archive failed verification")
    with zipfile.ZipFile(archive) as files:
        for entry in files.namelist():
            bits = Path(entry).parts
            if len(bits)<2 or entry.endswith("/"): continue
            name = bits[-1]
            if bits[-2]=="model" and (name.endswith(".json") or name in ("model.bin","shared_vocabulary.txt","source_vocabulary.txt","target_vocabulary.txt")):
                dest = target/"model"/name
            elif name in ("sentencepiece.model","metadata.json","LICENSE","README.md"):
                dest = target/name
            else:
                continue
            dest.parent.mkdir(exist_ok=True)
            with files.open(entry) as inp, dest.open("wb") as out:
                shutil.copyfileobj(inp,out)
if not (target/"model/model.bin").is_file() or not (target/"sentencepiece.model").is_file():
    raise RuntimeError("Missing translation weights or tokenizer")

hashes = {}
for folder in (whisper, target):
    for path in folder.rglob("*"):
        if path.is_file():
            with path.open("rb") as stream:
                hashes[path.relative_to(root).as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
(Path(__file__).resolve().parents[1] / "app/ml/language-release.json").write_text(json.dumps(hashes))
