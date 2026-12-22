import { useRef, useState, type FormEvent } from "react";
import { Check, Plus } from "lucide-react";
import { Dialog } from "../components/Dialog";
import { message, requestId, type DemoState, type Mutate } from "../lib/demo";
import {
  kindLabel, statusLabel, projectReminders, type DemoProjectsData, type ProjectOpen, type ResearchItem,
  type ResearchKind, type ResearchReminder, type ResearchStatus,
} from "../lib/demoProjects";
import "../styles/demo-projects.css";

type Props = { data: DemoState; mutate: Mutate; projectId: string };
type EditorProps = Props & { meetingId?: string; close: () => void };
const kinds = Object.keys(kindLabel) as ResearchKind[];
const tracked = (kind: ResearchKind) => ["goal", "milestone", "commitment"].includes(kind);
const needsDue = (kind: ResearchKind) => kind === "milestone" || kind === "commitment";
const linkable = (kind: ResearchKind) => kind === "decision" || kind === "commitment";
const nameOf = (data: DemoState, id: string) => data.projects.find(p => p.id === id)?.name ?? "课题已不可用";
const stamp = (value: string) => new Date(value).toLocaleString("zh-CN", {
  year: "numeric", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit",
});

function outlines(data: DemoState) {
  if (data.me.role !== "teacher") return [];
  return (data as DemoProjectsData).research?.meetings ?? data.tasks.filter(t =>
    t.owner_id === data.me.id && t.project_id && t.meeting_reports?.length &&
    !t.unavailable && ["done", "review", "answered"].includes(t.status));
}

function Due({ value, change, required, busy }: {
  value: string; change: (value: string) => void; required: boolean; busy: boolean;
}) {
  return <label className="field-group">截止日期{!required && "（选填）"}
    <input className="input" type="date" min="0001-01-01" max="9999-12-31" required={required}
      value={value} disabled={busy} onChange={e => change(e.target.value)} />
  </label>;
}

function RecordEditor({ data, mutate, projectId, meetingId, close }: EditorProps) {
  const teacher = data.me.role === "teacher";
  const meetings = outlines(data);
  const source = meetings.find(m => m.id === meetingId);
  const [project, setProject] = useState(projectId || source?.project_id || data.projects[0]?.id || "");
  const [kind, setKind] = useState<ResearchKind>(teacher ? meetingId ? "decision" : "milestone" : "experiment");
  const [meeting, setMeeting] = useState(meetingId || "");
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [due, setDue] = useState("");
  const [owner, setOwner] = useState(data.me.id);
  const [publish, setPublish] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const attempt = useRef<{ key: string; id: string } | null>(null);
  const students = data.members.filter(m => m.role === "student" && m.project_ids.includes(project));
  const choices = meetings.filter(m => m.project_id === project);
  const assignable = teacher && tracked(kind);
  const canShare = teacher && owner === data.me.id && kind !== "commitment";
  const canLink = teacher && linkable(kind);
  const validOwner = owner === data.me.id ? kind !== "commitment" : students.some(s => s.id === owner);
  const invalidMeeting = !!meeting && (!canLink || !choices.some(m => m.id === meeting));
  const validProject = data.projects.some(p => p.id === project);
  const valid = validProject && validOwner && !invalidMeeting && title.trim() && (!needsDue(kind) || due);

  function resetScope(next: ResearchKind) {
    setOwner(next === "commitment" ? "" : data.me.id);
    setPublish(false);
    setError("");
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !valid) return;
    setBusy(true);
    setError("");
    try {
      const fields = { project_id: project, kind, title: title.trim(), body: body.trim(),
        due: tracked(kind) ? due : "", owner_id: assignable ? owner : data.me.id,
        public: canShare && publish, meeting_id: canLink && meeting ? meeting : null };
      const key = JSON.stringify(fields);
      if (attempt.current?.key !== key) attempt.current = { key, id: requestId() };
      await mutate("research", { ...fields, request_id: attempt.current.id });
      close();
    } catch (e) {
      setError(message(e));
      setBusy(false);
    }
  }

  return <Dialog title="新增课题记录" close={close} busy={busy}>
    <form className="project-fields" onSubmit={submit}>
      <label className="field-group">所属课题
        <select className="select" value={project} disabled={busy || !!projectId} onChange={e => {
          setProject(e.target.value); setMeeting(""); resetScope(kind);
        }}>
          {!validProject && <option value={project}>课题已不可用</option>}
          {data.projects.map(p => <option value={p.id} key={p.id}>{p.name}</option>)}
        </select>
      </label>
      <label className="field-group">记录类型
        <select className="select" value={kind} disabled={busy} onChange={e => {
          const next = e.target.value as ResearchKind;
          setKind(next); resetScope(next);
          if (!linkable(next)) setMeeting("");
          if (!tracked(next)) setDue("");
        }}>
          {kinds.filter(k => teacher || k === "experiment" || k === "finding").map(k =>
            <option key={k} value={k}>{kindLabel[k]}</option>)}
        </select>
      </label>
      {canLink && (choices.length || meeting ? <>
        <label className="research-check">
          <input type="checkbox" checked={!!meeting} disabled={busy}
            onChange={e => setMeeting(e.target.checked ? choices[0].id : "")} />
          关联本课题组会提纲
        </label>
        {meeting && <label className="field-group">组会提纲
          <select className="select" value={meeting} disabled={busy} onChange={e => setMeeting(e.target.value)}>
            {invalidMeeting && <option disabled value={meeting}>原提纲已不可用，请重选或取消关联</option>}
            {choices.map((m, i) => <option key={m.id} value={m.id}>{stamp(m.created_at)} · 提纲 {choices.length - i}</option>)}
          </select>
        </label>}
      </> : <p className="demo-meta">本课题暂无可关联的组会提纲。</p>)}
      <label className="field-group">标题
        <input className="input" required maxLength={200} value={title} disabled={busy}
          onChange={e => setTitle(e.target.value)} />
      </label>
      {assignable && <label className="field-group">负责人
        <select className="select" required value={owner} disabled={busy} onChange={e => {
          setOwner(e.target.value); setPublish(false);
        }}>
          {kind === "commitment" ? <option value="">请选择学生</option> : <option value={data.me.id}>我</option>}
          {!validOwner && owner && <option value={owner} disabled>成员已不可用</option>}
          {students.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}
        </select>
        {kind === "commitment" && !students.length && <span className="demo-meta">请先为课题添加学生。</span>}
      </label>}
      {tracked(kind) && <Due value={due} change={setDue} required={needsDue(kind)} busy={busy} />}
      <label className="field-group">说明（选填）
        <textarea className="textarea" maxLength={10000} value={body} disabled={busy}
          onChange={e => setBody(e.target.value)} />
      </label>
      {canShare ? <label className="research-check">
        <input type="checkbox" checked={publish} disabled={busy} onChange={e => setPublish(e.target.checked)} />
        向本课题成员公开标题、说明、状态和截止日期
      </label> : <p className="demo-meta">仅负责人和教师可见。</p>}
      {error && <p role="alert">{error}</p>}
      <div className="action-row">
        <button className="btn subtle" type="button" disabled={busy} onClick={close}>取消</button>
        <button className="btn btn--primary" disabled={busy || !valid}>保存记录</button>
      </div>
    </form>
  </Dialog>;
}

type Action = { label: string; status: ResearchStatus; reschedule?: boolean };

function actions(item: ResearchItem, data: DemoState): Action[] {
  const teacher = data.me.role === "teacher";
  const mine = item.owner_id === data.me.id;
  if (!tracked(item.kind) || (!teacher && (!mine || data.me.role !== "student"))) return [];
  if (item.status === "done") return teacher ? [{ label: "重新开启", status: "open" }] : [];
  const options: Action[] = [];
  if (item.status === "reported") {
    if (!teacher) return [];
    options.push({ label: "确认完成", status: "done" }, { label: "退回跟进", status: "open" });
  } else {
    if (mine) options.push(teacher ? { label: "确认完成", status: "done" } : { label: "提交完成回报", status: "reported" });
    options.push({ label: item.status === "blocked" ? "恢复跟进" : "记录进展", status: "open" });
    if (item.status !== "blocked") options.push({ label: "记录卡点", status: "blocked" });
  }
  if (teacher) options.push({ label: "修改截止日期", status: item.status, reschedule: true });
  return options;
}

function FollowUp({ item, action, teacher, mutate, close }: {
  item: ResearchItem; action: Action; teacher: boolean; mutate: Mutate; close: () => void;
}) {
  const [due, setDue] = useState(item.due);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const canDate = teacher && (action.reschedule || action.status === "open");
  const valid = note.trim() && (!action.reschedule || due !== item.due) && (!needsDue(item.kind) || due);
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || !valid) return;
    setBusy(true);
    setError("");
    try {
      await mutate("research/" + item.id + "/update", {
        version: item.version, status: action.status, note: note.trim(), ...(canDate ? { due } : {}),
      });
      close();
    } catch (e) {
      setBusy(false);
      setError(message(e));
    }
  }
  return <Dialog title={action.label} busy={busy} close={close}>
    <form className="project-fields" onSubmit={submit}>
      <strong className="research-text">{item.title}</strong>
      {item.status === "reported" && <p className="research-text">{item.history?.find(h => !h.teacher && h.status === "reported")?.note}</p>}
      {canDate && <Due value={due} change={setDue} required={needsDue(item.kind)} busy={busy} />}
      <label className="field-group">{teacher ? "教师内部备注（仅教师可见）" : "进展、困难或完成结果（教师可见）"}
        <textarea className="textarea" required maxLength={4000} value={note} disabled={busy}
          onChange={e => setNote(e.target.value)} />
      </label>
      {error && <p role="alert">{error}</p>}
      <div className="action-row">
        <button type="button" className="btn subtle" disabled={busy} onClick={close}>取消</button>
        <button className="btn btn--primary" disabled={busy || !valid}>{action.label}</button>
      </div>
    </form>
  </Dialog>;
}

function RecordCard({ data, item, mutate }: { data: DemoState; item: ResearchItem; mutate: Mutate }) {
  const [editing, setEditing] = useState<{ action: Action; item: ResearchItem }>();
  const available = actions(item, data);
  const meeting = item.meeting_id && outlines(data).find(m => m.id === item.meeting_id);
  const overdue = item.due && item.due < (data as DemoProjectsData).research.today &&
    (item.status === "open" || item.status === "blocked");
  return <article className="research-card" id={"record-" + item.id} tabIndex={-1}>
    <div className="demo-meta">
      <span>{nameOf(data, item.project_id)}</span>
      <span>{kindLabel[item.kind]}</span>
      {item.public && <span>课题公开</span>}
      {tracked(item.kind) && <span className={"research-status" + (item.status === "blocked" ? " is-warn" : "")}>
        {statusLabel[item.status]}</span>}
    </div>
    <h3>{item.title}</h3>
    {item.body && <p className="research-text">{item.body}</p>}
    <div className="demo-meta">
      {item.owner_name && <span>{tracked(item.kind) ? "负责人 " : "记录人 "}{item.owner_name}</span>}
      {item.due && <span className={overdue ? "research-overdue" : ""}>{overdue ? "已逾期 · " : "截止 "}{item.due}</span>}
      {meeting && <span>组会提纲 · {stamp(meeting.created_at)}</span>}
      <span>更新于 {stamp(item.updated_at)}</span>
    </div>
    {!!item.history?.length && <details className="research-history">
      <summary>跟进记录 · {item.history.length}</summary>
      {item.history.map(h => <div key={h.version}>
        <p className="demo-meta">{h.teacher ? "教师内部备注" : "负责人"} · {statusLabel[h.status]} · {stamp(h.created_at)}
          {h.due && " · 截止 " + h.due}</p>
        <p className="research-text">{h.note}</p>
      </div>)}
    </details>}
    {!!available.length && <div className="action-row">
      {available.map(a => <button className={a.reschedule || a.status === "open" || a.status === "blocked" ? "btn subtle" : "btn"}
        key={a.label} onClick={() => setEditing({ action: a, item })}>{a.label}</button>)}
    </div>}
    {editing && <FollowUp action={editing.action} item={editing.item} teacher={data.me.role === "teacher"}
      mutate={mutate} close={() => setEditing(undefined)} />}
  </article>;
}

export function ProjectBrief({ data, mutate, projectId, open, progress = false }: Props & {
  open: (page: ResearchReminder["page"], reminder?: ResearchReminder) => void;
  progress?: boolean;
}) {
  const [expanded, setExpanded] = useState(false);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const research = (data as DemoProjectsData).research;
  if (!research) return null;
  const matches = (entry: { project_id: string | null }) => !projectId || entry.project_id === projectId;
  const weekly = research.weekly.filter(matches);
  const reminders = progress ? projectReminders(research, projectId) : research.reminders.filter(matches);
  if (!reminders.length) return null;
  const pending = reminders.filter(r => !r.acknowledged);
  const read = reminders.filter(r => r.acknowledged);
  async function toggle(r: ResearchReminder) {
    if (busy) return;
    setBusy(r.id);
    setError("");
    try {
      await mutate("research/reminders", { id: r.id, acknowledged: !r.acknowledged });
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy("");
    }
  }
  function row(r: ResearchReminder) {
    return <div className="research-reminder" key={r.id}>
      <button className="research-jump" onClick={() => open(r.page, r)}>
        <span className="demo-meta">{r.project_id ? nameOf(data, r.project_id) : "个人计划"}
          {progress && (r.page === "reports" ? " · 查看周报 →" : r.item_id ? " · 查看记录 →" : " · 新增记录 →")}
        </span>
        <span className={r.priority === 0 ? "research-overdue" : ""}>{r.title}</span>
      </button>
      <button className="btn subtle" disabled={!!busy} onClick={() => toggle(r)}>
        {!r.acknowledged && <Check size={15} />}{r.acknowledged ? "恢复提醒" : "今天已阅"}
      </button>
    </div>;
  }
  return <section className="research-brief" aria-label={progress ? "课题提醒" : "晨间摘要"}>
    {progress ? <h2>待处理提醒 <small>{pending.length} 条</small></h2> : <>
    <div className="demo-section-head">
      <h2>晨间摘要 <small>{research.today} · 北京时间</small></h2>
      <button className="btn subtle" onClick={() => open("projects")}>查看课题记录</button>
    </div>
    <p className="demo-meta">近 7 天更新 {weekly.reduce((s, w) => s + w.updated, 0)} 条 ·
      完成 {weekly.reduce((s, w) => s + w.completed, 0)} 项 ·
      未来一周到期 {weekly.reduce((s, w) => s + w.due, 0)} 项</p>
    </>}
    {error && <p role="alert">{error}</p>}
    {pending.length ? (expanded ? pending : pending.slice(0, 5)).map(row) : <p className="demo-meta">暂无待处理提醒。</p>}
    {pending.length > 5 && <button className="btn subtle" onClick={() => setExpanded(!expanded)}>
      {expanded ? "收起提醒" : "查看全部 " + pending.length + " 条提醒"}
    </button>}
    {!!read.length && <details><summary>今天已阅 · {read.length}</summary>{read.map(row)}</details>}
  </section>;
}

type ProjectProps = Props & { meetingId?: string; open: ProjectOpen };

export default function DemoProjects(props: ProjectProps) {
  const { data, projectId, meetingId } = props;
  if (!(data as DemoProjectsData).research) return <p className="demo-meta">课题记录暂不可用。</p>;
  return <ProjectRecords key={[data.me.id, data.me.role, projectId, meetingId].join("/")} {...props} />;
}

function ProjectRecords({ data, mutate, projectId, meetingId, open }: ProjectProps) {
  const teacher = data.me.role === "teacher";
  const [editor, setEditor] = useState<string | null>(teacher && meetingId ? projectId : null);
  const [kind, setKind] = useState("");
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("");
  const term = query.trim().toLowerCase();
  const items = (data as DemoProjectsData).research.items.filter(item =>
    (!projectId || item.project_id === projectId) && (!kind || item.kind === kind) &&
    (!status || (tracked(item.kind) && item.status === status)) &&
    (!term || [item.title, item.body, item.owner_name, nameOf(data, item.project_id),
      ...item.history?.map(h => h.note) ?? []].join(" ").toLowerCase().includes(term)));
  const writable = (teacher || data.me.role === "student") && data.projects.some(p => !projectId || p.id === projectId);
  return <div className="research-page">
    <header className="demo-heading">
      <h1>课题进展</h1>
      {writable && <button className="btn btn--primary" onClick={() => setEditor(projectId)}>
        <Plus size={16} />新增记录
      </button>}
    </header>
    <ProjectBrief {...{ data, mutate, projectId }} progress open={(page, reminder) => {
      if (page !== "projects") return open(page, reminder?.project_id ?? undefined);
      if (!reminder?.item_id) return setEditor(reminder?.project_id || projectId);
      setQuery("");
      setKind("");
      setStatus("");
      requestAnimationFrame(() => {
        const card = document.getElementById("record-" + reminder.item_id);
        card?.focus({ preventScroll: true });
        card?.scrollIntoView({ block: "center" });
      });
    }} />
    <h2>课题记录 <small>{items.length} 条</small></h2>
    <div className="research-filters">
      <input className="input" type="search" value={query} placeholder="搜索标题、负责人和跟进记录"
        aria-label="搜索课题记录" onChange={e => setQuery(e.target.value)} />
      <select className="select" value={kind} aria-label="记录类型" onChange={e => {
        setKind(e.target.value);
        if (e.target.value && !tracked(e.target.value as ResearchKind)) setStatus("");
      }}>
        <option value="">全部类型</option>
        {kinds.map(k => <option key={k} value={k}>{kindLabel[k]}</option>)}
      </select>
      {(!kind || tracked(kind as ResearchKind)) && <select className="select" value={status} aria-label="跟进状态"
        onChange={e => setStatus(e.target.value)}>
        <option value="">全部状态</option>
        {Object.entries(statusLabel).map(([value, label]) => <option value={value} key={value}>{label}</option>)}
      </select>}
    </div>
    {!items.length && <p className="demo-meta">{term || kind || status ? "没有符合筛选条件的记录。" :
      writable ? "还没有课题记录。点击「新增记录」添加目标、实验或跟进事项。" : "当前课题范围还没有记录。"}</p>}
    {items.map(item => <RecordCard key={item.id} data={data} item={item} mutate={mutate} />)}
    {editor !== null && writable && <RecordEditor data={data} mutate={mutate} projectId={editor}
      meetingId={meetingId} close={() => setEditor(null)} />}
  </div>;
}
