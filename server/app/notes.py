"""Small, explicit suggestions for a note. No navigation, network fetches or writes."""
import json
from fastapi import APIRouter, Depends, Request
from pydantic import Field

from app.auth import get_current_actor
from app.db.autonomy import transaction
from app.db.projects import rows
from app.db.repository import new_id
from app.projects import Input
from app.report_reader import read_json

router = APIRouter(prefix="/api/v1", dependencies=[Depends(get_current_actor)])


class Note(Input):
    text: str = Field(min_length=1, max_length=8000)


def unique(items):
    return items[0] if len(items) == 1 else None


@router.post("/notes/proposal")
async def proposal(request: Request, body: Note):
    state = request.app.state
    async with transaction(state.settings, write=False) as db:
        contacts = await rows(db, "SELECT contact_id,display_name,addresses_json FROM contacts")
        projects = await rows(db, "SELECT project_id,name,owner,substr(goal,1,220) AS goal FROM projects WHERE status='active'")
        members = await rows(db, "SELECT project_id,contact_id FROM project_members")
    def linked(c, p):
        return c["display_name"] == p["owner"] or any(
            m["project_id"] == p["project_id"] and m["contact_id"] == c["contact_id"] for m in members)
    for contact in contacts:
        contact["addresses"] = json.loads(contact.pop("addresses_json"))
    text = body.text
    project = unique([p for p in projects if p["name"] in text])
    named = [c for c in contacts if c["display_name"] and c["display_name"] in text]
    if not named:
        named = [c for c in contacts if len(c["display_name"]) >= 2 and "小"+c["display_name"][0] in text]
    contact = unique(named)
    if project and not named:
        contact = unique([c for c in contacts if c["display_name"] == project["owner"]])
    if not project and contact:
        project = unique([p for p in projects if linked(contact, p)])
    if contact and project and not linked(contact, project):
        contact = None
    reason = "按随手记中的姓名、课题名和负责人匹配，请核对。" if project or contact else "暂时没找到唯一的课题或成员。"
    draft = "看到这条线索，想听听你对适用条件的判断。\n\n" + text
    if state.settings.harness_mode == "codex":
        try:
            answer = await read_json(state.settings, state.harness, new_id("note"),
                """根据随手记给出一个可选下一步。只从给定课题选择，歧义时留空。禁止访问链接或声称读过论文。
返回 {"project_id":候选编号或null,"quote":"随手记中的连续原文","draft":"只询问适用条件的两句短消息"}。
不要承诺日期，不推断科学结论。""", {"note": text, "projects": projects[:100]})
            selected = unique([p for p in projects[:100] if p["project_id"] == answer.get("project_id")])
            quote, proposed = answer["quote"], answer["draft"]
            if (not selected or not isinstance(quote, str) or not 2 <= len(quote.strip()) <= 180 or quote not in text
                    or not isinstance(proposed, str) or not 1 <= len(proposed.strip()) <= 500
                    or project and project != selected or named and not contact
                    or contact and not linked(contact, selected)):
                raise ValueError
            project = selected
            contact = contact or unique([c for c in contacts if c["display_name"] == selected["owner"]])
            reason, draft = f"根据「{quote}」建议关联这个课题，请核对。", proposed
        except Exception:
            reason = "模型没有给出可核对的关联。" + reason
    return {"project_id": project and project["project_id"], "contact_id": contact and contact["contact_id"],
            "project": project, "contact": contact, "reason": reason, "draft": draft}
