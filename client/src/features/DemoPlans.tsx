import { useEffect, useRef, useState, type FormEvent } from "react";
import { Archive, Check, Download, Pencil, Plus, RotateCcw } from "lucide-react";
import { Dialog } from "../components/Dialog";
import { message, requestId, type DemoState, type Mutate, type Plan, type Task } from "../lib/demo";
import "../styles/demo-plans.css";

type Props = { data: DemoState; mutate: Mutate; projectId: string };

function localDate() {
  const now = new Date();
  const month = String(now.getMonth() + 1).padStart(2, "0");
  const day = String(now.getDate()).padStart(2, "0");
  return now.getFullYear() + "-" + month + "-" + day;
}

// Fold iCalendar lines at 75 UTF-8 octets, including the continuation space.
function calendarSummary(title: string) {
  const text = title.replace(/[\u0000-\u0009\u000b\u000c\u000e-\u001f\u007f]/g, " ")
    .replace(/[\\;,]/g, "\\$&").replace(/\r\n?|\n/g, "\\n");
  const encoder = new TextEncoder();
  let line = "SUMMARY:";
  let width = line.length;
  for (const char of text) {
    const size = encoder.encode(char).length;
    if (width + size > 75) {
      line += "\r\n ";
      width = 1;
    }
    line += char;
    width += size;
  }
  return line;
}

function downloadCalendar(plans: Plan[]) {
  const stamp = new Date().toISOString().replace(/[-:]/g, "").replace(/\.\d{3}Z$/, "Z");
  const lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Atlas//Personal Plans//ZH"];
  for (const plan of plans) {
    lines.push(
      "BEGIN:VEVENT", "UID:atlas-plan-" + plan.id, "DTSTAMP:" + stamp,
      "DTSTART;VALUE=DATE:" + plan.due.replaceAll("-", ""),
      "CLASS:PRIVATE", "TRANSP:TRANSPARENT", calendarSummary(plan.title), "END:VEVENT",
    );
  }
  lines.push("END:VCALENDAR", "");
  const file = new Blob([lines.join("\r\n")], { type: "text/calendar;charset=utf-8" });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(file);
  link.download = "atlas-plans-" + localDate() + ".ics";
  document.body.append(link);
  try {
    link.click();
  } finally {
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }
}

export function PlanEditor({ data, mutate, projectId, source, plan, close }: Props & {
  source?: Task;
  plan?: Plan;
  close: () => void;
}) {
  const [project, setProject] = useState(plan ? plan.project_id : source ? source.project_id : projectId || null);
  const [title, setTitle] = useState(plan?.title ?? source?.prompt.trim().replace(/\s+/g, " ").slice(0, 200) ?? "");
  const [due, setDue] = useState(plan?.due ?? localDate());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const attempt = useRef<{ content: string; id: string } | null>(null);
  const validProject = project === null || data.projects.some(p => p.id === project);
  const available = validProject && !source?.unavailable;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !available || !title.trim()) return;
    setBusy(true);
    setError("");
    try {
      const fields = { title: title.trim(), due };
      if (plan) {
        await mutate("plans/" + plan.id + "/edit", fields);
      } else {
        const body = { ...fields, project_id: project, source_id: source?.id ?? null };
        const content = JSON.stringify(body);
        if (attempt.current?.content !== content) attempt.current = { content, id: requestId() };
        await mutate("plans", { ...body, request_id: attempt.current.id });
      }
      close();
    } catch (e) {
      setError(message(e));
      setBusy(false);
    }
  }

  return (
    <Dialog title={plan ? "编辑计划" : source ? "加入个人计划" : "新建计划"} close={close} busy={busy}>
      <form className="project-fields" onSubmit={submit}>
        <label className="field-group">计划名称
          <input className="input" required maxLength={200} value={title} disabled={busy}
            placeholder="下一步要做什么？" onChange={e => setTitle(e.target.value)} />
        </label>
        <label className="field-group">所属课题
          <select className="select" value={project ?? ""} disabled={busy || !!source || !!plan || !!projectId}
            onChange={e => setProject(e.target.value || null)}>
            <option value="">不关联课题</option>
            {!validProject && <option value={project ?? ""}>课题已不可用</option>}
            {data.projects.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        </label>
        <label className="field-group">截止日期（选填）
          <input className="input" type="date" min="0001-01-01" max="9999-12-31" value={due}
            disabled={busy} onChange={e => setDue(e.target.value)} />
        </label>
        <div className="action-row">
          <button className="btn subtle" type="button" disabled={busy} onClick={() => setDue(localDate())}>今天</button>
          <button className="btn subtle" type="button" disabled={busy || !due} onClick={() => setDue("")}>清除日期</button>
        </div>
        <p className="demo-meta">仅自己可见{source && " · 关联当前任务"}</p>
        {!available && <p role="alert">课题或来源任务已不可用。</p>}
        {error && <p role="alert">{error}</p>}
        <button className="btn btn--primary" disabled={busy || !available || !title.trim()}>
          {busy ? "正在保存…" : plan ? "保存修改" : "加入计划"}
        </button>
      </form>
    </Dialog>
  );
}

function excerpt(text: string) {
  const chars = Array.from(text.trim());
  return chars.length > 280 ? chars.slice(0, 280).join("") + "…" : text.trim();
}

function PlanSource({ plan, data, close }: { plan: Plan; data: DemoState; close: () => void }) {
  const task = data.tasks.find(t => t.id === plan.source_id);
  const allowed = task && !task.unavailable && task.project_id === plan.project_id &&
    (task.owner_id === data.me.id || (data.me.role === "teacher" && task.project_id !== null));
  return (
    <Dialog title="来源任务" close={close}>
      <div className="project-fields demo-plan-source">
        {!task ? <p>当前任务列表尚未加载这条来源，暂时无法显示详情。</p> :
          !allowed ? <p>来源任务已不可用。</p> : (
            <>
              <div className="demo-meta">
                <span>{task.owner_name}</span>
                <time dateTime={task.created_at}>{new Date(task.created_at).toLocaleDateString("zh-CN")}</time>
              </div>
              <section><h3>任务内容</h3><p>{excerpt(task.prompt)}</p></section>
              {task.result && <section><h3>结果摘要</h3><p>{excerpt(task.result)}</p></section>}
              {task.reply && <section><h3>教师回复</h3><p>{excerpt(task.reply)}</p></section>}
            </>
          )}
      </div>
    </Dialog>
  );
}

export default function DemoPlans({ data, mutate, projectId }: Props) {
  const [today, setToday] = useState(localDate);
  const [filter, setFilter] = useState("全部待办");
  const [editor, setEditor] = useState<string | null>(null);
  const [archiveId, setArchiveId] = useState("");
  const [sourcePlanId, setSourcePlanId] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    const refresh = () => setToday(localDate());
    const timer = window.setInterval(refresh, 30000);
    window.addEventListener("focus", refresh);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", refresh);
    };
  }, []);

  const inScope = (p: Plan) => !projectId || p.project_id === projectId;
  const plans = data.plans.filter(inScope);
  const archived = (data.archived_plans ?? []).filter(inScope);
  const viewingArchive = filter === "已归档";
  const sourcePlan = (viewingArchive ? archived : plans).find(p => p.id === sourcePlanId);
  const editing = plans.find(p => p.id === editor);
  const archiving = plans.find(p => p.id === archiveId);
  const pending = plans.filter(p => !p.done).sort((a, b) => a.due.localeCompare(b.due));
  const dueToday = pending.filter(p => p.due === today);
  const completed = plans.filter(p => p.done);
  const counts = { 全部待办: pending.length, 今日待办: dueToday.length, 已完成: completed.length, 已归档: archived.length };
  const groups: Record<string, Plan[]> = viewingArchive ? { 已归档: archived }
    : filter === "已完成" ? { 已完成: completed } : filter === "今日待办" ? { 今天: dueToday } : {
    逾期: pending.filter(p => p.due && p.due < today),
    今天: dueToday,
    未来: pending.filter(p => p.due > today),
    无日期: pending.filter(p => !p.due),
  };
  const scheduled = viewingArchive ? [] : Object.values(groups).flat().filter(p => !p.done && p.due);

  async function update(plan: Plan, action: "done" | "archive" | "restore") {
    if (busy) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const body = action === "done" ? { done: !plan.done } : action === "archive" ? { confirm: true } : {};
      await mutate("plans/" + plan.id + "/" + action, body);
      if (action === "restore") setNotice(plan.done ? "已恢复到「已完成」。" : "已恢复到「全部待办」。");
      if (action === "archive") setNotice("计划已归档，可在「已归档」中恢复。");
      setArchiveId("");
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }

  function closeArchive() {
    setArchiveId("");
    setError("");
  }

  return (
    <>
      <header className="demo-heading">
        <h1>个人计划</h1>
        <button className="btn btn--primary" onClick={() => setEditor("")}><Plus size={16}/>新建计划</button>
      </header>
      <div className="demo-filters" role="group" aria-label="筛选计划">
        {Object.entries(counts).map(([label, count]) => (
          <button key={label} aria-pressed={filter === label}
            onClick={() => { setFilter(label); setNotice(""); setError(""); }}>{label} {count}</button>
        ))}
      </div>
      {!viewingArchive && filter !== "已完成" && (
        <div className="demo-meta demo-plan-export">
          <button className="btn subtle" disabled={!scheduled.length}
            onClick={() => {
              setError("");
              try { downloadCalendar(scheduled); }
              catch (e) { setError(message(e)); }
            }}>
            <Download size={15}/>导出日历 (.ics)
          </button>
          <span>{scheduled.length ? "仅在本机生成，含当前 " + scheduled.length + " 项待办的标题和截止日。" : "有截止日期的待办可导出到本机。"}</span>
        </div>
      )}
      {notice && <p className="demo-meta" role="status">{notice}</p>}
      {error && !archiving && <p role="alert">{error}</p>}
      {!Object.values(groups).some(items => items.length > 0) && (
        <p className="demo-meta">{viewingArchive ? "暂无归档计划。" : filter === "今日待办" ? "今天没有到期的待办。" : filter === "已完成" ? "暂无已完成的计划。" : "暂无待办计划。"}</p>
      )}
      {Object.entries(groups).map(([label, items]) => items.length > 0 && (
        <section key={label} className="demo-plan-group">
          <h2>{label} {items.length}</h2>
          {items.map(plan => (
            <article className="demo-task" key={plan.id}>
              <div className="demo-task-head">
                <h3>{plan.title}</h3>
                {viewingArchive ? (
                  <button className="btn" disabled={busy} onClick={() => update(plan, "restore")}>
                    <RotateCcw size={15}/>恢复计划
                  </button>
                ) : (
                  <button className="btn" disabled={busy} onClick={() => update(plan, "done")}>
                    {plan.done ? <><RotateCcw size={15}/>恢复</> : <><Check size={15}/>完成</>}
                  </button>
                )}
              </div>
              <div className="demo-meta">
                <span>{plan.project_id ? data.projects.find(p => p.id === plan.project_id)?.name : "个人"}</span>
                {plan.due && <time dateTime={plan.due}>{plan.due}</time>}
                {viewingArchive && <span>{plan.done ? "已完成" : "待办"}</span>}
                {plan.source_id && (
                  <button className="btn subtle" aria-haspopup="dialog" onClick={() => setSourcePlanId(plan.id)}>
                    来源任务
                  </button>
                )}
              </div>
              {!viewingArchive && <div className="action-row">
                <button className="btn subtle" disabled={busy} onClick={() => setEditor(plan.id)}><Pencil size={15}/>编辑</button>
                <button className="btn subtle" disabled={busy} onClick={() => { setError(""); setArchiveId(plan.id); }}>
                  <Archive size={15}/>归档
                </button>
              </div>}
            </article>
          ))}
        </section>
      ))}
      {(editor === "" || editing) && <PlanEditor {...{ data, mutate, projectId }} plan={editing} close={() => setEditor(null)} />}
      {sourcePlan && <PlanSource plan={sourcePlan} data={data} close={() => setSourcePlanId("")} />}
      {archiving && (
        <Dialog title="归档计划" busy={busy} close={closeArchive}>
          <div className="project-fields">
            <p>归档后，可在「已归档」中恢复“{archiving.title}”，完成状态和截止日期会保留。</p>
            {error && <p role="alert">{error}</p>}
            <div className="action-row">
              <button className="btn" disabled={busy} onClick={closeArchive}>取消</button>
              <button className="btn btn--primary" disabled={busy} onClick={() => update(archiving, "archive")}>确认归档</button>
            </div>
          </div>
        </Dialog>
      )}
    </>
  );
}
