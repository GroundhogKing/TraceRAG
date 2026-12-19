"""Ranking metrics use document fingerprints and chunk numbers, never filenames."""
from math import log2
from statistics import fmean

METRICS = ("Recall", "Precision", "Hit Rate", "MRR", "NDCG")


def dcg(grades):
    return sum((2**grade - 1) / log2(rank + 1) for rank, grade in enumerate(grades, 1))


def scores(relevant, ranking, k):
    """An unreturned position or repeated result contributes zero gain."""
    if not relevant or k < 1:
        raise ValueError("测试需要有效的标准证据与正整数 K。")
    seen = set()
    grades = []
    for key in ranking[:k]:
        grades.append(0 if key in seen else relevant.get(key, 0))
        seen.add(key)
    hits = [i for i, g in enumerate(grades, 1) if g > 0]
    ideal = sorted(relevant.values(), reverse=True)[:k]
    return dict(zip(METRICS, (
        len(hits) / len(relevant), len(hits) / k, float(bool(hits)),
        1 / hits[0] if hits else 0.0, dcg(grades) / dcg(ideal)
    )))


def result_at(row, k):
    """Legacy experiments stored a single ranking for all K values."""
    return row["by_k"][str(k)] if "by_k" in row else row


def summary(rows, k):
    valid = [r for r in rows if not r.get("error")]
    if not valid:
        return {}
    values = {name: fmean(r["scores"][str(k)][name] for r in valid) for name in METRICS}
    return dict(values, ms=fmean(result_at(r, k)["ms"] for r in valid), count=len(valid))
