"""混合检索引擎：Qdrant 向量库（语义检索）+ Jieba BM25（全文关键词）+ 精确匹配双模式。

支持两种 Qdrant 运行形态（与小梦 V2 一致）：
- 本地持久化目录：QDRANT_URL 留空，自动落盘到 DATA_DIR/qdrant（免 Docker、单机即用）
- 独立 Qdrant 服务：设置 QDRANT_URL=http://127.0.0.1:6333
"""
import hashlib
import logging
import re
import threading
from dataclasses import dataclass
from pathlib import Path

import jieba
import numpy as np
from rank_bm25 import BM25Okapi

from ..config import settings

log = logging.getLogger(__name__)
jieba.setLogLevel(60)
_PUNCT = re.compile(r"^[\W_]+$")
_STOP = {"的", "了", "和", "与", "或", "在", "是", "有", "及", "后", "时", "中", "对", "按", "并", "可", "能"}


def tokenize(text: str) -> list[str]:
    return [t.lower() for t in jieba.lcut_for_search(text or "")
            if t.strip() and not _PUNCT.match(t) and t not in _STOP]


def case_text(case, module_path: str) -> str:
    steps = "；".join(
        f"{s.get('step', '')}" + (f"→{s.get('expected', '')}" if s.get("expected") else "")
        for s in (case.steps or [])
    )
    captions = "；".join(a.caption for a in (case.attachments or []) if a.caption)
    parts = [f"模块:{module_path}", f"标题:{case.title}", f"关键字:{case.keywords}",
             f"版本:{case.version or ''}", f"需求:{case.requirement_ids or ''}",
             f"前置:{case.precondition}", f"步骤与预期:{steps}", f"类型:{case.case_type}"]
    if captions:
        parts.append(f"附件截图:{captions}")
    return "\n".join(p for p in parts if not p.endswith(":"))[:4000]


def text_hash(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()


@dataclass
class Doc:
    id: int
    zentao_id: str
    library_id: int
    module_id: int | None
    module_path: str
    case_type: str
    stage: str
    source: str
    priority: int
    status: str
    version: str
    title: str
    keywords: str
    precondition: str
    steps_lines: list[str]
    req_bug: str
    tokens: list[str]
    full_lower: str
    has_vec: bool = False


def make_snippet(doc: Doc, query: str) -> str:
    """提取最相关的前置/步骤摘要（优先命中查询词的步骤行）。"""
    terms = [t.lower() for t in re.split(r"\s+", query.strip()) if len(t.strip()) >= 2]
    if not terms:
        terms = [t for t in tokenize(query) if len(t) >= 2]
    candidates = ([f"前置：{doc.precondition}"] if doc.precondition else []) + doc.steps_lines
    if terms and candidates:
        scored = sorted(
            enumerate(candidates),
            key=lambda iv: (-sum(1 for t in terms if t in iv[1].lower()), iv[0]),
        )
        if any(t in scored[0][1].lower() for t in terms):
            picked = [iv[1] for iv in scored[:2]]
            return " ｜ ".join(p.replace("\n", " ") for p in picked)[:180]
    base = doc.steps_lines[:2] or ([f"前置：{doc.precondition}"] if doc.precondition else [])
    return "；".join(p.replace("\n", " ") for p in base)[:180]


class SearchIndex:
    def __init__(self):
        self.docs: dict[int, Doc] = {}
        self._lock = threading.RLock()
        self._dirty = True
        self._bm25: BM25Okapi | None = None
        self._ids: list[int] = []
        self._qdrant = None
        self._qdrant_key: str = ""
        self._vec_dim: int | None = None

    # ---------- Qdrant 连接管理 ----------
    def _client(self):
        target = settings.QDRANT_URL.strip() or f"path:{Path(settings.DATA_DIR) / 'qdrant'}"
        if self._qdrant is not None and self._qdrant_key == target:
            return self._qdrant
        try:
            from qdrant_client import QdrantClient
        except ImportError:
            return None
        if self._qdrant is not None:
            try:
                self._qdrant.close()
            except Exception:  # noqa: BLE001
                pass
        if settings.QDRANT_URL.strip():
            self._qdrant = QdrantClient(url=settings.QDRANT_URL.strip(), timeout=15)
        else:
            qpath = Path(settings.DATA_DIR) / "qdrant"
            qpath.mkdir(parents=True, exist_ok=True)
            self._qdrant = QdrantClient(path=str(qpath))
        self._qdrant_key = target
        self._detect_collection_dim()
        return self._qdrant

    def _detect_collection_dim(self) -> None:
        if self._qdrant is None:
            return
        col = settings.QDRANT_COLLECTION
        try:
            if self._qdrant.collection_exists(col):
                info = self._qdrant.get_collection(col)
                self._vec_dim = info.config.params.vectors.size
            else:
                self._vec_dim = None
        except Exception as e:  # noqa: BLE001
            log.warning("qdrant inspect failed: %s", e)
            self._vec_dim = None

    def _ensure_collection(self, dim: int) -> bool:
        client = self._client()
        if client is None:
            return False
        from qdrant_client import models as qm
        col = settings.QDRANT_COLLECTION
        if self._vec_dim != dim:
            if client.collection_exists(col):
                info = client.get_collection(col)
                if info.config.params.vectors.size != dim:
                    log.info("Recreating Qdrant collection %s (%s -> %s)",
                             col, info.config.params.vectors.size, dim)
                    client.delete_collection(col)
                else:
                    self._vec_dim = dim
                    return True
            client.create_collection(
                collection_name=col,
                vectors_config=qm.VectorParams(size=dim, distance=qm.Distance.COSINE),
            )
            self._vec_dim = dim
        return True

    def _payload(self, d: Doc) -> dict:
        return {
            "library_id": d.library_id,
            "module_id": d.module_id if d.module_id is not None else -1,
            "case_type": d.case_type,
            "stage": d.stage,
            "source": d.source,
            "priority": d.priority,
            "status": d.status,
            "version": d.version,
        }

    # ---------- 写入 ----------
    def upsert(self, case, module_path: str, sync_qdrant: bool = True) -> np.ndarray | None:
        text = case_text(case, module_path)
        steps_lines = [
            f"{i}. {s.get('step', '')}" + (f" → {s.get('expected', '')}" if s.get("expected") else "")
            for i, s in enumerate(case.steps or [], 1)
            if s.get("step") or s.get("expected")
        ]
        steps_joined = "\n".join(steps_lines)
        captions = " ".join(a.caption for a in (case.attachments or []) if a.caption)
        req_bug = f"{case.requirement_ids or ''} {case.prd_doc or ''} {case.design_doc or ''} {case.bug_ids or ''}".strip()
        full_lower = (f"#{case.id} {case.zentao_id or ''} {case.title} {case.keywords or ''} "
                      f"{module_path} {case.precondition or ''} {steps_joined} {captions} {req_bug}").lower()
        # 标题与关键词加权，提升精准词排序
        weighted_tokens = (tokenize(case.title) * 3
                           + tokenize(f"{case.keywords or ''} {module_path}") * 2
                           + tokenize(f"{case.precondition or ''} {steps_joined} {captions}"))
        vec = None
        if case.embedding and case.embed_hash == text_hash(text):
            vec = np.frombuffer(case.embedding, dtype=np.float32).copy()
        doc = Doc(
            id=case.id, zentao_id=case.zentao_id or "", library_id=case.library_id,
            module_id=case.module_id, module_path=module_path, case_type=case.case_type,
            stage=case.stage or "", source=case.source or "", priority=case.priority,
            status=case.status, version=case.version or "", title=case.title,
            keywords=case.keywords or "", precondition=case.precondition or "",
            steps_lines=steps_lines, req_bug=req_bug, tokens=weighted_tokens,
            full_lower=full_lower, has_vec=vec is not None,
        )
        with self._lock:
            self.docs[case.id] = doc
            self._dirty = True
            if vec is not None and sync_qdrant:
                self._upsert_qdrant_batch([(doc, vec)])
        return vec

    def set_vectors_batch(self, items: list[tuple[int, np.ndarray]]) -> None:
        with self._lock:
            pairs = []
            for cid, vec in items:
                doc = self.docs.get(cid)
                if doc is not None:
                    doc.has_vec = True
                    pairs.append((doc, vec))
            if pairs:
                self._upsert_qdrant_batch(pairs)

    def set_vector(self, case_id: int, vec: np.ndarray) -> None:
        self.set_vectors_batch([(case_id, vec)])

    def _upsert_qdrant_batch(self, pairs: list[tuple[Doc, np.ndarray]]) -> None:
        if not pairs:
            return
        dim = int(pairs[0][1].shape[0])
        if not self._ensure_collection(dim):
            return
        from qdrant_client import models as qm
        points = [
            qm.PointStruct(id=doc.id, vector=vec.astype(np.float32).tolist(), payload=self._payload(doc))
            for doc, vec in pairs if vec.shape[0] == dim
        ]
        if points:
            self._client().upsert(collection_name=settings.QDRANT_COLLECTION, points=points)

    def remove(self, case_id: int) -> None:
        with self._lock:
            if self.docs.pop(case_id, None):
                self._dirty = True
            client = self._client()
            if client is not None and self._vec_dim is not None:
                from qdrant_client import models as qm
                try:
                    client.delete(collection_name=settings.QDRANT_COLLECTION,
                                  points_selector=qm.PointIdsList(points=[case_id]))
                except Exception:  # noqa: BLE001
                    pass

    def _rebuild(self) -> None:
        self._ids = list(self.docs)
        corpus = [self.docs[i].tokens or ["_"] for i in self._ids]
        self._bm25 = BM25Okapi(corpus) if corpus else None
        self._dirty = False

    # ---------- 过滤 ----------
    def _allowed(self, d: Doc, f: dict) -> bool:
        if f.get("library_id") and d.library_id != f["library_id"]:
            return False
        if f.get("module_ids") is not None and d.module_id not in f["module_ids"]:
            return False
        if f.get("case_type") and d.case_type != f["case_type"]:
            return False
        if f.get("stage") and f["stage"] not in d.stage.split(","):
            return False
        if f.get("source") and d.source != f["source"]:
            return False
        if f.get("priority") and d.priority not in f["priority"]:
            return False
        if f.get("status") and d.status not in f["status"]:
            return False
        if f.get("version") and d.version != f["version"]:
            return False
        if f.get("requirement_ids") and f["requirement_ids"].lower() not in d.req_bug.lower():
            return False
        if f.get("exclude_id") and d.id == f["exclude_id"]:
            return False
        return True

    def _qdrant_filter(self, f: dict):
        from qdrant_client import models as qm
        must, must_not = [], []
        if f.get("library_id"):
            must.append(qm.FieldCondition(key="library_id", match=qm.MatchValue(value=int(f["library_id"]))))
        if f.get("module_ids") is not None:
            mids = [int(m) for m in f["module_ids"] if m is not None]
            if not mids:
                return None  # 空子树
            must.append(qm.FieldCondition(key="module_id", match=qm.MatchAny(any=mids)))
        if f.get("case_type"):
            must.append(qm.FieldCondition(key="case_type", match=qm.MatchValue(value=f["case_type"])))
        if f.get("source"):
            must.append(qm.FieldCondition(key="source", match=qm.MatchValue(value=f["source"])))
        if f.get("priority"):
            must.append(qm.FieldCondition(key="priority", match=qm.MatchAny(any=[int(p) for p in f["priority"]])))
        if f.get("status"):
            must.append(qm.FieldCondition(key="status", match=qm.MatchAny(any=list(f["status"]))))
        if f.get("version"):
            must.append(qm.FieldCondition(key="version", match=qm.MatchValue(value=f["version"])))
        if f.get("exclude_id"):
            must_not.append(qm.HasIdCondition(has_id=[int(f["exclude_id"])]))
        return qm.Filter(must=must or None, must_not=must_not or None)

    def _query_qdrant(self, query_vec: np.ndarray, filters: dict, limit: int) -> list[tuple[int, float]]:
        client = self._client()
        if client is None or self._vec_dim != int(query_vec.shape[0]):
            return []
        if filters.get("module_ids") is not None and not filters["module_ids"]:
            return []
        qfilter = self._qdrant_filter(filters)
        col = settings.QDRANT_COLLECTION
        vec_list = query_vec.astype(np.float32).tolist()
        try:
            if hasattr(client, "query_points"):
                res = client.query_points(collection_name=col, query=vec_list,
                                          query_filter=qfilter, limit=limit).points
            else:
                res = client.search(collection_name=col, query_vector=vec_list,
                                    query_filter=qfilter, limit=limit)
            return [(int(p.id), float(p.score)) for p in res]
        except Exception as e:  # noqa: BLE001
            log.warning("qdrant query failed: %s", e)
            return []

    # ---------- 精确检索 ----------
    def _search_exact(self, query: str, filters: dict, top_k: int) -> list[dict]:
        q = query.strip()
        if not q:
            return []
        m = re.fullmatch(r"#(\d{1,9})", q)
        if m:
            num = int(m.group(1))
            out = []
            for d in self.docs.values():
                if (d.id == num or d.zentao_id == str(num)) and self._allowed(d, filters):
                    out.append({"id": d.id, "score": 1.0, "hits": ["id"], "similarity": None,
                                "keyword_rel": 1.0, "snippet": make_snippet(d, q)})
            return out[:top_k]

        terms = [t.lower() for t in re.split(r"\s+", q) if t.strip()]
        scored = []
        for d in self.docs.values():
            if not self._allowed(d, filters):
                continue
            if not all(t in d.full_lower for t in terms):
                continue
            hits = []
            rank_score = 0
            if any(t == str(d.id) or t == d.zentao_id for t in terms):
                hits.append("id")
                rank_score += 100
            t_low = d.title.lower()
            title_hits = sum(1 for t in terms if t in t_low)
            if title_hits:
                hits.append("title")
                rank_score += (30 if title_hits == len(terms) else 0) + 10 * title_hits
            kw_low = f"{d.keywords} {d.module_path}".lower()
            if any(t in kw_low for t in terms):
                hits.append("keyword")
                rank_score += 6
            body_low = (d.precondition + "\n" + "\n".join(d.steps_lines)).lower()
            if any(t in body_low for t in terms):
                hits.append("steps")
                rank_score += 3
            scored.append((rank_score, d.id, hits or ["exact"], d))
        scored.sort(key=lambda x: (-x[0], -x[1]))
        top_s = scored[0][0] if scored else 1
        return [{"id": cid, "score": round(sc / max(top_s, 1), 4), "hits": hits,
                 "similarity": None, "keyword_rel": round(sc / max(top_s, 1), 3),
                 "snippet": make_snippet(d, q)} for sc, cid, hits, d in scored[:top_k]]

    # ---------- 语义模糊混合检索 ----------
    def search(self, query: str, filters: dict, top_k: int = 50,
               query_vec: np.ndarray | None = None, mode: str = "fuzzy", pool: int = 100) -> list[dict]:
        with self._lock:
            if self._dirty:
                self._rebuild()
            if mode == "exact":
                return self._search_exact(query, filters, top_k)

            channels: dict[int, dict] = {}
            q_strip = query.strip()
            q_lower = q_strip.lower()

            # 1) ID 直达：#123 或纯数字
            m = re.fullmatch(r"#?(\d{1,9})", q_strip)
            if m:
                num = int(m.group(1))
                if num in self.docs and self._allowed(self.docs[num], filters):
                    channels[num] = {"rrf": 2.0, "hits": ["id"]}

            # 2) Qdrant 向量语义召回（主权重，解决表述差异）
            if query_vec is not None:
                vec_hits = self._query_qdrant(query_vec, filters, max(pool, top_k))
                # 过滤掉 stage 在 payload 中需复核的项
                vec_hits = [(cid, sim) for cid, sim in vec_hits
                            if cid in self.docs and self._allowed(self.docs[cid], filters)]
                if vec_hits:
                    top_sim = vec_hits[0][1]
                    # BGE 中文余弦基线约 0.45，结合相对第一名窗口裁剪长尾噪音
                    min_sim = max(0.46 if query_vec.shape[0] <= 1024 else 0.30, top_sim - 0.16)
                    for rank, (cid, sim) in enumerate(vec_hits):
                        if sim < min_sim or rank >= pool:
                            break
                        c = channels.setdefault(cid, {"rrf": 0.0, "hits": []})
                        c["rrf"] += 1.6 / (30 + rank) + 0.35 * max(sim - 0.4, 0.0)
                        c["hits"].append("semantic")
                        c["similarity"] = round(sim, 3)

            # 3) BM25 全文关键词召回（补充专有名词、报表编号、错误码）
            q_tokens = tokenize(q_strip)
            if self._bm25 and q_tokens:
                scores = self._bm25.get_scores(q_tokens)
                order = np.argsort(-scores)
                top_allowed_bm25 = 0.0
                rank = 0
                for idx in order:
                    sc = float(scores[idx])
                    if sc <= 0 or rank >= pool:
                        break
                    cid = self._ids[idx]
                    if not self._allowed(self.docs[cid], filters):
                        continue
                    if rank == 0:
                        top_allowed_bm25 = sc
                    elif sc < top_allowed_bm25 * 0.22:
                        break
                    c = channels.setdefault(cid, {"rrf": 0.0, "hits": []})
                    c["rrf"] += 1.0 / (45 + rank)
                    if "keyword" not in c["hits"]:
                        c["hits"].append("keyword")
                    c["bm25"] = sc
                    rank += 1

            # 4) 连续短语命中加分
            if len(q_lower) >= 2:
                for cid, c in channels.items():
                    d = self.docs[cid]
                    if q_lower in d.title.lower():
                        c["rrf"] += 0.18
                    elif q_lower in d.full_lower:
                        c["rrf"] += 0.08

            ranked = sorted(channels.items(), key=lambda kv: (-kv[1]["rrf"], -kv[0]))[:top_k]
            top_bm25 = max((v.get("bm25", 0) for v in channels.values()), default=0) or 1
            return [{
                "id": cid,
                "score": round(v["rrf"], 4),
                "hits": v["hits"],
                "similarity": v.get("similarity"),
                "keyword_rel": round(v.get("bm25", 0) / top_bm25, 3),
                "snippet": make_snippet(self.docs[cid], q_strip),
            } for cid, v in ranked if cid in self.docs]

    def stats(self) -> dict:
        with self._lock:
            q_points = 0
            client = self._client()
            if client is not None and self._vec_dim is not None:
                try:
                    q_points = client.count(collection_name=settings.QDRANT_COLLECTION, exact=True).count
                except Exception:  # noqa: BLE001
                    q_points = 0
            return {
                "docs": len(self.docs),
                "with_vector": sum(d.has_vec for d in self.docs.values()),
                "qdrant_points": q_points,
                "vector_dim": self._vec_dim,
                "vector_store": f"qdrant({settings.QDRANT_URL.strip() or 'local'})" if client else "memory",
            }


index = SearchIndex()
