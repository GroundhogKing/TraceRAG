"""Query planning, in-memory BM25 and reciprocal rank fusion."""
import json
import re
import math
from collections import Counter, defaultdict
from dataclasses import dataclass, asdict
from time import perf_counter

from .models import EMBEDDING_MODEL, rerank

METHODS = {"hybrid": "混合检索", "dense": "向量检索", "bm25": "BM25 检索"}
PRESETS = {"快速": (False, False, False), "均衡": (True, False, True), "深度": (True, True, True)}


@dataclass(frozen=True)
class Options:
    rewrite: bool = True
    multi: bool = False
    rerank: bool = True
    k: int = 5
    method: str = "hybrid"
    bm25_weight: float = 1.0
    dense_weight: float = 1.0
    rrf_c: int = 60

    def __post_init__(self):
        if self.method not in METHODS:
            raise ValueError("未知检索方式")
        weights = (self.bm25_weight, self.dense_weight)
        if not all(0 <= w <= 99.99 for w in weights) or not any(weights):
            raise ValueError("权重需在 0 至 99.99 之间，且不能同时为 0")
        if type(self.rrf_c) is not int or not 0 <= self.rrf_c <= 999:
            raise ValueError("RRF 常数需为 0 至 999 的整数")

    @property
    def candidate_limit(self):
        return 2 * self.k

    @property
    def fusion_summary(self):
        return f"加权 RRF   ·   BM25 {self.bm25_weight:g}   ·   向量 {self.dense_weight:g}   ·   C = {self.rrf_c}"

    @property
    def title(self):
        return self.preset + "检索" if self.method == "hybrid" else METHODS[self.method]

    @property
    def preset(self):
        flags = self.rewrite, self.multi, self.rerank
        return next((name for name, values in PRESETS.items() if values == flags), "自定义")


def rrf_term(weight, rank, constant):
    """Contribution of one 1-based rank on one retrieval route."""
    return weight / (constant + rank)


def keywords(text):
    from .engine import terms
    return [t for t in terms(text) if len(t) > 1 or t.isascii()] + re.findall(
        r"[a-z0-9]+(?:[-._/][a-z0-9]+)+", text.lower())


class BM25:
    def __init__(self, records):
        self.docs = {}
        self.postings = defaultdict(list)
        self.lengths = {}
        for meta, body in zip(records["metadatas"], records["documents"]):
            key = meta["document_id"], meta["chunk"]
            self.docs[key] = meta, body
            tokens = keywords(meta["name"] + " " + meta.get("position", "") + " " + body)
            self.lengths[key] = len(tokens)
            for token, count in Counter(tokens).items():
                self.postings[token].append((key, count))
        self.avg = sum(self.lengths.values()) / max(1, len(self.docs)) or 1

    def search(self, query, limit):
        scores = Counter()
        for token in sorted(set(keywords(query))):
            hits = self.postings.get(token, ())
            idf = math.log((len(self.docs) + 1) / (len(hits) + 0.5))
            for key, tf in hits:
                norm = 0.25 + 0.75 * self.lengths[key] / self.avg
                scores[key] += idf * tf * 2.5 / (tf + 1.5 * norm)
        return [key for key, _ in scores.most_common(limit)]


def local_plan(question, history, options):
    query = question
    if options.rewrite:
        query = re.sub(r"^(请问|请帮我查一下|我想知道|能否告诉我)[， ]*", "", question) or question
        if history and re.match(r"^(那|它|这|他|她|还|具体|其中|然后|为什么|多少|多久|谁|what about)", query, re.I):
            query = history[-1][0][:180] + " " + query
    variants = []
    if options.multi:
        synonyms = {"什么时候开始": "开始日期", "什么时候": "时间", "多久": "时长", "内测": "内部测试", "条件": "要求",
                    "开始": "启动", "响应": "处理", "费用": "成本", "提高": "提升", "速度": "性能"}
        expanded = re.sub("|".join(synonyms), lambda m: synonyms[m[0]], query)
        compact = re.sub(r"请问|有哪些|是什么|如何|怎么|的|呢|吗|[？?。，！!]", " ", query).strip()
        compact = re.sub(r"什么时候开始", "开始时间", compact)
        parts = re.split(r"[，、？?]|以及|并且|和", compact)
        variants = [expanded, compact, *(part for part in parts if len(part.strip()) >= 3)]
        if not any(v.strip() and v.strip() != query for v in variants):
            variants.append(f"关于{query}的相关规定与说明")
    return query, variants


def plan(workspace, question, history, options, use_llm):
    primary, variants = local_plan(question, history, options)
    method = "本地规则" if options.rewrite or options.multi else "原始问题"
    if use_llm and (options.rewrite or options.multi):
        instructions = "为资料检索准备查询。保留编号、时间和否定条件。只输出 JSON 对象。"
        instructions += "用字段 query 返回独立检索问题。仅在需要补全指代或消除歧义时改写，原询问已经清晰时逐字保留。" if options.rewrite else "保持原问不变。"
        instructions += "给出两个互补检索问题，字段 variants，字符串数组。" if options.multi else ""
        payload = {"question": question}
        if options.rewrite:
            payload["history"] = [(q[:500], a[:900]) for q, a in history[-3:]]
        try:
            response = workspace.config.invoke([
                ("system", instructions), ("human", json.dumps(payload, ensure_ascii=False))], timeout=35)
            data = json.loads(response.removeprefix("```json").removesuffix("```"))
            new = data.get("query") if options.rewrite else question
            extras = data.get("variants") if options.multi else []
            if not isinstance(new, str) or not new.strip() or not isinstance(extras, list):
                raise ValueError
            if options.multi and not any(isinstance(v, str) and v.strip() for v in extras):
                raise ValueError
            primary, variants = new.strip()[:1500], extras
            method = workspace.config.label
        except Exception:
            method = f"{workspace.config.label} 查询处理失败，已使用本地规则"
    queries = [primary]
    if options.multi:
        for v in [question, *variants]:
            if isinstance(v, str) and v.strip() and v.strip() not in queries:
                queries.append(v.strip()[:1500])
            if len(queries) >= 4:
                break
    return queries, method


def query_steps(trace, method, elapsed):
    """Split a single planning request without counting its duration twice."""
    original = trace["question"]
    queries = trace["queries"]
    cfg = trace["options"]
    rewrite = cfg["rewrite"] and bool(queries)
    multi = cfg["multi"] and bool(queries)
    primary = queries[0] if rewrite else original
    status = ("无可检索资料，保留原询问" if not queries else
              "已关闭，保留原询问" if not rewrite else
              "保留原询问" if primary == original else "已改写")
    first = f"原询问　{original}\n改写后　{primary}" if primary != original else f"原询问　{original}"
    second = ("无可检索资料，未生成" if not queries else
              "已关闭，仅使用主询问" if not multi else
              f"共 {len(queries)} 条检索询问（含主询问）")
    if multi:
        second += "\n" + "\n".join(f"{i}   {q}" for i, q in enumerate(queries, 1))
    if rewrite:
        first += "\n" + method
    elif multi:
        second += "\n" + method
    return [
        dict(title="查询改写", detail=first, status=status, ms=elapsed if rewrite else None,
             timing="两项合计" if rewrite and multi else ""),
        dict(title="多询问生成", detail=second, ms=elapsed if not rewrite else None,
             timing="耗时已计入上一步" if rewrite and multi else "未执行" if not multi else ""),
    ]


def display_steps(trace):
    steps = trace["steps"]
    if steps and steps[0]["title"] == "查询规划":
        old = steps[0]
        method = old["detail"].split("\n", 1)[0].replace("查询规划失败", "查询处理失败")
        return query_steps(trace, method, old["ms"]) + steps[1:]
    return steps


def retrieve(workspace, question, scope, history, options, use_llm, *, prepared=None, cache=None,
             capture=True):
    from .engine import Source, WorkspaceError
    start = last = perf_counter()
    limit = options.candidate_limit
    trace = dict(options=asdict(options), preset=options.preset, question=question, steps=[],
                 candidate_limit=limit, reused_ms=0.0, reused_pairs=0)

    def reuse(key, operation):
        # Only shared inside a single experiment question on a fixed index.
        if cache is None:
            return operation()
        if key in cache:
            value, ms = cache[key]
            trace["reused_ms"] += ms
            if key[0] == "rerank":
                trace["reused_pairs"] += 1
            return value
        before = perf_counter()
        value = operation()
        cache[key] = value, (perf_counter() - before) * 1000
        return value

    def step(title, detail):
        nonlocal last
        now = perf_counter()
        trace["steps"].append(dict(title=title, detail=detail, ms=round((now-last)*1000, 2)))
        last = now

    where = {"document_id": scope} if scope else None
    cache_key = scope
    base = None
    if scope and scope.startswith("kb:"):
        base = workspace.archive.bases().get(scope)
        if not base:
            raise WorkspaceError("知识库已删除，请重新选择检索范围。")
        if not base.documents:
            raise WorkspaceError("知识库为空，请先在资料库中编辑知识库并添加文档。")
        where = {"document_id": {"$in": list(base.documents)}}
        cache_key = (scope, base.documents)
        trace["base_documents"] = list(base.documents)
    method = options.method
    # Single-channel multi-query fusion retains the original equal weights and C.
    params = options if method == "hybrid" else Options()
    stage = "混合检索与加权 RRF 融合" if method == "hybrid" else METHODS[method]
    docs = {}
    dense_only = method == "dense" or not params.bm25_weight
    if dense_only:
        sample = reuse(("sample", scope), lambda: workspace.store.get(
            where=where, limit=1, include=["metadatas"])["metadatas"])
        first = sample[0] if sample else None
    else:
        # A concurrent desktop or MCP search may replace the shared cache.
        snapshot = workspace.sparse
        if snapshot is None or snapshot[0] != cache_key:
            records = workspace.store.get(where=where, include=["documents", "metadatas"])
            snapshot = cache_key, BM25(records)
            workspace.sparse = snapshot
        corpus = snapshot[1]
        docs = corpus.docs
        first = next(iter(docs.values()))[0] if docs else None
    trace["scope"] = base.title if base else (first["name"] if scope and first else "全部资料")
    if not first or not question.strip():
        trace.update(queries=[], dense=0, sparse=0, unique=0, ranks=[])
        trace["steps"].extend(query_steps(trace, "", None))
        step(stage, "无可检索资料")
        step("重排序", "无候选片段")
        return [], trace, start, last
    plan_start = perf_counter()
    queries, planner = prepared or plan(workspace, question, history, options, use_llm)
    trace["queries"] = queries
    last = perf_counter()
    trace["steps"].extend(query_steps(trace, planner, round((last - plan_start) * 1000, 2)))
    fusion = method == "hybrid" or len(queries) > 1
    scores = Counter()
    routes = []
    dense_count = sparse_count = 0
    for query in queries:
        dense = []
        if method != "bm25" and params.dense_weight:
            matches = reuse(("dense", query, limit), lambda: workspace.store.similarity_search_with_score(
                query, k=limit, filter=where))
            for doc, distance in matches:
                meta = doc.metadata
                if 1 - distance >= 0.40:
                    key = meta["document_id"], meta["chunk"]
                    dense.append(key)
                    if dense_only:
                        docs[key] = meta, doc.page_content
        sparse = reuse(("bm25", query, limit), lambda: corpus.search(query, limit)) if not dense_only else []
        dense_count += len(dense)
        sparse_count += len(sparse)
        if capture:
            routes.append((dense, sparse))
        for hits, weight in ((dense, params.dense_weight), (sparse, params.bm25_weight)):
            for rank, key in enumerate(hits, 1):
                if key in docs:
                    scores[key] += rrf_term(weight, rank, params.rrf_c) if fusion else 1
    trace.update(dense=dense_count, sparse=sparse_count, unique=len(scores))
    detail = f"语义 {dense_count} 条  ·  BM25 {sparse_count} 条" if method == "hybrid" else f"命中 {dense_count + sparse_count} 条"
    if method != "hybrid" and fusion:
        stage += "与多查询 RRF 融合"
    detail += f"  →  去重后 {len(scores)} 条  ·  每次每路上限 {limit}"
    if method != "bm25" and params.dense_weight:
        trace["embedding"] = EMBEDDING_MODEL
        detail += f"  ·  {EMBEDDING_MODEL}"
    if method == "hybrid":
        detail += "\n" + params.fusion_summary
    step(stage, detail)
    candidates = [key for key, _ in scores.most_common(limit)]
    ranked = candidates
    logits = {}
    if options.rerank and candidates:
        texts = [docs[c][0]["name"] + "\n" + docs[c][1] for c in candidates]
        if cache is None:
            logits = dict(zip(candidates, rerank(queries[0], texts)))
        else:
            for key, text in zip(candidates, texts):
                logits[key] = reuse(("rerank", queries[0], text), lambda: rerank(queries[0], [text])[0])
        ranked = sorted(candidates, key=logits.get, reverse=True)
    selected = ranked[:options.k]
    detail = ("BGE 交叉编码器" if candidates else "无候选片段") if options.rerank else "关闭，沿用初始排名"
    step("重排序", f"{detail}  ·  {len(candidates)} 个候选  →  选取 {len(selected)} 个")
    if capture:
        # Store each candidate once, in initial order. Route lists point into
        # this order, so multi-query experiments need no duplicate texts.
        order = [key for key, _ in scores.most_common()]
        positions = {key: i for i, key in enumerate(order)}
        trace["path"] = dict(
            documents={key[0]: docs[key][0]["name"] for key in order},
            initial=order, limit=limit,
            routes=[[[positions[key] for key in channel if key in positions]
                     for channel in pair] for pair in routes],
            dense=method != "bm25" and bool(params.dense_weight), sparse=not dense_only,
            rrf=[round(scores[key], 6) for key in order] if fusion else None,
            bge=[round(logits[key], 3) for key in candidates] if options.rerank else None,
            final=[positions[key] for key in ranked])
    sources = []
    trace["ranks"] = []
    for key in selected:
        meta, body = docs[key]
        sources.append(Source.from_record(meta, body))
        trace["ranks"].append(dict(name=meta["name"], chunk=meta["chunk"], before=candidates.index(key)+1,
                                   rrf=round(scores[key], 5) if fusion else None, score=round(logits[key], 3) if logits else None))
    return sources, trace, start, last

