"""Authenticated chat organization, recoverable file removal and draft shortcuts."""
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.auth import get_current_actor
from app.channels.draft_fsm import _apply_natural_language_revision
from app.db.autonomy import transaction
from app.db.projects import rows
from app.db.repository import Repository, utc_now
from app.projects import Input, Title

router = APIRouter(prefix="/api/v1", dependencies=[Depends(get_current_actor)])
Actor = Annotated[dict, Depends(get_current_actor)]


async def record(db, actor, action, target, lane_id=None):
    await db.execute(
        "INSERT INTO audit_log(action,actor,target_id,created_at) VALUES(?,?,?,?)",
        (action, actor["sub"], target, utc_now()),
    )
    return await Repository.insert_event(db, action, {"id": target}, lane_id)


class Rename(Input):
    title: Title


class Visibility(Input):
    status: Literal["active", "archived"]


@router.patch("/lanes/{lane_id}")
async def edit_chat(request: Request, lane_id: str, body: Rename | Visibility, actor: Actor):
    async with transaction(request.app.state.settings) as db:
        chat = await rows(db, "SELECT status FROM lanes WHERE lane_id=? AND lane_type='chat'", lane_id)
        if not chat:
            raise HTTPException(404, "找不到这段对话。")
        if isinstance(body, Rename):
            if chat[0]["status"] != "active":
                raise HTTPException(409, "请先恢复已归档的对话。")
            await db.execute("UPDATE lanes SET title=?,updated_at=? WHERE lane_id=?", (body.title, utc_now(), lane_id))
            action = "chat.renamed"
        else:
            await db.execute("UPDATE lanes SET status=?,updated_at=? WHERE lane_id=?", (body.status, utc_now(), lane_id))
            action = "chat.archived" if body.status == "archived" else "chat.restored"
        event = await record(db, actor, action, lane_id, lane_id)
    await request.app.state.hub.broadcast(event)
    return {"lane": await request.app.state.repo.get_lane(lane_id)}


@router.get("/drafts/{draft_id}/english-option")
async def english_option(request: Request, draft_id: str):
    # Do not start a model turn, save a revision or transmit unsaved edits.
    state = request.app.state
    found = await rows(state.repo.conn,
                       "SELECT state,current_version,body_text FROM draft_tasks WHERE draft_id=?", draft_id)
    if not found:
        raise HTTPException(404, "找不到这封邮件。")
    draft = found[0]
    enabled = draft["state"] in {"PENDING_REVIEW", "SNOOZED", "SEND_FAILED"}
    model = state.settings.harness_mode == "codex"
    if enabled and model:
        harness = state.drafts.harness
        enabled = bool(harness and harness.mode == "codex" and (await harness.health()).get("reachable"))
    elif enabled:
        try:
            _apply_natural_language_revision(
                previous_body=draft["body_text"], user_feedback="改成英文", recalled_items=[],
            )
        except ValueError:
            enabled = False
    return {"version": draft["current_version"], "enabled": enabled, "model": model}


async def has_trash(db):
    return bool(await rows(db, "SELECT 1 FROM sqlite_master WHERE type='table' AND name='media_trash'"))


@router.get("/workspace/media")
async def search_media(
    request: Request, q: str = Query("", max_length=200), media_kind: str = "", trash: bool = False,
    offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
):
    async with transaction(request.app.state.settings, write=False) as db:
        if trash and not await has_trash(db):
            return {"assets": [], "more": False}
        source = "media_trash" if trash else "media_assets"
        result = await db.execute_fetchall(f"""
            SELECT * FROM {source}
            WHERE (?='' OR media_kind=?)
              AND instr(lower(filename || ' ' || l1_summary), lower(?))>0
            ORDER BY rowid DESC LIMIT ? OFFSET ?
        """, (media_kind, media_kind, q.strip(), limit + 1, offset))
    return {"assets": [Repository._media_from_row(r) for r in result[:limit]], "more": len(result) > limit}


async def check_references(db, asset_id):
    refs = await rows(db, """
        SELECT '周报' AS label WHERE EXISTS (SELECT 1 FROM weekly_reports WHERE asset_id=?1)
        UNION ALL SELECT '来信' WHERE EXISTS (
            SELECT 1 FROM external_messages, json_each(media_ids_json) WHERE value=?1)
        UNION ALL SELECT '邮件附件' WHERE EXISTS (
            SELECT 1 FROM draft_tasks, json_tree(attachments_json) WHERE atom=?1)
        UNION ALL SELECT '课题证据' WHERE EXISTS (
            SELECT 1 FROM project_evidence WHERE source_type='media' AND source_ref=?1)
        UNION ALL SELECT '对话' WHERE EXISTS (
            SELECT 1 FROM messages, json_each(media_ids_json) WHERE value=?1)
    """, asset_id)
    if refs:
        reasons = "、".join(r["label"] for r in refs)
        raise HTTPException(409, f"这份文件仍被{reasons}引用，无法删除。")


@router.delete("/media/{asset_id}")
async def remove_media(request: Request, asset_id: str, actor: Actor):
    # BEGIN IMMEDIATE covers the reference check, backup, removal and audit.
    # Multiple assets can share one blob. Leave all originals and derivatives in place.
    async with transaction(request.app.state.settings) as db:
        found = await rows(db, "SELECT parse_status FROM media_assets WHERE asset_id=?", asset_id)
        if not found:
            raise HTTPException(404, "找不到这份文件。")
        await check_references(db, asset_id)
        if found[0]["parse_status"] in {"pending", "processing"}:
            raise HTTPException(409, "文件还在整理中，请稍后再删除。")
        await db.execute("CREATE TABLE IF NOT EXISTS media_trash AS SELECT * FROM media_assets WHERE 0")
        await db.execute("CREATE UNIQUE INDEX IF NOT EXISTS media_trash_id ON media_trash(asset_id)")
        await db.execute("INSERT INTO media_trash SELECT * FROM media_assets WHERE asset_id=?", (asset_id,))
        await db.execute("DELETE FROM media_assets WHERE asset_id=?", (asset_id,))
        event = await record(db, actor, "media.removed", asset_id)
    await request.app.state.hub.broadcast(event)
    return {"asset_id": asset_id}


@router.post("/media/{asset_id}/restore")
async def restore_media(request: Request, asset_id: str, actor: Actor):
    async with transaction(request.app.state.settings) as db:
        if not await has_trash(db):
            raise HTTPException(404, "回收站里找不到这份文件。")
        result = await db.execute("INSERT INTO media_assets SELECT * FROM media_trash WHERE asset_id=?", (asset_id,))
        if result.rowcount != 1:
            raise HTTPException(404, "回收站里找不到这份文件。")
        await db.execute("DELETE FROM media_trash WHERE asset_id=?", (asset_id,))
        event = await record(db, actor, "media.restored", asset_id)
    await request.app.state.hub.broadcast(event)
    return {"asset_id": asset_id}
