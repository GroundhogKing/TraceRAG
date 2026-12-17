"""Fetch pinned, checksum-verified ONNX weights for local inference."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import hashlib
import requests

MODELS = {"bge-small-zh-v1.5":"75c43b069aac4d136ba6bc1122f995fedcfd2781",
          "bge-reranker-base":"280bcc27a84e0b898c251e06fddb25171bd9b101"}

def fetch(name):
    revision = MODELS[name]
    root = Path(__file__).resolve().parent / "data/models" / name
    root.mkdir(parents=True, exist_ok=True)
    base = "https://huggingface.co/"
    repo = "Xenova/" + name
    meta = requests.get(f"{base}api/models/{repo}/revision/{revision}?blobs=true", timeout=30).json()
    for file in ["tokenizer.json","onnx/model_quantized.onnx"]:
        item = next(i for i in meta["siblings"] if i["rfilename"] == file)
        target = root / Path(file).name
        tmp = target.with_suffix(".part")
        digest = hashlib.sha256() if "lfs" in item else hashlib.sha1(f"blob {item['size']}\0".encode())
        expected = item["lfs"]["sha256"] if "lfs" in item else item["blobId"]
        print(name,file,item["size"],expected,flush=True)
        if target.exists():
            with target.open("rb") as src:
                check = digest.copy()
                for block in iter(lambda: src.read(1048576), b""):
                    check.update(block)
                if check.hexdigest() == expected:
                    continue
        with requests.get(f"{base}{repo}/resolve/{revision}/{file}",stream=True,timeout=90) as r:
            if r.status_code != 200:
                raise RuntimeError(f"{name} HTTP {r.status_code}")
            with tmp.open("wb") as out:
                for block in r.iter_content(1048576):
                    digest.update(block)
                    out.write(block)
        if digest.hexdigest() != expected:
            raise ValueError("Checksum mismatch")
        tmp.replace(target)
        print("Saved",target,flush=True)

if __name__ == "__main__":
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(fetch, MODELS))
