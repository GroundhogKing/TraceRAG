"""Run retrieval-only experiments on an immutable copy of the reviewed questions."""
from collections import defaultdict
from contextlib import closing
from dataclasses import asdict, replace
from itertools import product
import json
from time import perf_counter

from ..llm import WorkspaceError
from ..retrieval import Options, plan, retrieve
from ..models import EMBEDDING_MODEL
from .benchmark import experiment_workspace, digest
from .metrics import scores

STRATEGIES = {
    "纯向量": Options(False, False, False, method="dense"),
    "纯 BM25": Options(False, False, False, method="bm25"),
}
for flags in product((False, True), repeat=3):
    features = [label for label, enabled in zip(("改写", "多查询", "重排"), flags) if enabled]
    STRATEGIES["混合" + "".join(" + " + f for f in features)] = Options(*flags)


def calls_per_question(strategies):
    return len({(o.rewrite, o.multi) for name in strategies
                if (o := STRATEGIES[name]).multi or o.rewrite})


def normalize(text):
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


def resolve(workspace, questions, stop):
    """Relocate unchanged text if a chunk moved. Skip partial or ambiguous labels."""
    documents = {e["document_id"] for q in questions for e in q["evidence"]}
    index = {}
    for doc in documents:
        if stop.is_set():
            return [], []
        locations = defaultdict(list)
        for source in workspace.chunks(doc):
            locations[normalize(source.text)].append(source.chunk)
        index[doc] = locations
    valid, skipped = [], []
    for q in questions:
        grades = {}
        reason = "" if q["evidence"] else "未标注证据"
        for e in q["evidence"]:
            doc = e["document_id"]
            matches = index[doc].get(normalize(e["text"]), [])
            if e["chunk"] in matches:
                chunk = e["chunk"]
            elif len(matches) == 1:
                chunk = matches[0]
            else:
                reason = "文档不在资料库" if not index[doc] else "证据已变化或位置不唯一"
                break
            if (doc, chunk) in grades:
                reason = "多条证据指向同一片段"
                break
            grades[doc, chunk] = e["relevance"]
        if reason:
            skipped.append(dict(id=q["id"], question=q["question"], reason=reason))
        else:
            valid.append((q, grades))
    return valid, skipped


def dumps(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def history(store):
    with closing(store.connect()) as db:
        return db.execute("""SELECT id,name,dataset_name,datetime(created,'localtime') AS time,
            status,total,(SELECT count(*) FROM experiment_results WHERE experiment=e.id) AS done
            FROM experiments e ORDER BY id DESC""").fetchall()


def report(store, experiment):
    with closing(store.connect()) as db:
        info = db.execute("SELECT * FROM experiments WHERE id=?", (experiment,)).fetchone()
        if not info:
            raise ValueError("测试不存在")
        config = json.loads(info["config"])
        groups = {name: [] for name in config["strategies"]}
        for row in db.execute("SELECT strategy,result FROM experiment_results WHERE experiment=? ORDER BY rowid",
                              (experiment,)):
            groups[row["strategy"]].append(json.loads(row["result"]))
        return dict(info), config, groups


def delete_experiment(store, experiment):
    with closing(store.connect()) as db, db:
        db.execute("DELETE FROM experiments WHERE id=?", (experiment,))


def evaluate_one(workspace, q, grades, opts, ks, online, plans, cache, stop):
    # Share the exact same queries across reranking variants, including planning cost.
    flags = (opts.rewrite, opts.multi)
    if flags not in plans:
        started = perf_counter()
        prepared = plan(workspace, q["question"], (), opts, online)
        plans[flags] = prepared, (perf_counter() - started) * 1000
    prepared, planning_ms = plans[flags]
    if online and any(flags) and prepared[1] != workspace.config.label:
        raise WorkspaceError("模型查询优化失败，未使用本地回退结果。")
    row = dict(planning_ms=planning_ms, queries=prepared[0], by_k={}, scores={})
    for k in ks:
        if stop.is_set():
            return None
        sources, trace, start, end = retrieve(workspace, q["question"], None, (), replace(opts, k=k),
                                              False, prepared=prepared, cache=cache)
        ranking = [(s.document_id, s.chunk) for s in sources]
        hits = [dict(name=s.name, doc=s.document_id, chunk=s.chunk, relevance=grades.get(key, 0))
                for s, key in zip(sources, ranking)]
        # Charge each strategy for shared work, including its original inference time.
        row["by_k"][str(k)] = dict(hits=hits, path=trace.get("path"),
                                    ms=(end-start)*1000 + planning_ms + trace["reused_ms"],
                                    reused_ms=trace["reused_ms"], reused_pairs=trace["reused_pairs"])
        row["scores"][str(k)] = scores(grades, ranking, k)
    return row


def prepare_dataset(workspace, store, dataset, stop):
    snapshot = store.snapshot(dataset)
    meta = store.benchmark(dataset)
    if meta:
        if digest(snapshot["questions"]) != meta["questions_sha256"]:
            raise WorkspaceError("基准题集已变化，请重新加载。")
        workspace, meta = experiment_workspace(store, workspace.config, meta)
    valid, skipped = resolve(workspace, snapshot["questions"], stop)
    if meta and skipped:
        raise WorkspaceError("基准证据与索引不一致，已停止测试。")
    return workspace, snapshot, meta, valid, skipped


def run_experiment(workspace, store, dataset, name, strategies, ks, online, stop, progress, *, fusion=None):
    if not name.strip() or not strategies or not ks or not all(1 <= k <= 8 for k in ks):
        raise WorkspaceError("请填写测试名称，选择策略与 Top K。")
    ks = sorted(set(ks))
    options = {}
    for strategy in strategies:
        base = STRATEGIES[strategy]
        if base.method == "hybrid" and fusion:
            base = replace(base, bm25_weight=fusion.bm25_weight, dense_weight=fusion.dense_weight,
                           rrf_c=fusion.rrf_c)
        options[strategy] = replace(base, k=max(ks))
    online = bool(online and calls_per_question(strategies))
    if online:
        workspace.config.validate()
    workspace, snapshot, meta, valid, skipped = prepare_dataset(workspace, store, dataset, stop)
    if stop.is_set():
        return None
    total = len(valid) * len(options)
    config = dict(embedding=EMBEDDING_MODEL, benchmark=meta, ks=ks, rerank_threshold=None,
                  candidate_limits={str(k): Options(k=k).candidate_limit for k in ks},
                  strategies={s: asdict(o) for s, o in options.items()},
                  planner=workspace.config.label if online else "本地规则", skipped=skipped,
                  documents=[asdict(doc) for doc in workspace.library()],
                  questions=[dict(q, mapped=[[doc, chunk, g] for (doc, chunk), g in grades.items()])
                             for q, grades in valid])
    with closing(store.connect()) as db:
        with db:
            exp = db.execute("""INSERT INTO experiments(name,dataset_name,status,config,total)
                VALUES(?,?,'未完成',?,?)""", (name.strip(), snapshot["name"], dumps(config), total)).lastrowid
        done = failures = 0
        status = "已完成" if valid else "无有效问题"
        detail = ""
        order = list(options)
        for i, (q, grades) in enumerate(valid):
            plans, cache = {}, {}
            # Rotate execution order so one strategy does not always run first.
            offset = i % len(order)
            for strategy in order[offset:] + order[:offset]:
                if stop.is_set():
                    break
                progress(done, total, strategy)
                if stop.is_set():
                    break
                try:
                    row = evaluate_one(workspace, q, grades, options[strategy], ks, online, plans, cache, stop)
                    if row is None:
                        break
                except Exception as exc:
                    message = str(exc) if isinstance(exc, WorkspaceError) else type(exc).__name__
                    row = dict(error=message)
                    failures += 1
                row["id"] = q["id"]
                with db:
                    db.execute("INSERT INTO experiment_results VALUES(?,?,?,?)", (exp, q["id"], strategy, dumps(row)))
                done += 1
            if stop.is_set():
                break
        if failures:
            status = "部分失败" if failures < done else "全部失败"
            detail = f"{failures} 次检索失败，未计入均值。"
        if done < total:
            status = "已取消"
        with db:
            db.execute("UPDATE experiments SET status=?, details=? WHERE id=?", (status, detail, exp))
        return exp
