"""Deterministic recommendations. No I/O, model calls or execution permissions."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Annotated

from pydantic import Field

from app.projects import Input, Title

Clock = Annotated[str, Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")]


class Schedule(Input):
    offset: int = Field(480, ge=-720, le=840)
    morning: Clock = "08:00"
    quiet_start: Clock = "22:00"
    quiet_end: Clock = "07:00"
    minutes: int = Field(180, ge=0, le=1440)
    compute_available: bool = True
    silence_days: int = Field(10, ge=0, le=90)
    desk_limit: int = Field(3, ge=0, le=3)
    auto_reports: bool = True
    auto_followup: bool = True
    auto_compare: bool = False

    def local(self, now: datetime) -> datetime:
        return now.astimezone(timezone(timedelta(minutes=self.offset)))

    def quiet(self, now: datetime) -> bool:
        start, end = self.quiet_start, self.quiet_end
        clock = self.local(now).strftime("%H:%M")
        if start > end:
            return clock >= start or clock < end
        return start <= clock < end


class Estimate(Input):
    minutes: int = Field(30, ge=1, le=1440)
    compute: bool = False


class Policy(Input):
    priority: int = Field(2, ge=1, le=3)
    keywords: list[Title] = Field(default_factory=list, max_length=20)
    sources: list[Title] = Field(default_factory=list, max_length=32)
    estimates: dict[Title, Estimate] = Field(default_factory=dict, max_length=500)


@dataclass
class Notice:
    project_id: str | None
    kind: str
    key: str
    priority: int
    title: str
    reason: str
    suggestion: str
    payload: dict = field(default_factory=dict)

    @property
    def identity(self) -> str:
        return json.dumps([self.project_id, self.kind, self.key], ensure_ascii=False)


def template(action: dict) -> dict:
    return {k: action[k] for k in ("title", "acceptance", "prerequisite", "approval")}


def pattern(action: dict) -> str:
    return json.dumps(template(action), ensure_ascii=False, sort_keys=True)


def relevant_terms(text: str) -> set[str]:
    words = set(re.findall(r"[a-z0-9][a-z0-9.+_-]{2,}", text.casefold()))
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", text):
        words.update(run[i:i+2] for i in range(len(run)-1))
    return words


def reviews(data: dict, local: datetime) -> list[Notice]:
    items = []
    for decision in data["decisions"]:
        if decision["status"] != "decided":
            continue
        age = (local.date() - datetime.fromisoformat(decision["updated_at"]).astimezone(local.tzinfo).date()).days
        basis = next((e for e in data["evidence"] if e["id"] == decision["evidence_id"]), None)
        terms = relevant_terms(" ".join([decision["title"], decision["outcome"], decision["rationale"],
                                         basis["summary"] if basis else ""]))
        related = [e for e in data["evidence"] if e["created_at"] > decision["updated_at"]
                   and terms.intersection(relevant_terms(e["summary"]))]
        disputed = [e for e in related if e["confidence"] == "disputed"]
        evidence = related[0] if related else None
        recent_reports = [e for e in related if e.get("report", {}).get("kind") in ("progress", "blocker")]
        if recent_reports:
            evidence = recent_reports[0]
        if not evidence and age < 7:
            continue
        trigger = "有争议的新证据" if disputed else "相关新证据" if evidence else "每周复查"
        reason = f"原结论「{decision['outcome'][:200]}」，依据「{decision['rationale'][:200]}」。"
        if evidence:
            if disputed and evidence != disputed[0]:
                reason += f"最新材料「{evidence['summary'][:150]}」。"
            reason += f"{trigger}「{(disputed or related)[0]['summary'][:300]}」。"
        else:
            reason += "本周尚无匹配的新证据。"
        key = f"{decision['id']}/{decision['updated_at']}/{age // 7}/{evidence['id'] if evidence else ''}"
        payload = {"decision_id": decision["id"], "evidence_id": evidence and evidence["id"]}
        if recent_reports:
            report = evidence["report"]
            trigger = "对照新周报"
            payload.update(report_id=report["report_id"], line_id=report["line_id"], page=report["page"],
                           quote=evidence["source_excerpt"], outcome=decision["outcome"])
            reason = "周报和此前决定涉及相同内容，请核对两者的实验条件。"
        items.append(Notice(decision["project_id"], "review", key, 2 if recent_reports else 3 if disputed else 1,
                            f"{trigger} · {decision['title']}", reason,
                            "请核对原文和适用条件，再决定是否更新。", payload))
    return items


def evaluate(data: dict, commitments: list[dict], policy: Policy, local: datetime,
             signals: dict, source_types: dict) -> tuple[list[Notice], list[dict]]:
    project = data["project"]
    today = local.date()
    pid = project["project_id"]
    items: list[Notice] = []
    tasks: list[dict] = []
    active = project["status"] == "active"
    nearest = None
    for obj in commitments + (data["milestones"] if active else []):
        due = obj["due_date"]
        if not due or obj.get("result") or obj.get("status") == "done":
            continue
        days = (date.fromisoformat(due) - today).days
        nearest = min(days, nearest) if nearest is not None else days
        if days > 3:
            continue
        who = obj.get("person")
        stage = "已逾期" if days < 0 else "今天到期" if days == 0 else "即将到期"
        label = f"{who}在周报中的承诺" if obj.get("report_id") else (
            f"{who}的承诺" if obj.get("direction") == "incoming" else f"对{who}的承诺" if who else "节点")
        items.append(Notice(pid, "commitment" if who else "deadline",
                            f"{obj['id']}/{obj['updated_at']}/{stage}", 3 if days <= 0 else 2,
                            f"{stage} · {obj['title']}", f"{label}的截止日为 {due}。",
                            "核对交付，记录兑现结果或重新约定日期。" if who else "查看节点，核对交付进度。",
                            {"id": obj["id"]}))
    if not active:
        return items, tasks

    goals = relevant_terms(project["goal"])
    terms = policy.keywords or sorted(relevant_terms(project["name"]) | goals)
    hold = ""
    for alias in dict.fromkeys(policy.sources):
        records = signals.get(alias, "来源已移除或暂不可用")
        if isinstance(records, str):
            if source_types.get(alias) == "log" and not hold:
                hold = "等待仿真日志恢复"
            items.append(Notice(pid, "source", alias, 2, f"无法读取 · {alias}", records,
                                "检查服务端来源和读取权限，下一轮将重试。"))
            continue
        for record in records:
            key = json.dumps([alias, record["key"]])
            if source_types[alias] == "log":
                hold = "先复核仿真异常"
                items.append(Notice(pid, "research", key, 3, record["title"],
                                    f"{alias} · {record['detail']}\n可能原因是{record['cause']}",
                                    record["next"], {"source": alias, "ref": record["key"]}))
            else:
                text = (record["title"] + " " + record["detail"]).casefold()
                matches = [word for word in terms if word.casefold() in text]
                if matches:
                    items.append(Notice(pid, "opportunity", key, 1, record["title"],
                                        f"{alias} · 匹配「{'、'.join(matches[:4])}」\n{record['detail']}",
                                        "核对原文及适用条件，再决定是否纳入课题证据。",
                                        {"source": alias, "ref": record["ref"], "published": record["published"]}))

    items.extend(reviews(data, local))
    repeats: dict[str, list[dict]] = defaultdict(list)
    for action in data["actions"]:
        if action["status"] == "done":
            repeats[pattern(action)].append(action)
            continue
        if action["status"] == "blocked":
            items.append(Notice(pid, "blocker", action["id"] + action["updated_at"], 2,
                                f"行动受阻 · {action['title']}", action["prerequisite"], action["acceptance"]))
            continue
        estimate = policy.estimates.get(action["id"], Estimate())
        urgency = 2 if nearest is not None and nearest <= 0 else 1 if nearest is not None and nearest <= 3 else 0
        matches = goals.intersection(relevant_terms(action["title"] + " " + action["acceptance"]))
        info = ["课题优先级" + ("", "低", "中", "高")[policy.priority], project["goal"][:100]]
        if matches:
            info.append("关联目标词「" + "、".join(sorted(matches)[:3]) + "」")
        if urgency:
            info.append("课题有到期事项" if urgency == 2 else "课题三天内有交付")
        if action["approval"] == "required":
            info.append("执行前需审批")
        if action["prerequisite"]:
            info.append("先核对 " + action["prerequisite"])
        tasks.append({"project_id": pid, "id": action["id"], "title": action["title"],
                      "score": urgency * 8 + policy.priority * 2 + bool(matches), "reason": " · ".join(info),
                      "minutes": estimate.minutes, "compute": estimate.compute,
                      "deferred": hold if estimate.compute else ""})
    for key, group in repeats.items():
        if len(group) >= 3:
            sample = group[0]
            items.append(Notice(pid, "candidate", key, 1, f"每周跟进 · {sample['title']}",
                                f"已完成 {len(group)} 次相同行动。完成标准为「{sample['acceptance']}」。",
                                "确认后每 7 天按原条件创建待办，有未完成项时跳过。只建待办，执行仍需独立确认。",
                                template(sample)))
    idle = (today - datetime.fromisoformat(project["updated_at"]).astimezone(local.tzinfo).date()).days
    if idle >= 7:
        items.append(Notice(pid, "idle", project["updated_at"], 1, "课题已一周未更新",
                            f"上次更新于 {project['updated_at'][:10]}，目标为「{project['goal'][:120]}」。",
                            "查看进展受阻的原因，选一件可以先做的事。"))
    return items, tasks


def allocate(tasks: list[dict], schedule: Schedule) -> list[dict]:
    remaining = schedule.minutes
    tasks.sort(key=lambda task: (-task["score"], task["minutes"], task["id"]))
    for task in tasks:
        if task["compute"] and not schedule.compute_available:
            task["deferred"] = "等待算力"
        if not task["deferred"]:
            if task["minutes"] > remaining:
                task["deferred"] = "剩余时间不足"
            else:
                remaining -= task["minutes"]
    return sorted(tasks, key=lambda task: bool(task["deferred"]))
