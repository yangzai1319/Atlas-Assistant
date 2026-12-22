import { useRef, useState } from "react";
import { Dialog } from "../components/Dialog";
import { message, requestId, type DemoState, type Mutate, type Report } from "../lib/demo";
import "../styles/demo-meeting.css";

type Props = {
  data: DemoState;
  mutate: Mutate;
  projectId: string;
  onOpenProject?: (projectId: string, meetingId?: string) => void;
  onOpenTasks?: () => void;
};
type Scope = { project: string; days: number; ids: string[] };
const LIMIT = 24;
const status = { submitted: "待审阅", revise: "待修订", accepted: "已确认", superseded: "历史版本" };

function roster(data: DemoState, project: string, days: number) {
  const students = data.members.filter((m) => m.role === "student" && m.project_ids.includes(project));
  const members = new Map(students.map((m) => [m.id, m.name]));
  const since = days ? Date.now() - days * 86_400_000 : -Infinity;
  const latest = new Map<string, Report>();
  for (const report of data.reports) {
    if (report.project_id !== project || report.status === "superseded" || !members.has(report.owner_id)) continue;
    const time = Date.parse(report.created_at);
    if (!Number.isFinite(time) || time < since) continue;
    const previous = latest.get(report.owner_id);
    if (!previous || time > Date.parse(previous.created_at)) latest.set(report.owner_id, report);
  }
  const reports = [...latest.values()].sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at));
  const missing = students.filter((m) => !latest.has(m.id)).map((m) => m.name);
  return { reports, missing, members };
}

function fields(report: Report) {
  return [
    ["进展", report.progress],
    ["困难", report.blockers.trim() || "未填写"],
    ["下周计划", report.plan],
  ];
}

function period(days: number) {
  return days ? "近 " + days + " 天" : "全部时间";
}

function download(project: string, days: number, reports: Report[], missing: string[]) {
  // Keep user-provided text literal in Markdown viewers, including links and embedded media.
  const plain = (text: string) => text.replace(/[\r\n]+/g, " ").replace(/([\\`*_{}[\]()<>#!|~&])/g, "\\$1");
  const lines = [
    "# " + plain(project) + " · 组会资料", "",
    period(days) + " · 已选 " + reports.length + " 份周报", "",
    "未交人员（" + missing.length + "）" + (missing.length ? "　" + missing.map(plain).join("、") : "　无"), "",
  ];
  for (const report of reports) {
    lines.push("## " + plain(report.owner_name) + " · " + plain(report.title), "",
      new Date(report.created_at).toLocaleDateString("zh-CN") + " · v" + report.version + " · " + status[report.status], "");
    for (const [label, value] of fields(report)) {
      lines.push("### " + label, "", "    " + value.replace(/\r\n?|\n/g, "\n    "), "");
    }
  }
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/markdown;charset=utf-8" }));
  link.download = "组会资料-" + new Date().toISOString().slice(0, 10) + ".md";
  document.body.append(link);
  try {
    link.click();
  } finally {
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }
}

function MeetingRow({ report, name, checked, disabled, toggle }: {
  report: Report;
  name: string;
  checked: boolean;
  disabled: boolean;
  toggle: () => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const items = fields(report);
  const long = items.some(([, text]) => text.length > 130);
  return (
    <article className="meeting-row">
      <label className="meeting-person">
        <input type="checkbox" checked={checked} disabled={disabled} onChange={toggle} aria-label={name} />
        <strong>{name}</strong>
        <span>{report.title}</span>
        <small>{new Date(report.created_at).toLocaleDateString("zh-CN")} · v{report.version} · {status[report.status]}</small>
      </label>
      <dl>
        {items.map(([label, value]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{long && !expanded && value.length > 130 ? value.slice(0, 130) + "…" : value}</dd>
          </div>
        ))}
      </dl>
      {long && (
        <button type="button" className="btn subtle" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
          {expanded ? "收起" : "展开全文"}
        </button>
      )}
    </article>
  );
}

type Outline = { id: string; created_at: string; meeting_reports: string[]; result: string | null };
type Page = { items: Outline[]; next: number | null };

function OutlineHistory({ data, projectId, mutate, onOpenProject }: Props) {
  const [page, setPage] = useState<Page>();
  const [opened, setOpened] = useState<Outline>();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const current = data.tasks.find((task) => task.id === opened?.id);
  const visible = opened && (!current || (current.owner_id === data.me.id && current.project_id === projectId &&
    !current.unavailable && ["done", "answered"].includes(current.status) && current.result.trim()));

  async function load(before?: number, taskId?: string, record = false) {
    setLoading(true);
    setError("");
    try {
      const result = await mutate("meetings/history", {
        project_id: projectId, before, task_id: taskId,
      }) as Page;
      if (taskId) {
        const item = result.items[0];
        if (item?.id !== taskId || !item.result?.trim()) throw new Error("提纲已不可用。");
        setOpened(item);
        if (record) onOpenProject?.(projectId, item.id);
      } else {
        setPage({ ...result, items: before ? [...(page?.items ?? []), ...result.items] : result.items });
        setOpened(undefined);
      }
    } catch (e) {
      setOpened(undefined);
      setError(message(e));
    } finally {
      setLoading(false);
    }
  }

  return (
    <section className="meeting-history">
      <button className="btn" type="button" disabled={loading} aria-expanded={!!page}
        onClick={() => { if (page) { setPage(undefined); setOpened(undefined); } else void load(); }}>
        {page ? "收起历史提纲" : "历史提纲"}
      </button>
      {page && <>
        {!page.items.length && <p className="quiet">本课题暂无已生成的提纲。</p>}
        {page.items.length > 0 && <select aria-label="选择历史提纲" className="select" value={opened?.id ?? ""}
          disabled={loading} onChange={(e) => void load(undefined, e.target.value)}>
          <option value="" disabled>选择已生成的提纲</option>
          {page.items.map((item) => <option key={item.id} value={item.id}>
            {new Date(item.created_at).toLocaleString("zh-CN")} · {item.meeting_reports.length} 人 · {item.id.slice(0, 6)}
          </option>)}
        </select>}
        {page.next && <button type="button" className="btn subtle" disabled={loading}
          onClick={() => void load(page.next!)}>加载更早的提纲</button>}
        {opened && visible && <>
          <p className="meeting-outline">{opened.result}</p>
          {onOpenProject && <button type="button" className="btn" disabled={loading}
            onClick={() => void load(undefined, opened.id, true)}>记决定与承诺</button>}
        </>}
        {opened && !visible && <p role="status">该提纲已不可用。</p>}
      </>}
      {loading && <p role="status">正在读取提纲…</p>}
      {error && <p role="alert">{error}</p>}
    </section>
  );
}

export default function DemoMeeting({ data, mutate, projectId, onOpenProject, onOpenTasks }: Props) {
  const [scope, setScope] = useState<Scope>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const requests = useRef(new Map<string, string>());
  const [submitted, setSubmitted] = useState(new Map<string, string>());
  if (data.me.role !== "teacher") return null;

  const project = data.projects.find((item) => item.id === scope?.project);
  const group = scope && project ? roster(data, project.id, scope.days) : undefined;
  const selected = group?.reports.filter((item) => scope?.ids.includes(item.id)) ?? [];
  const ids = selected.map((report) => report.id);
  // Keep the report numbering in the generated outline aligned with the visible list.
  const payload = { project_id: project?.id, report_ids: ids };
  const key = JSON.stringify(payload);
  const taskId = submitted.get(key);
  const task = data.tasks.find((item) => item.id === taskId && item.owner_id === data.me.id &&
    item.project_id === project?.id && item.domain === "presentation" &&
    JSON.stringify(item.meeting_reports) === JSON.stringify(ids));
  const generated = task && !task.unavailable && ["done", "answered"].includes(task.status) && !!task.result.trim();
  const retry = task && (task.unavailable || ["failed", "cancelled"].includes(task.status) ||
    (["done", "answered"].includes(task.status) && !task.result.trim()));
  const pending = !!taskId && !generated && !retry;
  const active = data.tasks.some((item) => item.owner_id === data.me.id && ["queued", "running"].includes(item.status));
  const ready = project && ids.length > 0 && ids.length <= LIMIT && !busy;

  function choose(id: string, days: number) {
    const { reports } = roster(data, id, days);
    setScope({ project: id, days, ids: reports.slice(0, LIMIT).map((report) => report.id) });
    setError("");
  }

  async function generate() {
    if (!ready || active || pending || generated) return;
    setBusy(true);
    setError("");
    try {
      const id = requests.current.get(key) ?? requestId();
      requests.current.set(key, id);
      const result = await mutate("meetings", { request_id: id, ...payload }) as { id: string };
      if (!result?.id) throw new Error("未收到任务编号，请重试。");
      requests.current.delete(key);
      setSubmitted((previous) => new Map(previous).set(key, result.id));
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <button type="button" className="btn btn--primary" disabled={!data.projects.length}
        onClick={() => choose(projectId || data.projects[0].id, 7)}>备组会</button>
      {scope && (
        <Dialog title="备组会" close={() => setScope(undefined)} busy={busy}>
          <div className="project-fields demo-meeting">
            <div className="meeting-filters">
              <label className="field-group">课题
                <select className="select" aria-label="课题" value={scope.project} disabled={busy}
                  onChange={(event) => choose(event.target.value, scope.days)}>
                  {!project && <option disabled value={scope.project}>原课题已不可用</option>}
                  {data.projects.map((item) => <option value={item.id} key={item.id}>{item.name}</option>)}
                </select>
              </label>
              <label className="field-group">周报范围
                <select className="select" aria-label="周报范围" value={scope.days} disabled={busy || !project}
                  onChange={(event) => choose(scope.project, Number(event.target.value))}>
                  {[7, 14, 0].map((days) => <option key={days} value={days}>{period(days)}</option>)}
                </select>
              </label>
            </div>
            {group && project ? (
              <>
                <OutlineHistory key={project.id} data={data} mutate={mutate} projectId={project.id}
                  onOpenProject={onOpenProject && ((pid, id) => { setScope(undefined); onOpenProject(pid, id); })} />
                <div className="meeting-summary">
                  <strong>学生 {group.members.size} 人 · 已交 {group.reports.length} 人 · 未交 {group.missing.length} 人</strong>
                  {group.missing.length > 0 && <p>未交人员　{group.missing.join("、")}</p>}
                  <p className="quiet">每人仅列所选范围内最新一份周报，默认勾选最近 {LIMIT} 份。</p>
                </div>
                {group.reports.length ? (
                  <div className="meeting-list" role="group" aria-label="参与组会的周报">
                    {group.reports.map((report) => {
                      const checked = ids.includes(report.id);
                      return (
                        <MeetingRow key={report.id} report={report} name={group.members.get(report.owner_id)!}
                          checked={checked} disabled={busy || (!checked && ids.length >= LIMIT)}
                          toggle={() => {
                            setScope({ ...scope, ids: checked ? ids.filter((id) => id !== report.id) : [...ids, report.id] });
                            setError("");
                          }} />
                      );
                    })}
                  </div>
                ) : <p className="state-panel">{group.members.size ? "所选范围内暂无周报。" : "课题暂无学生。"}</p>}
                <div className="meeting-footer">
                  <div className="demo-section-head">
                    <span aria-live="polite">已选 {ids.length} / {LIMIT} 份</span>
                    {group.reports.length > 0 && (
                      <button type="button" className="btn subtle" disabled={busy} onClick={() => {
                        if (!ids.length) choose(project.id, scope.days);
                        else setScope({ ...scope, ids: [] });
                        setError("");
                      }}>{ids.length ? "清空选择" : "选择最近周报"}</button>
                    )}
                  </div>
                  {scope.ids.length !== ids.length && <p className="quiet">部分周报已更新或不可用，请重新核对选择。</p>}
                  {error && <p role="alert">{error}</p>}
                  {pending && <p role="status">已提交组会任务，提纲生成后可记决定与承诺。</p>}
                  {active && !pending && <p role="status">你的任务正在处理，完成或停止后可生成提纲。</p>}
                  {retry && <p role="status">该提纲未生成或已不可用，可重新提交。</p>}
                  {generated && <details><summary>本次提纲已生成</summary><p className="meeting-outline">{task.result}</p></details>}
                  {taskId && (onOpenProject || onOpenTasks) && (
                    <div className="action-row meeting-followups">
                      {generated && onOpenProject && (
                        <button type="button" className="btn" onClick={() => { setScope(undefined); onOpenProject(scope.project, task.id); }}>
                          记决定与承诺
                        </button>
                      )}
                      {onOpenTasks && (
                        <button type="button" className="btn" onClick={() => { setScope(undefined); onOpenTasks(); }}>
                          {generated ? "查看提纲" : "查看任务"}
                        </button>
                      )}
                    </div>
                  )}
                  <div className="action-row">
                    <button type="button" className="btn" disabled={!ready} onClick={() => {
                      try {
                        download(project.name, scope.days, selected, group.missing);
                      } catch (e) {
                        setError(message(e));
                      }
                    }}>下载 Markdown</button>
                    <button type="button" className="btn btn--primary" disabled={!ready || active || pending || generated} onClick={generate}>
                      {busy ? "正在提交…" : "生成组会提纲"}
                    </button>
                  </div>
                </div>
              </>
            ) : <p role="alert">课题已不可用，请重新选择。</p>}
          </div>
        </Dialog>
      )}
    </>
  );
}
