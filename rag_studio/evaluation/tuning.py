"""Local hill climbing and grid search with a held-out comparison."""
from contextlib import closing
from dataclasses import asdict, replace
from itertools import product
import json
from threading import Event
from time import perf_counter

from ..llm import WorkspaceError
from ..models import EMBEDDING_MODEL, RERANKER_MODEL
from ..retrieval import plan, retrieve
from .benchmark import digest
from .experiments import prepare_dataset, dumps
from .metrics import METRICS, scores

WEIGHTS = tuple(range(11))  # integer tenths
CONSTANTS = (0, 5, 10, 20, 30, 60, 90, 120)
CUTOFFS = tuple(range(1, 9))


def grid(base, weights=WEIGHTS, constants=CONSTANTS, cutoffs=CUTOFFS, reranks=(False, True)):
    if not all((weights, constants, cutoffs, reranks)):
        return []
    if not (set(weights) <= set(WEIGHTS) and set(constants) <= set(CONSTANTS)
            and set(cutoffs) <= set(CUTOFFS) and set(reranks) <= {False, True}):
        raise ValueError("调优参数超出搜索范围")
    preferred = min(constants, key=lambda c: (abs(c - 60), c))
    options = []
    for w, c, k, rerank in product(weights, constants, cutoffs, reranks):
        # With multiple queries even one retrieval route may fuse several rankings.
        if w in (0, 10) and not base.multi and c != preferred:
            continue
        options.append(replace(base, method="hybrid", bm25_weight=w/10, dense_weight=(10-w)/10,
                               rrf_c=c, k=k, rerank=rerank))
    return options


def split(valid, benchmark):
    if len(valid) < 5:
        return valid, []
    # On the bundled full set this holds out one of each five questions per document and type.
    def order(item):
        q = item[0]
        return (q["category"], q["id"][:3] if benchmark else "", digest(q["id"]))
    ordered = sorted(valid, key=order)
    return [item for i, item in enumerate(ordered, 1) if i % 5], ordered[4::5]


def baseline_index(options):
    return min(range(len(options)), key=lambda i: (
        abs(options[i].k - 5), not options[i].rerank, abs(options[i].bm25_weight - .5),
        abs(options[i].rrf_c - 60)))


class SearchControl:
    """UI requests are acknowledged between retrievals on the worker thread."""

    def __init__(self, notify):
        self.pause = Event()
        self.finish = Event()
        self.notify = notify


def neighbors(options, index):
    """One step on a selected axis, including the collapsed single-route endpoints."""
    current = options[index]
    lookup = {o: i for i, o in enumerate(options)}
    for axis in ("bm25_weight", "rrf_c", "k", "rerank"):
        choices = sorted({getattr(o, axis) for o in options})
        pos = choices.index(getattr(current, axis))
        for step in (pos - 1, pos + 1):
            if not 0 <= step < len(choices):
                continue
            value = choices[step]
            change = {axis: value}
            if axis == "bm25_weight":
                change["dense_weight"] = round(1 - value, 1)
                if value in (0, 1) and not current.multi:
                    change["rrf_c"] = next(o.rrf_c for o in options if o.bm25_weight == value)
            candidate = replace(current, **change)
            if candidate in lookup:
                yield lookup[candidate]


def tune(workspace, store, dataset, options, objective, stop, progress, *, method="hill", control=None):
    if not options or objective not in METRICS or method not in ("hill", "grid"):
        raise WorkspaceError("请选择搜索算法、优化指标和搜索范围。")
    workspace, snapshot, meta, valid, skipped = prepare_dataset(workspace, store, dataset, stop)
    if stop.is_set():
        return None
    if not valid:
        raise WorkspaceError("没有可用的标注问题，请检查资料索引和证据。")
    train, holdout = split(valid, meta)
    baseline = baseline_index(options)
    started = perf_counter()
    last_update = 0
    paused = 0
    values = {}
    caches = {}
    control = control or SearchControl(lambda state: None)

    def rank(i):
        opt = options[i]
        return (-values[i][objective], opt.k, opt.rerank, abs(opt.bm25_weight - .5), abs(opt.rrf_c - 60), i)

    def checkpoint(i, done, total, phase, partial=None):
        nonlocal last_update, paused
        now = perf_counter()
        if done == 0 or now - last_update >= .2:
            progress(done, total, f"{phase} · 已评估 {len(values)} 组 · 本组 {done}/{total} 题")
            last_update = now
        if control.pause.is_set() and not stop.is_set():
            best = min(values, key=rank) if values else None
            state = dict(phase=phase, done=done, total=total, completed=len(values), objective=objective,
                         current=asdict(options[i]), partial=partial,
                         best=asdict(options[best]) if best is not None else None,
                         score=values[best][objective] if best is not None else None)
            control.notify(state)
            while control.pause.is_set() and not control.finish.is_set() and not stop.wait(.05):
                pass
            paused += perf_counter() - now
        return not (stop.is_set() or control.finish.is_set())

    def evaluate(i, items, phase):
        sums = dict.fromkeys(METRICS, 0.0)
        opt = options[i]
        for number, (q, grades) in enumerate(items):
            partial = sums[objective] / number if number else None
            if not checkpoint(i, number, len(items), phase, partial):
                return None
            if q["id"] not in caches:
                caches[q["id"]] = plan(workspace, q["question"], (), opt, False), {}
            prepared, cache = caches[q["id"]]
            sources, *_ = retrieve(workspace, q["question"], None, (), opt, False,
                                   prepared=prepared, cache=cache, capture=False)
            ranking = [(s.document_id, s.chunk) for s in sources]
            for name, value in scores(grades, ranking, opt.k).items():
                sums[name] += value
        return {m: v / len(items) for m, v in sums.items()}

    current = baseline
    pending = [baseline]
    if method == "grid":
        pending.extend(i for i in range(len(options)) if i != baseline)
    rounds = 0
    while pending:
        phase = f"爬山 · 第 {rounds} 轮" if method == "hill" else f"网格 · 共 {len(options)} 组"
        if not rounds and method == "hill":
            phase = "爬山 · 起点"
        for i in pending:
            metrics = evaluate(i, train, phase)
            if metrics is None:
                break
            values[i] = metrics
            if not checkpoint(i, len(train), len(train), phase, metrics[objective]):
                break
        if stop.is_set():
            return None
        if control.finish.is_set() or method == "grid":
            break
        best = min(pending, key=rank)
        if rounds and values[best][objective] <= values[current][objective]:
            break
        current = best
        rounds += 1
        pending = [i for i in neighbors(options, current) if i not in values]

    if not values:
        return None
    caches.clear()
    order = sorted(values, key=rank)
    winner = order[0]
    check = {}
    if holdout and not control.finish.is_set():
        for i in dict.fromkeys((winner, baseline)):
            metrics = evaluate(i, holdout, "留出验证")
            if metrics is None or not checkpoint(i, len(holdout), len(holdout), "留出验证"):
                break
            check[i] = metrics
    if stop.is_set():
        return None
    early = control.finish.is_set()
    if early:
        check.clear()
    rows = [dict(options=asdict(options[i]), metrics=values[i], validation=check.get(i)) for i in order]
    result = dict(rows=rows, baseline=order.index(baseline), objective=objective,
                  method=method, space=len(options), early=early,
                  dataset=snapshot["name"], fingerprint=digest(snapshot["questions"]),
                  corpus=meta["corpus"] if meta else None, embedding=EMBEDDING_MODEL, reranker=RERANKER_MODEL,
                  train=[q["id"] for q, _ in train], holdout=[q["id"] for q, _ in holdout],
                  skipped=skipped, seconds=perf_counter()-started-paused)
    with closing(store.connect()) as db, db:
        key = db.execute("INSERT INTO tuning_runs(dataset,objective,result) VALUES(?,?,?)",
                         (snapshot["name"], objective, dumps(result))).lastrowid
    progress(1, 1, "调优完成")
    return key


def history(store):
    with closing(store.connect()) as db:
        return db.execute("""SELECT id, dataset, objective, datetime(created,'localtime') AS stamp
                             FROM tuning_runs ORDER BY id DESC""").fetchall()


def read_run(store, key):
    with closing(store.connect()) as db:
        row = db.execute("SELECT result FROM tuning_runs WHERE id=?", (key,)).fetchone()
    return json.loads(row[0])


def delete_run(store, key):
    with closing(store.connect()) as db, db:
        db.execute("DELETE FROM tuning_runs WHERE id=?", (key,))
