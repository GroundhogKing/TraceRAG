"""Build the frozen v2.0 package from the two original ZIPs without executing their tools."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

HERE = Path(__file__).resolve().parent
NAME = "TraceRAG-Bench-Lite-v2.0"
SIZES = {"quick_20": "quick_40", "standard_100": "standard_200", "full_200": "full_400"}


def build(semantic):
    inputs = [
        (HERE / "TraceRAG-Bench-Lite-v1.0.zip", "e614d70085dc8d726cdfc6d643680f6f3d83c25818ce6baf7008dda1e48b7bfd"),
        (semantic, "14f2d95860195abf2e181c5f02787585e5c9b67812a9bb12dfb8d992d596fcff"),
    ]
    files, labels, records = {}, {}, {}
    documents, questions, chunks = [], [], []
    subsets = {size: [] for size in SIZES.values()}
    sources = ["# TraceRAG-Bench Lite v2.0\n\nD01–D20 · Kubernetes\n\nD21–D40 · Semantic（原编号加 20）"]
    for index, (path, expected) in enumerate(inputs):
        if sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"输入包指纹不匹配 · {path.name}")

        def renumber(value):
            return f"D{int(value[1:3]) + index * 20:02d}" + value[3:]

        with ZipFile(path) as archive:
            root = next(n.removesuffix("manifest.json") for n in archive.namelist() if n.endswith("/manifest.json"))

            def read(name):
                return archive.read(root + name)

            def load(name):
                return json.loads(read(name + ".json"))

            sources.append(re.sub(r"(?m)^(## )(D\d\d)\b", lambda m: m[1] + renumber(m[2]),
                                  read("SOURCES.md").decode()))
            for name in archive.namelist():
                if name.startswith(root + "licenses/"):
                    files[name[len(root):]] = archive.read(name)
            for old, ids in load("subsets").items():
                subsets[SIZES[old]].extend(map(renumber, ids))
            for d in load("manifest")["documents"]:
                content = read(d["file"])
                d["id"] = renumber(d["id"])
                d["file"] = "documents/" + renumber(Path(d["file"]).name)
                d["subsets"] = {k: [uid for uid in ids if uid[:3] == d["id"]] for k, ids in subsets.items()}
                files[d["file"]] = content
                documents.append(d)
            for q in load("questions")["questions"]:
                q["id"] = renumber(q["id"])
                q["primary_document"] = renumber(q["primary_document"])
                for evidence in q["evidence"]:
                    evidence["document"] = renumber(evidence["document"])
                questions.append(q)
            for uid, refs in load("labels").items():
                labels[renumber(uid)] = [[renumber(doc), n, grade] for doc, n, grade in refs]
            for line in read("chunks.jsonl").splitlines():
                c = json.loads(line)
                c["source"] = renumber(c["source"])
                c["document"] = renumber(c["document"])
                chunks.append(c)
            for row in load("datasets/full_200")["questions"]:
                row["id"] = renumber(row["id"])
                for evidence in row["evidence"]:
                    evidence["document"] = renumber(evidence["document"])
                records[row["id"]] = row

    def encode(value):
        return json.dumps(value, ensure_ascii=False).encode() + b"\n"

    counts = Counter(c["source"] for c in chunks)
    for doc in documents:
        doc["chunks"] = counts[doc["id"]]
    files["manifest.json"] = encode(dict(version="2.0", documents=documents, inputs=[h for _, h in inputs]))
    files["questions.json"] = encode(dict(version="2.0", questions=questions))
    files["anchors.json"] = encode({q["id"]: q["evidence"] for q in questions})
    files["labels.json"] = encode(labels)
    files["subsets.json"] = encode(subsets)
    files["chunks.jsonl"] = b"".join(map(encode, chunks))
    files["SOURCES.md"] = "\n\n".join(sources).encode()
    files["README.md"] = ("# TraceRAG-Bench Lite v2.0\n\n在测试中心选择本 ZIP。三档题量均检索全部 40 篇文档。"
                          "模型辅助标注，可能漏标。来源和许可见 SOURCES.md 与 licenses/。").encode()
    for size, ids in subsets.items():
        files[f"datasets/{size}.json"] = encode(dict(version=2, name=f"TraceRAG-Bench Lite v2.0 · {len(ids)} 题",
                                                     questions=[records[uid] for uid in ids]))
    with ZipFile(HERE / (NAME + ".zip"), "w") as archive:
        for name, data in sorted(files.items()):
            archive.writestr(ZipInfo(NAME + "/" + name), data, compress_type=ZIP_DEFLATED)


if __name__ == "__main__":
    build(Path(sys.argv[1]))
