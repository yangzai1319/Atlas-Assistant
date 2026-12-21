"""FastAPI Gateway for Atlas Assistant (24/7 Linux server brain)."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    File,
    HTTPException,
    Query,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from app.auth import get_current_actor, issue_device_token, verify_bearer_token
from app.channels.base import ChannelRegistry, SandboxChannelAdapter
from app.channels.draft_fsm import DraftOrchestrator, OutboxDispatcher
from app.config import Settings
from app.db.repository import Repository, utc_now
from app.harness.codex_client import build_harness
from app.harness.context_guard import ContextGuard
from app.harness.lane_router import ApprovalBroker, LaneRouter
from app.media.parser import MediaParser
from app.media.vault import MediaVault, iter_file_range, parse_range_header
from app.memory.distiller import build_compaction_checkpoint
from app.memory.retriever import MemoryRetriever
from app.memory.vault_sync import VaultManager, estimate_tokens
from app.ops.probes import run_readonly_probe
from app.projects import router as projects_router
from app.autonomy import router as autonomy_router
from app.ws_hub import WebSocketHub


# ── Request Schemas ──────────────────────────────────────────────────────


class PairDeviceRequest(BaseModel):
    bootstrap_token: str
    device_id: str
    device_name: str


class CreateLaneRequest(BaseModel):
    lane_type: str = "chat"
    title: str = "新研究会话"
    metadata: dict[str, Any] = Field(default_factory=dict)


class PostMessageRequest(BaseModel):
    content_md: str
    media_ids: list[str] = Field(default_factory=list)


class InitUploadRequest(BaseModel):
    filename: str
    mime_type: str | None = None
    total_size: int
    total_chunks: int
    expected_sha256: str | None = None


class IngestExternalRequest(BaseModel):
    channel: str = "sandbox"
    sender_address: str
    sender_name: str = ""
    subject: str = ""
    body_text: str
    external_thread_id: str | None = None
    media_ids: list[str] = Field(default_factory=list)


class ReviseDraftRequest(BaseModel):
    user_feedback: str


class ApproveSendDraftRequest(BaseModel):
    idempotency_key: str | None = None
    edited_body: str | None = None
    edited_subject: str | None = None
    commit_preference: bool = False


class CoreDocUpdateRequest(BaseModel):
    content: str


class CreateFactRequest(BaseModel):
    title: str
    content: str
    scope: str = "global"
    tier: str = "L1"
    tags: list[str] = Field(default_factory=list)
    source_ref: str | None = None
    confidence: float = 0.9
    supersede_fact_id: str | None = None


class UpsertContactRequest(BaseModel):
    contact_id: str | None = None
    display_name: str
    relationship: str = "collaborator"
    addresses: list[str] = Field(default_factory=list)
    language_pref: str = "zh-CN"
    style_rules_md: str = ""
    notes_md: str = ""


class DecideApprovalRequest(BaseModel):
    approved: bool
    note: str | None = None


# ── Application Factory ──────────────────────────────────────────────────


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        cfg.ensure_dirs()
        repo = Repository(cfg.db_path)
        await repo.open()

        vault = VaultManager(cfg)
        vault.ensure_defaults()
        retriever = MemoryRetriever(repo, cfg)
        hub = WebSocketHub(repo)
        context_guard = ContextGuard(repo, retriever, cfg)
        harness = build_harness(cfg)
        approvals = ApprovalBroker(repo, hub.publish)
        lane_router = LaneRouter(
            settings=cfg,
            repo=repo,
            vault=vault,
            retriever=retriever,
            context_guard=context_guard,
            harness=harness,
            approvals=approvals,
            publish=hub.publish,
        )

        channels = ChannelRegistry()
        sandbox_adapter = SandboxChannelAdapter()
        channels.register(sandbox_adapter)
        outbox = OutboxDispatcher(cfg, repo, channels)
        drafts = DraftOrchestrator(
            settings=cfg,
            repo=repo,
            vault=vault,
            retriever=retriever,
            outbox=outbox,
            publish=hub.publish,
        )
        media_vault = MediaVault(repo, cfg)
        media_parser = MediaParser(repo, cfg)

        # Ensure default primary chat lane exists
        if not await repo.get_lane("chat:general"):
            await repo.create_lane("chat", "科研总控对话", lane_id="chat:general")

        app.state.settings = cfg
        app.state.repo = repo
        app.state.vault = vault
        app.state.retriever = retriever
        app.state.hub = hub
        app.state.harness = harness
        app.state.approvals = approvals
        app.state.lane_router = lane_router
        app.state.channels = channels
        app.state.sandbox_adapter = sandbox_adapter
        app.state.outbox = outbox
        app.state.drafts = drafts
        app.state.media_vault = media_vault
        app.state.media_parser = media_parser

        # Record initial read-only host snapshot on boot
        await run_readonly_probe(repo, cfg)
        try:
            yield
        finally:
            await repo.close()

    app = FastAPI(title="Atlas Personal Research Assistant", version="0.1.0", lifespan=lifespan)
    app.include_router(projects_router)
    app.include_router(autonomy_router)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:1420",
            "http://127.0.0.1:1420",
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "tauri://localhost",
            "http://tauri.localhost",
            "https://tauri.localhost",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ── Health & Auth ────────────────────────────────────────────────────

    @app.get("/health")
    async def health(request: Request) -> dict[str, Any]:
        harness_status = await request.app.state.harness.health()
        return {
            "status": "ok",
            "time": utc_now(),
            "env": request.app.state.settings.env,
            "harness": harness_status,
            "channels": request.app.state.channels.list_channels(),
            "context_soft_limit": request.app.state.settings.context_soft_limit,
        }

    @app.post("/api/v1/auth/pair")
    async def pair_device(body: PairDeviceRequest, request: Request) -> dict[str, Any]:
        app_cfg: Settings = request.app.state.settings
        verify_bearer_token(app_cfg, body.bootstrap_token)
        token = issue_device_token(app_cfg, body.device_id, body.device_name)
        await request.app.state.repo.log_audit("auth.pair", body.device_id, body.device_name)
        return {"access_token": token, "token_type": "bearer"}

    # ── WebSocket Realtime Stream ────────────────────────────────────────

    @app.websocket("/api/v1/ws")
    async def websocket_stream(
        ws: WebSocket,
        after_seq: int = Query(default=0),
        token: str | None = Query(default=None),
    ) -> None:
        app_cfg: Settings = ws.app.state.settings
        try:
            verify_bearer_token(app_cfg, token)
        except HTTPException:
            await ws.close(code=4401)
            return
        hub: WebSocketHub = ws.app.state.hub
        await hub.connect(ws, after_seq=after_seq)
        try:
            while True:
                msg = await ws.receive_text()
                if msg == "ping":
                    await ws.send_json({"event_type": "pong", "time": utc_now()})
        except WebSocketDisconnect:
            await hub.disconnect(ws)

    # ── Lanes & Chat ─────────────────────────────────────────────────────

    @app.get("/api/v1/lanes")
    async def list_lanes(
        request: Request,
        lane_type: str | None = None,
        include_archived: bool = False,
        _actor: dict[str, Any] = Depends(get_current_actor),
    ) -> dict[str, Any]:
        lanes = await request.app.state.repo.list_lanes(lane_type=lane_type, include_archived=include_archived)
        return {"lanes": lanes, "context_soft_limit": request.app.state.settings.context_soft_limit}

    @app.post("/api/v1/lanes", status_code=status.HTTP_201_CREATED)
    async def create_lane(
        body: CreateLaneRequest,
        request: Request,
        _actor: dict[str, Any] = Depends(get_current_actor),
    ) -> dict[str, Any]:
        lane = await request.app.state.repo.create_lane(body.lane_type, body.title, metadata=body.metadata)
        return {"lane": lane}

    @app.get("/api/v1/lanes/{lane_id}/messages")
    async def get_lane_messages(
        lane_id: str,
        request: Request,
        limit: int = 100,
        _actor: dict[str, Any] = Depends(get_current_actor),
    ) -> dict[str, Any]:
        lane = await request.app.state.repo.get_lane(lane_id)
        if not lane:
            raise HTTPException(status_code=404, detail="Lane not found")
        messages = await request.app.state.repo.list_messages(lane_id, limit=limit)
        return {"lane": lane, "messages": messages}

    @app.post("/api/v1/lanes/{lane_id}/messages")
    async def post_lane_message(
        lane_id: str,
        body: PostMessageRequest,
        request: Request,
        actor: dict[str, Any] = Depends(get_current_actor),
    ) -> dict[str, Any]:
        try:
            return await request.app.state.lane_router.send_user_message(
                lane_id=lane_id,
                content_md=body.content_md,
                media_ids=body.media_ids,
                actor=str(actor.get("sub", "owner")),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/v1/lanes/{lane_id}/compact")
    async def compact_lane_now(
        lane_id: str,
        request: Request,
        _actor: dict[str, Any] = Depends(get_current_actor),
    ) -> dict[str, Any]:
        repo: Repository = request.app.state.repo
        if not await repo.get_lane(lane_id):
            raise HTTPException(status_code=404, detail="Lane not found")
        result = await build_compaction_checkpoint(repo, request.app.state.retriever, lane_id)
        lane = await repo.get_lane(lane_id)
        assert lane is not None
        reset_tokens = estimate_tokens(result["checkpoint_summary"]) + request.app.state.settings.l0_max_tokens
        updated = await repo.update_lane_runtime(
            lane_id,
            codex_thread_id="",
            est_context_tokens=reset_tokens,
            compaction_count=int(lane["compaction_count"]) + 1,
            checkpoint_summary=result["checkpoint_summary"],
        )
        return {"lane": updated, **result}

    # ── Bidirectional Media Upload, Streaming & Parsing ──────────────────

    async def _run_parse_and_notify(app_ref: FastAPI, asset_id: str) -> None:
        updated = await app_ref.state.media_parser.parse_asset(asset_id)
        await app_ref.state.hub.publish("media.parsed", updated)

    @app.post("/api/v1/media/uploads/init")
    async def init_upload(
        body: InitUploadRequest,
        request: Request,
        _actor: dict[str, Any] = Depends(get_current_actor),
    ) -> dict[str, Any]:
        session = await request.app.state.media_vault.init_chunked_upload(
            filename=body.filename,
            mime_type=body.mime_type,
            total_size=body.total_size,
            total_chunks=body.total_chunks,
            expected_sha256=body.expected_sha256,
        )
        return {"upload": session}

    @app.put("/api/v1/media/uploads/{upload_id}/chunks/{chunk_index}")
    async def upload_chunk(
        upload_id: str,
        chunk_index: int,
        request: Request,
        _actor: dict[str, Any] = Depends(get_current_actor),
    ) -> dict[str, Any]:
        payload = await request.body()
        try:
            session = await request.app.state.media_vault.write_chunk(upload_id, chunk_index, payload)
            return {"upload": session}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/media/uploads/{upload_id}/complete")
    async def complete_upload(
        upload_id: str,
        background_tasks: BackgroundTasks,
        request: Request,
        sync_parse: bool = Query(default=False),
        _actor: dict[str, Any] = Depends(get_current_actor),
    ) -> dict[str, Any]:
        try:
            asset = await request.app.state.media_vault.complete_chunked_upload(upload_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if sync_parse:
            asset = await request.app.state.media_parser.parse_asset(asset["asset_id"])
            await request.app.state.hub.publish("media.parsed", asset)
        else:
            background_tasks.add_task(_run_parse_and_notify, request.app, asset["asset_id"])
        return {"asset": asset}

    @app.post("/api/v1/media/upload")
    async def simple_multipart_upload(
        request: Request,
        file: UploadFile = File(...),
        sync_parse: bool = Query(default=True),
        _actor: dict[str, Any] = Depends(get_current_actor),
    ) -> dict[str, Any]:
        raw = await file.read()
        asset = await request.app.state.media_vault.store_bytes(
            filename=file.filename or "upload.bin",
            payload=raw,
            mime_type=file.content_type,
        )
        if sync_parse:
            asset = await request.app.state.media_parser.parse_asset(asset["asset_id"])
            await request.app.state.hub.publish("media.parsed", asset)
        else:
            asyncio.create_task(_run_parse_and_notify(request.app, asset["asset_id"]))
        return {"asset": asset}

    @app.get("/api/v1/media")
    async def list_media(
        request: Request,
        media_kind: str | None = None,
        limit: int = 100,
        _actor: dict[str, Any] = Depends(get_current_actor),
    ) -> dict[str, Any]:
        assets = await request.app.state.repo.list_media_assets(media_kind=media_kind, limit=limit)
        return {"assets": assets}

    @app.get("/api/v1/media/{asset_id}")
    async def get_media(
        asset_id: str,
        request: Request,
        _actor: dict[str, Any] = Depends(get_current_actor),
    ) -> dict[str, Any]:
        asset = await request.app.state.repo.get_media_asset(asset_id)
        if not asset:
            raise HTTPException(status_code=404, detail="Media asset not found")
        return {"asset": asset}

    @app.get("/api/v1/media/{asset_id}/stream")
    async def stream_media(
        asset_id: str,
        request: Request,
        prefer_preview: bool = Query(default=True),
        _actor: dict[str, Any] = Depends(get_current_actor),
    ):
        asset = await request.app.state.repo.get_media_asset(asset_id)
        if not asset:
            raise HTTPException(status_code=404, detail="Media asset not found")
        target_str = asset["preview_path"] if (prefer_preview and asset.get("preview_path")) else asset["storage_path"]
        file_path = Path(target_str)
        if not file_path.exists():
            raise HTTPException(status_code=404, detail="Media blob missing on disk")

        file_size = file_path.stat().st_size
        range_header = request.headers.get("range")
        byte_range = parse_range_header(range_header, file_size)
        media_type = "video/mp4" if (prefer_preview and asset.get("preview_path")) else asset["mime_type"]

        if byte_range is not None:
            start, end = byte_range
            headers = {
                "Content-Range": f"bytes {start}-{end}/{file_size}",
                "Accept-Ranges": "bytes",
                "Content-Length": str(end - start + 1),
            }
            return StreamingResponse(
                iter_file_range(file_path, start, end),
                status_code=status.HTTP_206_PARTIAL_CONTENT,
                media_type=media_type,
                headers=headers,
            )

        return FileResponse(
            file_path,
            media_type=media_type,
            filename=asset["filename"],
            headers={"Accept-Ranges": "bytes"},
        )

    @app.get("/api/v1/media/{asset_id}/poster")
    async def media_poster(
        asset_id: str,
        request: Request,
        _actor: dict[str, Any] = Depends(get_current_actor),
    ):
        asset = await request.app.state.repo.get_media_asset(asset_id)
        if not asset:
            raise HTTPException(status_code=404, detail="Media asset not found")
        poster_str = asset["metadata"].get("poster_path")
        if poster_str and Path(poster_str).exists():
            return FileResponse(Path(poster_str), media_type="image/jpeg")
        safe_name = asset["filename"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")[:42]
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360" viewBox="0 0 640 360">'
            '<rect width="640" height="360" fill="#1b1e24"/>'
            '<rect x="16" y="16" width="608" height="328" fill="none" stroke="#3c424d" stroke-width="1"/>'
            f'<text x="32" y="185" fill="#d8dee9" font-family="monospace" font-size="16">{safe_name}</text>'
            "</svg>"
        )
        return Response(content=svg, media_type="image/svg+xml")

    @app.get("/api/v1/media/{asset_id}/parsed")
    async def get_media_parsed(
        asset_id: str,
        request: Request,
        _actor: dict[str, Any] = Depends(get_current_actor),
    ) -> dict[str, Any]:
        asset = await request.app.state.repo.get_media_asset(asset_id)
        if not asset:
            raise HTTPException(status_code=404, detail="Media asset not found")
        md_text = ""
        if asset.get("l2_markdown_path") and Path(asset["l2_markdown_path"]).exists():
            md_text = Path(asset["l2_markdown_path"]).read_text(encoding="utf-8", errors="replace")
        return {
            "asset_id": asset_id,
            "parse_status": asset["parse_status"],
            "l1_summary": asset["l1_summary"],
            "markdown": md_text,
            "metadata": asset["metadata"],
        }

    # ── External Inbox & HITL Draft Review/Revise/Send ───────────────────

    @app.post("/api/v1/inbox/ingest", status_code=status.HTTP_201_CREATED)
    async def ingest_external_message(
        body: IngestExternalRequest,
        request: Request,
        _actor: dict[str, Any] = Depends(get_current_actor),
    ) -> dict[str, Any]:
        draft = await request.app.state.drafts.ingest_and_create_draft(
            channel=body.channel,
            sender_address=body.sender_address,
            sender_name=body.sender_name,
            subject=body.subject,
            body_text=body.body_text,
            external_thread_id=body.external_thread_id,
            media_ids=body.media_ids,
        )
        return {"draft": draft}

    @app.get("/api/v1/drafts")
    async def list_drafts(
        request: Request,
        state: str | None = None,
        _actor: dict[str, Any] = Depends(get_current_actor),
    ) -> dict[str, Any]:
        items = await request.app.state.repo.list_draft_tasks(state=state)
        return {"drafts": items}

    @app.get("/api/v1/drafts/{draft_id}")
    async def get_draft(
        draft_id: str,
        request: Request,
        _actor: dict[str, Any] = Depends(get_current_actor),
    ) -> dict[str, Any]:
        draft = await request.app.state.repo.get_draft_task(draft_id)
        if not draft:
            raise HTTPException(status_code=404, detail="Draft not found")
        return {"draft": draft}

    @app.post("/api/v1/drafts/{draft_id}/revise")
    async def revise_draft(
        draft_id: str,
        body: ReviseDraftRequest,
        request: Request,
        actor: dict[str, Any] = Depends(get_current_actor),
    ) -> dict[str, Any]:
        try:
            draft = await request.app.state.drafts.revise_draft(
                draft_id,
                user_feedback=body.user_feedback,
                actor=str(actor.get("sub", "owner")),
            )
            return {"draft": draft}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/v1/drafts/{draft_id}/approve-send")
    async def approve_send_draft(
        draft_id: str,
        body: ApproveSendDraftRequest,
        request: Request,
        actor: dict[str, Any] = Depends(get_current_actor),
    ) -> dict[str, Any]:
        try:
            draft = await request.app.state.drafts.approve_and_send(
                draft_id,
                actor=str(actor.get("sub", "owner")),
                idempotency_key=body.idempotency_key,
                edited_body=body.edited_body,
                edited_subject=body.edited_subject,
                commit_preference=body.commit_preference,
            )
            return {"draft": draft}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @app.post("/api/v1/drafts/{draft_id}/dismiss")
    async def dismiss_draft(
        draft_id: str,
        request: Request,
        actor: dict[str, Any] = Depends(get_current_actor),
    ) -> dict[str, Any]:
        try:
            draft = await request.app.state.drafts.dismiss_draft(draft_id, actor=str(actor.get("sub", "owner")))
            return {"draft": draft}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # ── Tiered Memory & Contacts ─────────────────────────────────────────

    @app.get("/api/v1/memory/core")
    async def get_core_memory(
        request: Request,
        _actor: dict[str, Any] = Depends(get_current_actor),
    ) -> dict[str, Any]:
        return {"docs": request.app.state.vault.list_core_docs()}

    @app.put("/api/v1/memory/core/{doc_name}")
    async def update_core_memory(
        doc_name: str,
        body: CoreDocUpdateRequest,
        request: Request,
        _actor: dict[str, Any] = Depends(get_current_actor),
    ) -> dict[str, Any]:
        try:
            return request.app.state.vault.write_core_doc(doc_name, body.content)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/memory/search")
    async def search_memory(
        request: Request,
        q: str = Query(default=""),
        scope: str | None = None,
        contact_id: str | None = None,
        max_tokens: int | None = None,
        include_superseded: bool = False,
        _actor: dict[str, Any] = Depends(get_current_actor),
    ) -> dict[str, Any]:
        return await request.app.state.retriever.recall(
            q,
            scope=scope,
            contact_id=contact_id,
            max_tokens=max_tokens,
            include_superseded=include_superseded,
        )

    @app.get("/api/v1/memory/facts")
    async def list_facts(
        request: Request,
        scope: str | None = None,
        active_only: bool = True,
        _actor: dict[str, Any] = Depends(get_current_actor),
    ) -> dict[str, Any]:
        facts = await request.app.state.repo.list_memory_facts(scope=scope, active_only=active_only)
        return {"facts": facts}

    @app.post("/api/v1/memory/facts", status_code=status.HTTP_201_CREATED)
    async def create_fact(
        body: CreateFactRequest,
        request: Request,
        _actor: dict[str, Any] = Depends(get_current_actor),
    ) -> dict[str, Any]:
        fact = await request.app.state.retriever.remember(
            title=body.title,
            content=body.content,
            scope=body.scope,
            tier=body.tier,
            tags=body.tags,
            source_ref=body.source_ref,
            confidence=body.confidence,
            supersede_fact_id=body.supersede_fact_id,
        )
        return {"fact": fact}

    @app.delete("/api/v1/memory/facts/{fact_id}")
    async def delete_fact(
        fact_id: str,
        request: Request,
        _actor: dict[str, Any] = Depends(get_current_actor),
    ) -> dict[str, Any]:
        deleted = await request.app.state.repo.delete_memory_fact(fact_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Memory fact not found")
        return {"deleted": True, "fact_id": fact_id}

    @app.get("/api/v1/contacts")
    async def list_contacts(
        request: Request,
        _actor: dict[str, Any] = Depends(get_current_actor),
    ) -> dict[str, Any]:
        return {"contacts": await request.app.state.repo.list_contacts()}

    @app.post("/api/v1/contacts", status_code=status.HTTP_201_CREATED)
    async def upsert_contact(
        body: UpsertContactRequest,
        request: Request,
        _actor: dict[str, Any] = Depends(get_current_actor),
    ) -> dict[str, Any]:
        contact = await request.app.state.repo.upsert_contact(
            body.display_name,
            contact_id=body.contact_id,
            relationship=body.relationship,
            addresses=body.addresses,
            language_pref=body.language_pref,
            style_rules_md=body.style_rules_md,
            notes_md=body.notes_md,
        )
        return {"contact": contact}

    # ── Research Ops & Tier-2 Execution Approvals ────────────────────────

    @app.get("/api/v1/ops/snapshots")
    async def list_ops_snapshots(
        request: Request,
        limit: int = 20,
        _actor: dict[str, Any] = Depends(get_current_actor),
    ) -> dict[str, Any]:
        return {"snapshots": await request.app.state.repo.list_ops_snapshots(limit=limit)}

    @app.post("/api/v1/ops/probe")
    async def trigger_ops_probe(
        request: Request,
        _actor: dict[str, Any] = Depends(get_current_actor),
    ) -> dict[str, Any]:
        snapshot = await run_readonly_probe(request.app.state.repo, request.app.state.settings)
        await request.app.state.hub.publish("ops.snapshot", snapshot)
        return {"snapshot": snapshot}

    @app.get("/api/v1/approvals")
    async def list_approvals(
        request: Request,
        status_filter: str | None = Query(default=None, alias="status"),
        _actor: dict[str, Any] = Depends(get_current_actor),
    ) -> dict[str, Any]:
        return {"approvals": await request.app.state.repo.list_ops_approvals(status=status_filter)}

    @app.post("/api/v1/approvals/{approval_id}/decide")
    async def decide_approval(
        approval_id: str,
        body: DecideApprovalRequest,
        request: Request,
        actor: dict[str, Any] = Depends(get_current_actor),
    ) -> dict[str, Any]:
        try:
            updated = await request.app.state.approvals.decide(
                approval_id,
                approved=body.approved,
                actor=str(actor.get("sub", "owner")),
                note=body.note,
            )
            return {"approval": updated}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    return app


app = create_app()
