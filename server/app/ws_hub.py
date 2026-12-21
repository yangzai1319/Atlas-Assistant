"""WebSocket hub with monotonic durable event catch-up for multi-device native clients."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import WebSocket

from app.db.repository import Repository


class WebSocketHub:
    """Broadcasts persisted monotonic events and volatile turn deltas to connected clients."""

    def __init__(self, repo: Repository) -> None:
        self.repo = repo
        self._connections: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def connect(self, ws: WebSocket, after_seq: int = 0) -> None:
        await ws.accept()
        async with self._lock:
            self._connections.add(ws)
        if after_seq >= 0:
            missed = await self.repo.list_events_after(after_seq, limit=200)
            for ev in missed:
                await ws.send_json(ev)

    async def disconnect(self, ws: WebSocket) -> None:
        async with self._lock:
            self._connections.discard(ws)

    async def publish(
        self,
        event_type: str,
        payload: dict[str, Any],
        lane_id: str | None = None,
    ) -> dict[str, Any]:
        # Streaming deltas are ephemeral (not persisted to ws_events to keep DB lean)
        if event_type == "turn.delta":
            envelope = {
                "seq": None,
                "event_type": event_type,
                "lane_id": lane_id,
                "payload": payload,
            }
        else:
            envelope = await self.repo.append_event(event_type, payload, lane_id=lane_id)

        await self.broadcast(envelope)
        return envelope

    async def broadcast(self, envelope: dict[str, Any]) -> None:
        async with self._lock:
            sockets = list(self._connections)
        dead: list[WebSocket] = []
        for ws in sockets:
            try:
                await ws.send_json(envelope)
            except Exception:  # noqa: BLE001
                dead.append(ws)
        if dead:
            async with self._lock:
                for ws in dead:
                    self._connections.discard(ws)
