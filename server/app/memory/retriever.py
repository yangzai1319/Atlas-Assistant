"""Hybrid long-term memory retriever (FTS5 BM25 + local semantic vector + temporal RRF + budget packer)."""

from __future__ import annotations

import hashlib
import math
import re
from typing import Any

from app.config import Settings
from app.db.repository import Repository
from app.memory.vault_sync import estimate_tokens

VECTOR_DIM = 96
TOKEN_PATTERN = re.compile(r"[a-zA-Z0-9_]+|[\u4e00-\u9fff]")


def compute_local_embedding(text: str, dim: int = VECTOR_DIM) -> list[float]:
    """Deterministic zero-dependency character/word n-gram hashed embedding for CPU-only hybrid search."""
    vec = [0.0] * dim
    raw = text.lower()
    tokens = TOKEN_PATTERN.findall(raw)
    grams: list[str] = list(tokens)
    for i in range(len(tokens) - 1):
        grams.append(f"{tokens[i]}_{tokens[i + 1]}")
    if not grams:
        return vec
    for gram in grams:
        digest = hashlib.blake2b(gram.encode("utf-8"), digest_size=8).digest()
        bucket = int.from_bytes(digest[:4], "little") % dim
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[bucket] += sign
    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0:
        vec = [round(v / norm, 5) for v in vec]
    return vec


def cosine_similarity(a: list[float] | None, b: list[float] | None) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b))


class MemoryRetriever:
    """Performs temporal, scope-aware hybrid retrieval packed within a strict token budget."""

    def __init__(self, repo: Repository, settings: Settings) -> None:
        self.repo = repo
        self.settings = settings

    async def remember(
        self,
        *,
        title: str,
        content: str,
        scope: str = "global",
        tier: str = "L1",
        tags: list[str] | None = None,
        source_ref: str | None = None,
        confidence: float = 0.9,
        supersede_fact_id: str | None = None,
    ) -> dict[str, Any]:
        emb = compute_local_embedding(f"{title}\n{content}\n{' '.join(tags or [])}")
        return await self.repo.add_memory_fact(
            title=title,
            content=content,
            scope=scope,
            tier=tier,
            tags=tags,
            source_ref=source_ref,
            embedding=emb,
            confidence=confidence,
            supersede_fact_id=supersede_fact_id,
        )

    async def recall(
        self,
        query: str,
        *,
        scope: str | None = None,
        contact_id: str | None = None,
        max_tokens: int | None = None,
        include_superseded: bool = False,
        top_k: int = 12,
    ) -> dict[str, Any]:
        budget = max_tokens or self.settings.recall_max_tokens
        all_facts = await self.repo.list_memory_facts(active_only=not include_superseded, limit=300)
        fact_map = {f["fact_id"]: f for f in all_facts}

        # Filter by scope / contact preference if requested
        allowed_scopes: set[str] | None = None
        if scope or contact_id:
            allowed_scopes = {"global"}
            if scope:
                allowed_scopes.add(scope)
            if contact_id:
                allowed_scopes.add(f"contact:{contact_id}")

        # 1. BM25 FTS5 ranking
        fts_hits = await self.repo.fts_search_memory(query, limit=40)
        fts_ranks: dict[str, int] = {}
        for idx, (fid, _rank) in enumerate(fts_hits, start=1):
            if fid in fact_map:
                fts_ranks[fid] = idx

        # 2. Vector semantic ranking
        q_emb = compute_local_embedding(query)
        vec_scores: list[tuple[str, float]] = []
        for fid, fact in fact_map.items():
            if allowed_scopes is not None and fact["scope"] not in allowed_scopes:
                continue
            emb = fact["embedding"] or compute_local_embedding(f"{fact['title']}\n{fact['content']}")
            sim = cosine_similarity(q_emb, emb)
            if sim > 0.05 or fid in fts_ranks:
                vec_scores.append((fid, sim))
        vec_scores.sort(key=lambda pair: pair[1], reverse=True)
        vec_ranks = {fid: idx for idx, (fid, _) in enumerate(vec_scores, start=1)}

        # 3. Reciprocal Rank Fusion + scope/temporal boost
        rrf_k = 60.0
        scored: list[tuple[float, dict[str, Any]]] = []
        candidate_ids = set(fts_ranks.keys()) | set(vec_ranks.keys())
        if not candidate_ids and not query.strip():
            candidate_ids = set(list(fact_map.keys())[:top_k])

        for fid in candidate_ids:
            fact = fact_map.get(fid)
            if not fact:
                continue
            if allowed_scopes is not None and fact["scope"] not in allowed_scopes:
                continue
            score = 0.0
            if fid in fts_ranks:
                score += 1.2 / (rrf_k + fts_ranks[fid])
            if fid in vec_ranks:
                score += 1.0 / (rrf_k + vec_ranks[fid])
            if contact_id and fact["scope"] == f"contact:{contact_id}":
                score *= 1.45
            if fact["valid_until"] is not None:
                score *= 0.25  # Penalize superseded historical facts
            score *= 0.5 + 0.5 * float(fact["confidence"])
            scored.append((score, fact))

        scored.sort(key=lambda pair: pair[0], reverse=True)

        # 4. Pack strictly within token budget
        packed: list[dict[str, Any]] = []
        used_tokens = 0
        for score, fact in scored[:top_k]:
            snippet = f"[{fact['fact_id']}|{fact['scope']}] {fact['title']}: {fact['content']}"
            cost = estimate_tokens(snippet) + 8
            if used_tokens + cost > budget and packed:
                break
            used_tokens += cost
            packed.append(
                {
                    "fact_id": fact["fact_id"],
                    "tier": fact["tier"],
                    "scope": fact["scope"],
                    "title": fact["title"],
                    "content": fact["content"],
                    "tags": fact["tags"],
                    "source_ref": fact["source_ref"],
                    "valid_from": fact["valid_from"],
                    "valid_until": fact["valid_until"],
                    "score": round(score, 5),
                }
            )

        return {
            "query": query,
            "budget_tokens": budget,
            "used_tokens": used_tokens,
            "items": packed,
        }
