"""Authenticated project planning. No route dispatches work or approves a draft."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

import aiosqlite
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.auth import get_current_actor
from app.db import projects as store
from app.db.repository import new_id

router = APIRouter(prefix="/api/v1", tags=["projects"], dependencies=[Depends(get_current_actor)])

Title = Annotated[str, Field(min_length=1, max_length=160)]
Text = Annotated[str, Field(min_length=1, max_length=2000)]
Source = Literal["message", "media", "snapshot", "draft"]


class Input(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class Project(Input):
    name: Title
    goal: Text
    owner: Title = "我"
    status: Literal["active", "paused", "done"] = "active"


class Milestone(Input):
    title: Title
    status: Literal["pending", "done"] = "pending"
    due_date: date | None = None


class Evidence(Input):
    source_type: Source | Literal["manual"]
    source_ref: Text
    summary: Text
    confidence: Literal["unverified", "supported", "disputed"] = "unverified"


class Decision(Input):
    title: Title
    status: Literal["pending", "decided"] = "pending"
    evidence_id: Title | None = None
    outcome: str = Field(default="", max_length=2000)
    rationale: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def check_decision(self):
        if self.status == "decided" and not (self.outcome and self.rationale):
            raise ValueError("已决定的事项需要填写结论和理由")
        return self


class Action(Input):
    title: Title
    status: Literal["todo", "blocked", "done"] = "todo"
    approval: Literal["manual", "required"] = "manual"
    prerequisite: str = Field(default="", max_length=2000)
    acceptance: Text
    result: str = Field(default="", max_length=2000)
    evidence_id: Title | None = None

    @model_validator(mode="after")
    def check_action(self):
        if self.status == "done" and not self.result:
            raise ValueError("已完成的行动需要填写验收结果")
        if self.status == "blocked" and not self.prerequisite:
            raise ValueError("受阻的行动需要填写阻塞原因")
        return self


def suggestions(data: dict) -> list[dict]:
    project = data["project"]
    if project["status"] != "active":
        return []
    items = []

    def suggest(section: str, record: dict, title: str, reason: str, acceptance: str) -> None:
        items.append({"section": section, "source_id": record.get("id", project["project_id"]),
                      "evidence_id": record.get("evidence_id"),
                      "title": title, "reason": reason, "acceptance": acceptance})

    evidence = {item["id"]: item for item in data["evidence"]}
    for decision in data["decisions"]:
        if decision["status"] == "pending":
            source = evidence.get(decision.get("evidence_id"))
            reason = decision["rationale"] or (source["summary"] if source else project["goal"])
            suggest("decisions", decision, decision["title"], reason,
                    "核对原始材料后再定。" if source else "先确认还缺哪份材料。")
    for action in data["actions"]:
        if action["status"] == "blocked":
            suggest("actions", action, action["title"], action["prerequisite"], action["acceptance"])
    if not items and not any(a["status"] != "done" for a in data["actions"]):
        pending = [m for m in data["milestones"] if m["status"] == "pending"]
        source = min(pending, key=lambda m: m["due_date"] or "9999-12-31", default=project)
        reason = project["goal"]
        if pending:
            reason = source["title"] + (f"（{source['due_date']} 到期）" if source["due_date"] else "")
        suggest("actions", source, "下一步先做什么？", reason, "明确这一步要交付的结果。")
    return items


@router.get("/project-sources/{kind}")
async def find_sources(request: Request, kind: Source, q: str = Query("", max_length=160)):
    return {"sources": await store.sources(request.app.state.repo.conn, kind, q.strip())}


@router.get("/desk")
async def desk(request: Request):
    return {"items": await store.desk_items(request.app.state.repo)}


@router.get("/projects")
async def list_projects(request: Request):
    return {"projects": await store.list_projects(request.app.state.repo)}


@router.get("/projects/{project_id}")
async def get_project(request: Request, project_id: str):
    # All sections must describe the same point in time, even during a worker tick.
    async with aiosqlite.connect(request.app.state.repo.db_path) as db:
        db.row_factory = aiosqlite.Row
        await db.execute("BEGIN")
        try:
            data = await store.detail(db, project_id)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
    return {**data, "suggestions": suggestions(data)}


async def write(request: Request, actor: dict, project_id: str, section: str,
                body: Input, item_id: str | None = None):
    state = request.app.state
    expected = request.headers.get("if-match")
    try:
        result, event = await store.save(
            state.repo, project_id, section, body.model_dump(mode="json"),
            actor["sub"], item_id, expected.strip('"') if expected else None,
            model_available=state.settings.harness_mode == "codex",
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    await state.hub.broadcast(event)
    return {"project" if section == "project" else "item": result}


Actor = Annotated[dict, Depends(get_current_actor)]


@router.post("/projects", status_code=201)
async def create_project(request: Request, body: Project, actor: Actor):
    return await write(request, actor, new_id("project"), "project", body)


@router.put("/projects/{project_id}")
async def edit_project(request: Request, project_id: str, body: Project, actor: Actor):
    return await write(request, actor, project_id, "project", body, project_id)


@router.post("/projects/{project_id}/evidence", status_code=201)
async def attach_evidence(request: Request, project_id: str, body: Evidence, actor: Actor):
    return await write(request, actor, project_id, "evidence", body)


@router.post("/projects/{project_id}/milestones", status_code=201)
async def add_milestone(request: Request, project_id: str, body: Milestone, actor: Actor):
    return await write(request, actor, project_id, "milestones", body)


@router.put("/projects/{project_id}/milestones/{item_id}")
async def edit_milestone(request: Request, project_id: str, item_id: str, body: Milestone, actor: Actor):
    return await write(request, actor, project_id, "milestones", body, item_id)


@router.post("/projects/{project_id}/decisions", status_code=201)
async def add_decision(request: Request, project_id: str, body: Decision, actor: Actor):
    return await write(request, actor, project_id, "decisions", body)


@router.put("/projects/{project_id}/decisions/{item_id}")
async def edit_decision(request: Request, project_id: str, item_id: str, body: Decision, actor: Actor):
    return await write(request, actor, project_id, "decisions", body, item_id)


@router.post("/projects/{project_id}/actions", status_code=201)
async def add_action(request: Request, project_id: str, body: Action, actor: Actor):
    return await write(request, actor, project_id, "actions", body)


@router.put("/projects/{project_id}/actions/{item_id}")
async def edit_action(request: Request, project_id: str, item_id: str, body: Action, actor: Actor):
    return await write(request, actor, project_id, "actions", body, item_id)
