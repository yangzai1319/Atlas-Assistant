"""Official codex app-server JSON-RPC 2.0 client + deterministic local mock harness."""

from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Protocol

import websockets

from app.config import Settings

DeltaCallback = Callable[[dict[str, Any]], Awaitable[None]]
ApprovalCallback = Callable[[dict[str, Any]], Awaitable[bool]]


@dataclass
class TurnResult:
    thread_id: str
    turn_id: str
    text: str
    structured: dict[str, Any] = field(default_factory=dict)
    tool_events: list[dict[str, Any]] = field(default_factory=list)


class HarnessBackend(Protocol):
    mode: str

    async def health(self) -> dict[str, Any]: ...

    async def ensure_thread(
        self,
        *,
        existing_thread_id: str | None,
        system_instructions: str,
        cwd: str,
        sandbox_mode: str,
    ) -> str: ...

    async def run_turn(
        self,
        *,
        thread_id: str,
        prompt: str,
        attachments: list[dict[str, Any]],
        on_delta: DeltaCallback,
        on_approval_request: ApprovalCallback,
    ) -> TurnResult: ...


class CodexAppServerClient:
    """Drives official Linux `codex app-server --listen ws://127.0.0.1:4500` over JSON-RPC 2.0."""

    mode = "codex"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._req_id = 0

    def _next_id(self) -> int:
        self._req_id += 1
        return self._req_id

    def _auth_headers(self) -> dict[str, str]:
        token = self.settings.resolve_codex_ws_token()
        return {"Authorization": f"Bearer {token}"} if token else {}

    async def _connect(self):
        headers = self._auth_headers()
        return await websockets.connect(
            self.settings.codex_ws_url,
            additional_headers=headers if headers else None,
            max_size=16 * 1024 * 1024,
        )

    async def _rpc_call(self, ws, method: str, params: dict[str, Any]) -> dict[str, Any]:
        req_id = self._next_id()
        await ws.send(json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}))
        while True:
            raw = await ws.recv()
            msg = json.loads(raw)
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise RuntimeError(f"codex app-server error on {method}: {msg['error']}")
                return msg.get("result") or {}

    async def _handshake(self, ws) -> None:
        await self._rpc_call(
            ws,
            "initialize",
            {
                "clientInfo": {
                    "name": "atlas-assistant-gateway",
                    "version": "0.1.0",
                }
            },
        )
        await ws.send(json.dumps({"jsonrpc": "2.0", "method": "initialized", "params": {}}))

    async def health(self) -> dict[str, Any]:
        try:
            async with await self._connect() as ws:
                await self._handshake(ws)
                return {"mode": self.mode, "endpoint": self.settings.codex_ws_url, "reachable": True}
        except Exception as exc:  # noqa: BLE001
            return {
                "mode": self.mode,
                "endpoint": self.settings.codex_ws_url,
                "reachable": False,
                "error": str(exc),
            }

    async def ensure_thread(
        self,
        *,
        existing_thread_id: str | None,
        system_instructions: str,
        cwd: str,
        sandbox_mode: str,
    ) -> str:
        async with await self._connect() as ws:
            await self._handshake(ws)
            if existing_thread_id:
                try:
                    res = await self._rpc_call(ws, "thread/resume", {"threadId": existing_thread_id})
                    tid = res.get("thread", {}).get("id") or res.get("threadId") or existing_thread_id
                    return str(tid)
                except Exception:  # noqa: BLE001
                    pass
            res = await self._rpc_call(
                ws,
                "thread/start",
                {
                    "cwd": cwd,
                    "sandbox": sandbox_mode,
                    "approvalPolicy": "on-request",
                    "developerInstructions": system_instructions,
                },
            )
            tid = res.get("thread", {}).get("id") or res.get("threadId")
            if not tid:
                raise RuntimeError(f"codex thread/start returned unexpected payload: {res}")
            return str(tid)

    async def run_turn(
        self,
        *,
        thread_id: str,
        prompt: str,
        attachments: list[dict[str, Any]],
        on_delta: DeltaCallback,
        on_approval_request: ApprovalCallback,
    ) -> TurnResult:
        input_items: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        for att in attachments:
            if att.get("media_kind") == "image" and att.get("storage_path"):
                input_items.append({"type": "localImage", "path": att["storage_path"]})

        chunks: list[str] = []
        tool_events: list[dict[str, Any]] = []
        turn_id = f"turn_{uuid.uuid4().hex[:10]}"

        async with await self._connect() as ws:
            await self._handshake(ws)
            start_res = await self._rpc_call(
                ws,
                "turn/start",
                {"threadId": thread_id, "input": input_items},
            )
            turn_id = str(start_res.get("turn", {}).get("id") or start_res.get("turnId") or turn_id)

            while True:
                raw = await ws.recv()
                msg = json.loads(raw)
                method = msg.get("method", "")
                params = msg.get("params") or {}

                # Server-initiated approval request (has both id and method)
                if "id" in msg and method in (
                    "item/commandExecution/requestApproval",
                    "item/fileChange/requestApproval",
                ):
                    req_payload = {
                        "turn_id": turn_id,
                        "kind": method,
                        "summary": params.get("reason") or f"Codex 请求执行高危操作 ({method})",
                        "command_or_payload": json.dumps(params, ensure_ascii=False),
                    }
                    approved = await on_approval_request(req_payload)
                    decision = "accept" if approved else "decline"
                    await ws.send(
                        json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {"decision": decision}})
                    )
                    tool_events.append({"event": method, "decision": decision})
                    continue

                if method in ("item/agentMessage/delta", "item/delta"):
                    delta_text = params.get("delta") or params.get("text") or ""
                    if delta_text:
                        chunks.append(delta_text)
                        await on_delta({"turn_id": turn_id, "delta": delta_text, "item_type": "text"})
                elif method in ("item/started", "item/completed"):
                    item = params.get("item") or {}
                    item_type = item.get("type", "")
                    if item_type == "agentMessage" and not chunks and item.get("text"):
                        chunks.append(item["text"])
                    elif item_type and item_type != "agentMessage":
                        tool_events.append({"event": method, "type": item_type, "id": item.get("id")})
                elif method == "turn/completed":
                    break
                elif method == "error":
                    raise RuntimeError(f"codex turn error: {params}")

        return TurnResult(
            thread_id=thread_id,
            turn_id=turn_id,
            text="".join(chunks).strip() or "(Codex turn completed with empty message)",
            tool_events=tool_events,
        )


class MockHarnessClient:
    """Zero-cost deterministic harness for local development, UI preview, and automated tests."""

    mode = "mock"

    async def health(self) -> dict[str, Any]:
        return {"mode": self.mode, "endpoint": "in-process://mock-codex-harness", "reachable": True}

    async def ensure_thread(
        self,
        *,
        existing_thread_id: str | None,
        system_instructions: str,
        cwd: str,
        sandbox_mode: str,
    ) -> str:
        if existing_thread_id:
            return existing_thread_id
        return f"mock_thr_{uuid.uuid4().hex[:10]}"

    async def run_turn(
        self,
        *,
        thread_id: str,
        prompt: str,
        attachments: list[dict[str, Any]],
        on_delta: DeltaCallback,
        on_approval_request: ApprovalCallback,
    ) -> TurnResult:
        turn_id = f"mock_turn_{uuid.uuid4().hex[:8]}"
        tool_events: list[dict[str, Any]] = []
        lowered = prompt.lower()

        # Simulate Tier-2 high-risk approval interception
        if any(token in lowered for token in ("rm -rf", "kill ", "restart-sim", "sudo ", "批准测试")):
            approved = await on_approval_request(
                {
                    "turn_id": turn_id,
                    "kind": "item/commandExecution/requestApproval",
                    "summary": "高危命令拦截：请求在目标服务器执行变更命令",
                    "command_or_payload": prompt[:240],
                }
            )
            tool_events.append({"event": "approval", "approved": approved})
            if not approved:
                denied_text = "操作已被你拒绝，未在服务器上执行任何变更。"
                await on_delta({"turn_id": turn_id, "delta": denied_text, "item_type": "text"})
                return TurnResult(thread_id=thread_id, turn_id=turn_id, text=denied_text, tool_events=tool_events)

        att_notes = ""
        if attachments:
            lines = [
                f"- `{a['filename']}` ({a['media_kind']}): {a.get('l1_summary') or '已入库待解析'}"
                for a in attachments
            ]
            att_notes = "\n\n**已结合本次多模态附件：**\n" + "\n".join(lines)

        if "公式" in prompt or "latex" in lowered:
            reply = (
                "已收到你的科研分析请求。下面是一段示例公式与收敛监控说明：\n\n"
                "$$Q_{\\text{coll}} = \\int_0^{t_c} I_{\\text{SEE}}(t)\\,dt$$\n\n"
                "- 当前运行在 `mock` 本地联调模式；切换 `ATLAS_HARNESS_MODE=codex` 即可直连 Linux `codex app-server`。"
                f"{att_notes}"
            )
        else:
            snippet = prompt.strip().splitlines()[-1][:140]
            reply = (
                f"已收到并按独立泳道处理：`{snippet}`\n\n"
                "- 上下文已受 L0/L1 预算护栏控制，未混入其他泳道历史。\n"
                "- 生产部署到 16c32g Linux 服务器后将由 Magpie 中转的官方 `codex app-server` 执行完整工具链。"
                f"{att_notes}"
            )

        # Stream in two clean deltas to verify real-time WS streaming
        mid = max(1, len(reply) // 2)
        for piece in (reply[:mid], reply[mid:]):
            await on_delta({"turn_id": turn_id, "delta": piece, "item_type": "text"})
            await asyncio.sleep(0.01)

        return TurnResult(thread_id=thread_id, turn_id=turn_id, text=reply, tool_events=tool_events)


def build_harness(settings: Settings) -> HarnessBackend:
    if settings.harness_mode == "codex":
        return CodexAppServerClient(settings)
    return MockHarnessClient()
