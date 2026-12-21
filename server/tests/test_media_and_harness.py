"""Tests for chunked media upload, HTTP 206 Range streaming, CSV parsing, WS catch-up, and Codex JSON-RPC."""

from __future__ import annotations

import hashlib
import json

import pytest
import websockets
from fastapi.testclient import TestClient

from app.config import Settings
from app.harness.codex_client import CodexAppServerClient


def test_chunked_upload_parse_and_range_stream(client: TestClient, auth_headers: dict[str, str]) -> None:
    csv_bytes = b"let_mev,q_coll_fc,flip\n1.0,12.4,0\n5.0,48.9,1\n10.0,91.2,1\n"
    expected_sha = hashlib.sha256(csv_bytes).hexdigest()
    chunk_size = 20
    chunks = [csv_bytes[i : i + chunk_size] for i in range(0, len(csv_bytes), chunk_size)]

    init = client.post(
        "/api/v1/media/uploads/init",
        headers=auth_headers,
        json={
            "filename": "see_curve.csv",
            "mime_type": "text/csv",
            "total_size": len(csv_bytes),
            "total_chunks": len(chunks),
            "expected_sha256": expected_sha,
        },
    )
    assert init.status_code == 200
    upload_id = init.json()["upload"]["upload_id"]

    for idx, chunk in enumerate(chunks):
        put = client.put(
            f"/api/v1/media/uploads/{upload_id}/chunks/{idx}",
            headers=auth_headers,
            content=chunk,
        )
        assert put.status_code == 200

    done = client.post(
        f"/api/v1/media/uploads/{upload_id}/complete",
        params={"sync_parse": "true"},
        headers=auth_headers,
    )
    assert done.status_code == 200
    asset = done.json()["asset"]
    assert asset["sha256"] == expected_sha
    assert asset["media_kind"] == "data"
    assert asset["parse_status"] == "ready"
    assert asset["metadata"]["row_count"] == 3

    # Verify HTTP 206 Partial Content Range streaming
    partial = client.get(
        f"/api/v1/media/{asset['asset_id']}/stream",
        headers={**auth_headers, "Range": "bytes=0-15"},
    )
    assert partial.status_code == 206
    assert partial.content == csv_bytes[:16]
    assert partial.headers["content-range"] == f"bytes 0-15/{len(csv_bytes)}"

    # Verify parsed L2 Markdown endpoint
    parsed = client.get(f"/api/v1/media/{asset['asset_id']}/parsed", headers=auth_headers)
    assert parsed.status_code == 200
    assert "| let_mev | q_coll_fc | flip |" in parsed.json()["markdown"]


def test_websocket_catchup_and_ops_probe(client: TestClient, auth_headers: dict[str, str]) -> None:
    # Trigger a read-only probe so an ops.snapshot event is persisted
    probe = client.post("/api/v1/ops/probe", headers=auth_headers)
    assert probe.status_code == 200
    assert probe.json()["snapshot"]["status"] in {"healthy", "warning", "critical"}

    # Connect WS with after_seq=0 and verify durable catch-up receives ops.snapshot
    with client.websocket_connect("/api/v1/ws?after_seq=0&token=test-dev-token") as ws:
        ev = ws.receive_json()
        assert ev["seq"] >= 1
        assert ev["event_type"] == "ops.snapshot"


@pytest.mark.asyncio
async def test_codex_app_server_jsonrpc_protocol_and_approval(tmp_path) -> None:
    """Validates CodexAppServerClient against an in-process JSON-RPC 2.0 WebSocket server."""
    received_decisions: list[str] = []

    async def fake_codex_server(ws):
        async for raw in ws:
            msg = json.loads(raw)
            method = msg.get("method")
            req_id = msg.get("id")
            if method == "initialize":
                await ws.send(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {"userAgent": "fake-codex"}}))
            elif method == "thread/start":
                await ws.send(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {"thread": {"id": "thr_real_01"}}}))
            elif method == "turn/start":
                await ws.send(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {"turn": {"id": "turn_real_01"}}}))
                # Emit server-initiated approval request
                await ws.send(
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": 999,
                            "method": "item/commandExecution/requestApproval",
                            "params": {"reason": "Restart simulation worker", "command": "systemctl restart sim"},
                        }
                    )
                )
            elif req_id == 999 and "result" in msg:
                received_decisions.append(msg["result"]["decision"])
                await ws.send(
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "method": "item/agentMessage/delta",
                            "params": {"delta": "仿真 worker 已重启并恢复健康。"},
                        }
                    )
                )
                await ws.send(json.dumps({"jsonrpc": "2.0", "method": "turn/completed", "params": {}}))

    async with websockets.serve(fake_codex_server, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        cfg = Settings(
            data_dir=tmp_path / "d",
            harness_mode="codex",
            codex_ws_url=f"ws://127.0.0.1:{port}",
            codex_ws_token="cap-token-xyz",
        )
        harness = CodexAppServerClient(cfg)
        tid = await harness.ensure_thread(
            existing_thread_id=None,
            system_instructions="L0",
            cwd=str(tmp_path),
            sandbox_mode="workspace-write",
        )
        assert tid == "thr_real_01"

        deltas: list[str] = []

        async def on_delta(ev):
            deltas.append(ev["delta"])

        async def on_approval(_req):
            return True

        res = await harness.run_turn(
            thread_id=tid,
            prompt="restart sim",
            attachments=[],
            on_delta=on_delta,
            on_approval_request=on_approval,
        )
        assert received_decisions == ["accept"]
        assert "恢复健康" in res.text
        assert deltas == ["仿真 worker 已重启并恢复健康。"]


def test_disconnect_during_catchup_releases_websocket(client, settings, monkeypatch):
    from fastapi import WebSocketDisconnect

    hub = client.app.state.hub
    original = hub.connect
    released = []

    async def disconnected(ws, after_seq):
        await original(ws, after_seq=-1)
        released.append(ws)
        raise WebSocketDisconnect(code=1006)

    monkeypatch.setattr(hub, "connect", disconnected)
    with client.websocket_connect(f"/api/v1/ws?token={settings.dev_token}"):
        pass
    assert len(released) == 1 and released[0] not in hub._connections
