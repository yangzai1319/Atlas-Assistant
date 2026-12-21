"""Tests for tiered memory (L0/L1/temporal), hybrid recall budget, and context compaction."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.harness.context_guard import truncate_tool_output


def test_l0_vault_and_temporal_supersede_recall(client: TestClient, auth_headers: dict[str, str]) -> None:
    # 1. Read and update L0 core document
    r = client.get("/api/v1/memory/core", headers=auth_headers)
    assert r.status_code == 200
    assert "PROFILE" in r.json()["docs"]

    upd = client.put(
        "/api/v1/memory/core/PREFERENCES",
        headers=auth_headers,
        json={"content": "# Preferences\n- 科研汇报先给结论再给数据表。"},
    )
    assert upd.status_code == 200
    assert "先给结论" in upd.json()["content"]

    # 2. Add old fact, then supersede it with updated fact
    old = client.post(
        "/api/v1/memory/facts",
        headers=auth_headers,
        json={
            "title": "TCAD 仿真网格策略",
            "content": "旧方案使用 20nm 均匀网格，收束速度较慢。",
            "scope": "research",
            "tags": ["tcad", "mesh"],
        },
    ).json()["fact"]

    new = client.post(
        "/api/v1/memory/facts",
        headers=auth_headers,
        json={
            "title": "TCAD 仿真网格策略（已更新）",
            "content": "新方案采用局部加密网格（沟道区 5nm），速度提升 2.4x。",
            "scope": "research",
            "tags": ["tcad", "mesh"],
            "supersede_fact_id": old["fact_id"],
        },
    ).json()["fact"]

    # Active recall must return new fact and exclude superseded fact
    res = client.get(
        "/api/v1/memory/search",
        params={"q": "TCAD 网格", "scope": "research", "max_tokens": 300},
        headers=auth_headers,
    )
    assert res.status_code == 200
    body = res.json()
    ids = [item["fact_id"] for item in body["items"]]
    assert new["fact_id"] in ids
    assert old["fact_id"] not in ids
    assert body["used_tokens"] <= 300


def test_context_guard_auto_compaction_and_tool_spill(
    client: TestClient,
    auth_headers: dict[str, str],
    tmp_path: Path,
) -> None:
    # Oversized tool output spills cleanly to artifact file
    big_log = "SIM_ITERATION_OK " * 400
    spilled = truncate_tool_output(big_log, artifacts_dir=tmp_path / "art", max_chars=400, label="sim")
    assert spilled["truncated"] is True
    assert Path(spilled["artifact_path"]).exists()
    assert len(spilled["text"]) < len(big_log)

    # Context soft limit is set low (120 tokens) in fixture -> posting long text triggers auto-compaction
    lane = client.post(
        "/api/v1/lanes",
        headers=auth_headers,
        json={"lane_type": "chat", "title": "压缩测试泳道"},
    ).json()["lane"]

    long_prompt = "请帮我检查 DRAM 单粒子效应仿真收束情况并给出参数建议。" * 25
    turn = client.post(
        f"/api/v1/lanes/{lane['lane_id']}/messages",
        headers=auth_headers,
        json={"content_md": long_prompt},
    )
    assert turn.status_code == 200
    budget = turn.json()["context_budget"]
    assert budget["compacted"] is True
    assert budget["flushed_fact_id"] is not None

    refreshed = client.get(f"/api/v1/lanes/{lane['lane_id']}/messages", headers=auth_headers).json()["lane"]
    assert refreshed["compaction_count"] >= 1
    assert refreshed["codex_thread_id"] == ""  # Rotated so next turn opens a fresh slim thread
