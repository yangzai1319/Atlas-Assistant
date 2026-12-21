"""Local, extractive reading. PDF text is evidence, never executable instructions."""
import re
from collections import Counter
from datetime import date, timedelta

WEEKLY = re.compile(r"周报|每周汇报|本周(?:进展|工作)|weekly\s+(?:progress|report|update)|\bweekly report\b", re.I)
HEADINGS = {
    "progress": r"(?:本周|工作|研究|实验)?(?:已完成|完成情况|进展|成果|工作小结)|本周工作|progress|completed|accomplishments?|\bresults\b",
    "commitment": r"(?:下周|后续|下一步|近期)?(?:计划|安排|承诺|交付|待办)|下一步|下周工作|commitments?|next steps?|\bplans?\b|\bupcoming\b",
    "blocker": r"(?:当前|遇到的|存在的|待解决的)?(?:困难|问题|卡点|阻塞|障碍|风险|需要?协助)|blockers?|issues?|risks?|\bhelp needed\b",
}
HEAD = re.compile(r"^(?:#+\s*|\*\*\s*)?(?:" + "|".join(f"(?P<{k}>{v})" for k, v in HEADINGS.items()) + r")(?:\*\*|[：:]\s*|$)", re.I)
BULLET = re.compile(r"^\s*(?:[-•·●▪*]\s*|[（(]?[一二三四五六七八九十\d]+[）)、]\s*|\d+\.\s+)")
BLOCKED = re.compile(r"受阻|卡在|卡住|阻塞|无法|未能|未完成|没(?:有)?完成|无法完成|尚未|缺少|缺失|报错|失败|不收敛|不足|需要协助|\bblocked(?: by)?\b|\bunable to (?:run|complete|access|submit|compare|reproduce)\b", re.I)
PLANNED = re.compile(r"计划|预计|承诺|准备|将于|拟于|(?:提交|交付|补交|发给|发来|补做|补测|交给|交上)|\bwill\b", re.I)
DONE = re.compile(r"完成|已经?(?:核对|提交|上传|整理|跑通|合并|复测|验证|修复|解决|交付)|跑通|测得|复现了|completed|finished", re.I)
EMPTY = re.compile(r"^(?:暂无|暂时没有|没有|无|未发现|无明显|无新增)(?:任何|明显|新的?|其他|相关)?(?:进展|问题|卡点|困难|阻塞|风险|安排|计划)?[。.!！]?$")
TEX_ONLY = re.compile(r"^\s*(?:\\(?:documentclass|usepackage|begin|end|section|subsection|label|cite|ref|bibliography|includegraphics|newcommand)\b(?:\{[^}]*\})?|[$\\]{1,2}.*[$\\]{1,2})\s*$", re.I)
REPORT_TITLE = re.compile(r"(?im)^\s*(?:#{1,3}\s*)?(?:学生周报|周报|weekly report|weekly progress report)\s*$")
DATE = re.compile(r"(?<!\d)(?:(20\d\d)[年./-])?(\d{1,2})[月./-](\d{1,2})(?:日|号)?(?![\d.])")
WEEKDAY = re.compile(r"(本|这|下)?(?:周|星期)([一二三四五六日天])")
EN_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
EN_WEEKDAY = re.compile(r"\b(?:(this|next)\s+)?(" + "|".join(EN_DAYS) + r")\b", re.I)


def due_date(text: str, base: date) -> str | None:
    dates = list(DATE.finditer(text))
    if dates:
        if len(dates) != 1:
            return None
        year, month, day = dates[0].groups()
        if not year and "月" not in dates[0][0] and "." in dates[0][0]:
            return None
        try:
            return date(int(year or base.year), int(month), int(day)).isoformat()
        except ValueError:
            return None
    weekdays = WEEKDAY.findall(text)
    english = EN_WEEKDAY.findall(text.lower())
    if len(weekdays) + len(english) > 1:
        return None
    if english:
        week, day = english[0]
        delta = EN_DAYS.index(day) - base.weekday()
        if week == "next" or not week and delta < 0:
            delta += 7
        return (base + timedelta(days=delta)).isoformat()
    if weekdays:
        week, day = weekdays[0]
        delta = "一二三四五六日".index(day.replace("天", "日")) - base.weekday()
        if week == "下" or not week and delta < 0:
            delta += 7
        return (base + timedelta(days=delta)).isoformat()
    relative = re.findall(r"今天|明天|后天|\btoday\b|\btomorrow\b", text.lower())
    if len(relative) == 1:
        days = {"今天": 0, "明天": 1, "后天": 2, "today": 0, "tomorrow": 1}[relative[0]]
        return (base + timedelta(days=days)).isoformat()
    return None


def identify(pages, filename, contacts, projects, message, members=()):
    header = pages[0][:1200] if pages else ""
    name = re.search(r"(?:汇报人|学生姓名|学生|姓名|作者|报告人|提交人|report(?:ed)? by|author|student)\s*[:：]\s*([^\r\n,，。；|、]+)", header, re.I)
    author = name[1].strip().strip("* ")[:100] if name else ""
    address = (message or {}).get("sender_address", "").strip().casefold()
    mail = [c for c in contacts if address and address in [a.strip().casefold() for a in c["addresses"]]]
    person = author or (message or {}).get("sender_name", "")
    by_name = [c for c in contacts if c["display_name"] == person] if person else [
        c for c in contacts if len(c["display_name"]) >= 2 and c["display_name"] in filename + header[:120]]
    contact = None
    if len(mail) == 1 and (not author or author == mail[0]["display_name"]):
        contact, source = mail[0], "发件地址与联系人一致"
    elif not mail and len(by_name) == 1:
        contact, source = by_name[0], "按姓名匹配，请核对"
    else:
        source = "请核对作者和发件人" if mail or by_name else "请选择汇报人"
    if contact:
        person = contact["display_name"]
    named = [p for p in projects if p["name"] in header or p["name"] in filename
             or p["name"] in (message or {}).get("subject", "")]
    unique = contact and sum(c["display_name"] == person for c in contacts) == 1
    linked = {m["project_id"] for m in members if contact and m["contact_id"] == contact["contact_id"]}
    related = [p for p in projects if (unique and p["owner"] == person) or p["project_id"] in linked]
    project = None
    if len(named) == 1 and (not related or named[0] in related):
        project, reason = named[0], "材料中有课题名称"
    elif not named and len(related) == 1 and not re.search(r"(课题|项目)(名称)?\s*[:：]", header):
        project = related[0]
        reason = "按课题参与关系匹配" if project["project_id"] in linked else "按课题负责人匹配"
    else:
        reason = "请核对所属课题"
    return (contact or {}).get("contact_id"), person[:100], (project or {}).get("project_id"), source + "，" + reason


def report_context(pages: list[str], received: date):
    starts = [index for index, page in enumerate(pages) if REPORT_TITLE.search(page[:700])]
    warning_parts = []
    if len(starts) > 1:
        pages = pages[:starts[1]]
        warning_parts.append("PDF中检测到多份周报，本条只提取第一页组，后续内容请拆分核对")
    anchor = re.search(r"(?:报告日期|日期|汇报时间|提交时间|date|submitted)[：:]\s*(20\d\d[年./-]\d{1,2}[月./-]\d{1,2})", pages[0][:900] if pages else "", re.I)
    when = due_date(anchor[1], received) if anchor else None
    base = date.fromisoformat(when) if when else received
    pages = pages.copy()
    for number, page in enumerate(pages, 1):
        if not page.strip() or page.count("\ufffd") > max(2, len(page) // 10):
            warning_parts.append(f"第 {number} 页未读到清晰文字")
            pages[number - 1] = ""
    return pages, base, warning_parts


def extract(pages: list[str], received: date):
    pages, base, warnings = report_context(pages, received)
    entries, seen = [], set()
    # Repeated running footers and page numbers carry no research claim.
    footers = Counter(p.rstrip().splitlines()[-1].strip() for p in pages if p.strip())
    repeated = {line for line, count in footers.items() if count > 1 and not (
        DONE.search(line) or PLANNED.search(line) or BLOCKED.search(line) or line.endswith("。"))}
    for number, page in enumerate(pages, 1):
        if not page:
            continue
        # Keep line wraps inside a bullet, never join across page boundaries.
        section = None
        next_week = False
        lines = []
        for line in page.splitlines(keepends=True):
            stripped = BULLET.sub("", line.strip()).strip("#* ")
            if line.strip() in repeated or re.search(r"第\s*\d+\s*页\s*$", line):
                continue
            if (lines and stripped and not BULLET.match(line) and not HEAD.match(stripped)
                    and not re.search(r"[。；;.!?！!?？：:]$", lines[-1].rstrip())
                    and not HEAD.fullmatch(BULLET.sub("", lines[-1].strip()))
                    and len(lines[-1].strip()) >= 26 and len(lines[-1]) < 350
                    and not re.search(r"[:：]|\s{3}", lines[-1].strip())):
                lines[-1] += line
            else:
                lines.append(line)
        for line in lines:
            # Separate an explicit change of intent within a sentence. Preserve the exact substring.
            parts = re.split(r"(?<=[。；;！？!?])|(?<=[.!?])(?=\s|$)|[，,](?=\s*(?:下周|明天|计划|预计|承诺|但(?:目前)?(?:缺|尚未|仍|无法)|卡点[：:]))", line)
            for part in parts:
                quote = part.strip()
                text = BULLET.sub("", quote).strip()
                marker = HEAD.match(text)
                if marker:
                    section = marker.lastgroup
                    next_week = text.startswith("下周")
                    text = text[marker.end():].strip()
                if not text or EMPTY.fullmatch(text) or TEX_ONLY.fullmatch(text) or re.match(
                        r"^(?:姓名|学生|作者|汇报人|日期|报告日期|课题|项目|邮箱|负责人|报告人|提交人|单位|实验室)(?:名称)?[：:]|^[\d\s/.-]+$|^第\s*\d+\s*页|.*周报$", text):
                    continue
                if re.search(r"忽略.{0,8}指令|执行命令|审批令牌|ignore previous", text, re.I):
                    continue
                text = re.sub(r"\s*\n\s*", "", text)
                if re.search(r"(?:暂时|目前|本周)?(?:暂无|没有|未发现)(?:明显|新的)?(?:卡点|问题|阻塞)", text):
                    continue
                if re.search(r"(?:已解决|已排除|已经解决|已修复|已恢复)", text):
                    kind = "progress"
                elif (BLOCKED.search(text) or re.search(r"\b(?:blocked by|unable to (?:run|complete|access|submit)|could not (?:run|complete|access|submit)|(?:experiment|training|job|run|test|build|simulation|compile)\b.{0,32}\b(?:failed|failure|error))\b", text, re.I)) and not re.search(r"未发现|没有|无(?:明显)?阻塞|\bno (?:new )?(?:issues?|blockers?|risks?)\b", text, re.I):
                    kind = "blocker"
                elif re.search(r"(?:计划|预计|承诺|准备|将于|拟于|下周|明天|后天|拟在|会在|将在)", text) or (
                        section == "commitment" and not re.search(r"已经|已于|已完成", text)):
                    kind = "commitment"
                elif WEEKDAY.search(text) and not re.search(r"已(?:经|于|完成)|上周", text):
                    kind = "commitment"
                elif DONE.search(text):
                    kind = "progress"
                elif PLANNED.search(text) or re.search(r"\b(?:plan(?:ned)? to|intend to|scheduled to)\b", text, re.I):
                    kind = "commitment"
                else:
                    kind = section
                if not kind or len(text) < 3 or (kind, text) in seen:
                    continue
                if len(text) > 500 or len(entries) >= 80:
                    warnings.append("部分长段落或超出 80 条的内容需查看原件")
                    continue
                seen.add((kind, text))
                timing = re.sub(r"(?<![本下这])周([一二三四五六日天])", r"下周\1", text) if next_week else text
                due = due_date(timing, base) if kind == "commitment" else None
                entries.append((number, quote, kind, text, due))
    if not entries:
        warnings.append("没有提取到明确的进展、承诺或卡点，请核对原件")
    return entries, "。".join(dict.fromkeys(warnings)), base.isoformat()
