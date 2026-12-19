"""Rebuild the evidence-only v2.1 revision from the frozen v2.0 archive."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "TraceRAG-Bench-Lite-v2.0.zip"
OUTPUT = HERE / "TraceRAG-Bench-Lite-v2.1.zip"
EXPECTED = "98bd4d55687e008a72a402ed22978a285a20a4ece9bcfc674b0b7168b51c4f42"


def build():
    if sha256(SOURCE.read_bytes()).hexdigest() != EXPECTED:
        raise ValueError("请使用原版 v2.0 数据包")
    with ZipFile(SOURCE) as archive:
        files = {p.removeprefix(SOURCE.stem + "/"): archive.read(p) for p in archive.namelist()}

    def load(name):
        return json.loads(files[name + ".json"])

    def save(name, data):
        files[name + ".json"] = (json.dumps(data, ensure_ascii=False) + "\n").encode()

    manifest = load("manifest")
    data = load("questions")
    manifest["version"] = data["version"] = "2.1"
    manifest["previous_sha256"] = EXPECTED
    docs = {d["id"]: files[d["file"]].decode() for d in manifest["documents"]}
    chunks = {(c["source"], c["chunk"]): c for c in map(json.loads, files["chunks.jsonl"].splitlines())}
    labels = load("labels")
    questions = {q["id"]: q for q in data["questions"]}
    review = (HERE / "evidence.tsv").read_text(encoding="utf-8")
    files["evidence.tsv"] = review.encode()
    counts = Counter()
    changed = set()
    for line in review.splitlines()[1:]:
        uid, doc, number, old, new, reason = line.split("\t")
        number, old, new = int(number), int(old), int(new)
        refs = labels[uid]
        anchors = questions[uid]["evidence"]
        key = doc, number
        idx = next((i for i, (d, n, _) in enumerate(refs) if (d, n) == key), None)
        if ((uid, key) in changed or not reason or new not in range(4) or old == new
                or (refs[idx][2] if idx is not None else 0) != old):
            raise ValueError(line)
        changed.add((uid, key))
        if not new:
            refs.pop(idx)
            anchors.pop(idx)
            counts["removed"] += 1
        elif old:
            refs[idx][2] = anchors[idx]["relevance"] = new
            counts["graded"] += 1
        else:
            quote = chunks[key]["text"]
            if docs[doc].count(quote) != 1:
                raise ValueError(f"{uid} 的原文锚点不唯一")
            refs.append([doc, number, new])
            prefix = docs[doc][:docs[doc].index(quote) + len(quote.splitlines()[0])]
            headings = re.findall(r"(?m)^#{1,6} +(.+)", re.sub(r"(?ms)^```.*?^```", "", prefix))
            section = headings[-1].split("{#")[0].strip(" []*")
            anchors.append(dict(document=doc, section=section, quote=quote, relevance=new))
            counts["added"] += 1
    save("manifest", manifest)
    save("questions", data)
    save("labels", labels)
    save("anchors", {uid: q["evidence"] for uid, q in questions.items()})
    for size in load("subsets"):
        name = "datasets/" + size
        dataset = load(name)
        dataset["name"] = dataset["name"].replace("v2.0", "v2.1")
        for row in dataset["questions"]:
            row["evidence"] = [dict(relevance=g, **{k: v for k, v in chunks[d, n].items() if k != "source"})
                               for d, n, g in labels[row["id"]]]
        save(name, dataset)
    files["README.md"] = (files["README.md"].replace(b"v2.0", b"v2.1")
                          + "\n\n仅修订证据，见 evidence.tsv。0 表示未标注。语料来源沿用 v2.0。\n".encode())
    with ZipFile(OUTPUT, "w") as archive:
        for name, content in sorted(files.items()):
            archive.writestr(ZipInfo(OUTPUT.stem + "/" + name), content, compress_type=ZIP_DEFLATED)
    print(len({u for u, _ in changed}), counts, sum(map(len, labels.values())), sha256(OUTPUT.read_bytes()).hexdigest())


if __name__ == "__main__":
    build()
