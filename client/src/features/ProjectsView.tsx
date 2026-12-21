import { useEffect, useRef, useState, type ReactNode } from "react";
import { ArrowRight, FileSearch, FolderKanban, Pencil, Plus, RefreshCw } from "lucide-react";
import type { AtlasApi } from "../lib/api";
import type { Evidence, ProjectDetail, ProjectRow, Section } from "../lib/projects";
import { actionStates, confidenceNames, decisionStates, milestoneStates, projectStates, sourceNames } from "../lib/projects";
import { ProjectEditor, type Edit } from "./ProjectEditor";
import "../styles/projects.css";

const labels = { overview: "概览", decisions: "决策", actions: "行动", milestones: "里程碑", evidence: "证据" };
type View = keyof typeof labels;
const views = Object.keys(labels) as View[];
const stamp = (time: string) => new Date(time).toLocaleString("zh-CN", { dateStyle: "short", timeStyle: "short" });
const link = (id: string, view: View = "overview") => "#projects/" + id + "/" + view;

function Loading() {
  return <div className="state-panel project-loading" role="status">
    正在读取项目…<span /><span /><span />
  </div>;
}

function Retry({ onRetry }: { onRetry: () => void }) {
  return <div className="state-panel state-panel--error" role="alert">
    <p>项目读取失败，请检查服务地址和连接凭据。</p>
    <button className="btn" onClick={onRetry}>重新加载</button>
  </div>;
}

function Add({ section, edit }: { section: Edit["section"]; edit: (value: Edit) => void }) {
  return <button className="btn btn--primary" onClick={() => edit({ section })}>
    <Plus size={16} />新增{section === "project" ? "项目" : labels[section]}
  </button>;
}

function EvidenceInfo({ item, showSummary = false }: { item: Evidence; showSummary?: boolean }) {
  if (item.source_type === "manual" && !showSummary) {
    return <p className="project-note">手动记录　{item.source_ref}</p>;
  }
  return <details className="project-source">
    <summary><FileSearch size={15} />{sourceNames[item.source_type]}　{item.source_label}</summary>
    {showSummary && <p>{confidenceNames[item.confidence]}　{item.summary}</p>}
    {item.source_excerpt && <p>{item.source_excerpt}</p>}
    {item.source_time && <p className="project-note">{stamp(item.source_time)}　{item.source_ref}</p>}
  </details>;
}

function RecordRow({ title, state, children, onEdit, evidence }: {
  title: string; state: string; children?: ReactNode; onEdit?: () => void; evidence?: Evidence;
}) {
  return <article className="project-row">
    <div className="project-row-head">
      <span className="project-status">{state}</span>
      <h3>{title}</h3>
      {onEdit && <button className="btn" onClick={onEdit} aria-label={"编辑" + title}><Pencil size={14} />编辑</button>}
    </div>
    {children}
    {evidence && <>
      <p>依据　{evidence.summary}（{confidenceNames[evidence.confidence]}）</p>
      <EvidenceInfo item={evidence} />
    </>}
  </article>;
}

function Records({ data, section, edit }: { data: ProjectDetail; section: Section; edit: (value: Edit) => void }) {
  const items = data[section];
  const evidence = new Map(data.evidence.map((e) => [e.id, e]));
  const hint = {
    decisions: "记录需要你拍板的事项，决定后补上结论和理由。",
    actions: "写下下一步，以及怎样验证它已经完成。",
    evidence: "从消息、媒体、运维快照或草稿选取材料，也可以手动填写出处。",
    milestones: "为项目设定一个可以检查进展的节点。",
  };
  if (!items.length) return <div className="state-panel">
    <p>{hint[section]}</p><Add section={section} edit={edit} />
  </div>;

  return <>
    <div className="project-toolbar">
      <h2>{section === "actions" ? "下一步行动" : section === "decisions" ? "待决定与已决定" : labels[section]}</h2>
      <Add section={section} edit={edit} />
    </div>
    {section === "evidence" && data.evidence.map((e) =>
      <RecordRow key={e.id} title={e.summary} state={confidenceNames[e.confidence]}>
        <EvidenceInfo item={e} />
        <p className="project-note">记录于 {stamp(e.updated_at)}</p>
      </RecordRow>)}
    {section === "milestones" && [...data.milestones]
      .sort((a, b) => Number(a.status === "done") - Number(b.status === "done")
        || (a.due_date ?? "9999").localeCompare(b.due_date ?? "9999"))
      .map((m) => <RecordRow key={m.id} title={m.title} state={milestoneStates[m.status]}
        onEdit={() => edit({ section, record: m })}>
        {m.due_date && <p>计划日期　{m.due_date}</p>}
      </RecordRow>)}
    {section === "decisions" && [...data.decisions]
      .sort((a, b) => Number(a.status === "decided") - Number(b.status === "decided"))
      .map((d) => <RecordRow key={d.id} title={d.title} state={decisionStates[d.status]}
        onEdit={() => edit({ section, record: d })} evidence={evidence.get(d.evidence_id ?? "")}>
        {d.outcome && <p>结论　{d.outcome}</p>}
        {d.rationale && <p>理由　{d.rationale}</p>}
      </RecordRow>)}
    {section === "actions" && [...data.actions]
      .sort((a, b) => Number(a.status === "done") - Number(b.status === "done"))
      .map((a) => <RecordRow key={a.id} title={a.title} state={actionStates[a.status]}
        onEdit={() => edit({ section, record: a })} evidence={evidence.get(a.evidence_id ?? "")}>
        {a.prerequisite && <p>{a.status === "blocked" ? "阻塞原因" : "前置条件"}　{a.prerequisite}</p>}
        <p>验收条件　{a.acceptance}</p>
        {a.result && <p>验收结果　{a.result}</p>}
        <p className="project-note">{a.approval === "required" ? "执行需另行审批" : "手动处理"}</p>
      </RecordRow>)}
  </>;
}

function Overview({ data, edit }: { data: ProjectDetail; edit: (value: Edit) => void }) {
  const { suggestions, changes, digest, actions, project } = data;
  const todo = actions.filter((a) => a.status === "todo");
  const id = project.project_id;

  function follow(item: ProjectDetail["suggestions"][number]) {
    if (item.section === "actions") edit({ section: "actions", record: actions.find((a) => a.id === item.source_id) });
    if (item.section === "decisions") edit({ section: "decisions", record: data.decisions.find((d) => d.id === item.source_id) });
    if (item.section === "evidence") edit({ section: "evidence" });
  }

  return <div className="project-overview">
    <section>
      <div className="project-toolbar">
        <h2>需要关注</h2>
        <a href={link(id, "decisions")}>待决定 {data.decisions.filter((d) => d.status === "pending").length}</a>
      </div>
      {!suggestions.length && <p className="project-quiet">{project.status === "active" ? "当前没有待决定事项或阻塞项。" : "项目" + projectStates[project.status] + "，建议已暂停。"}</p>}
      {suggestions.map((s) => {
        const evidence = data.evidence.find((e) => e.id === s.evidence_id);
        return <article className="project-row" key={s.section + s.source_id}>
          <div className="project-row-head">
            <span className="project-status">{s.section === "decisions" ? "待决定" :
              actions.some((a) => a.id === s.source_id) ? "受阻" : "建议"}</span>
            <h3>{s.title}</h3>
            <button type="button" className="btn" onClick={() => follow(s)} aria-label={"处理" + s.title}>
              处理<ArrowRight size={14} />
            </button>
          </div>
          <p>依据　{s.reason}</p>
          {evidence && <EvidenceInfo item={evidence} showSummary />}
          <p>验收　{s.acceptance}</p>
        </article>;
      })}
      <div className="project-toolbar">
        <h2>下一步行动</h2>
        <Add section="actions" edit={edit} />
      </div>
      {todo.slice(0, 4).map((a) => <RecordRow key={a.id} title={a.title}
        state={a.approval === "required" ? "需审批" : "待办"}
        onEdit={() => edit({ section: "actions", record: a })}>
        <p>验收　{a.acceptance}</p>
      </RecordRow>)}
      {!todo.length && <p className="project-quiet">{actions.some((a) => a.status === "blocked") ? "先解决上方阻塞项，或新增一项独立行动。" : "暂无待办行动。"}</p>}
      {todo.length > 4 && <a className="project-more" href={link(id, "actions")}>查看全部行动</a>}
    </section>
    <section className="project-history">
      <h2>变化摘要</h2>
      <p>{digest?.summary ?? "等待后台首次汇总"}</p>
      {digest && <p className="project-note">{stamp(digest.created_at)}
        {changes[0]?.seq > digest.last_seq && "　有新记录待汇总"}</p>}
      <h2>最近记录</h2>
      <ol>
        {changes.map((c) => <li key={c.seq}>
          <time dateTime={c.created_at}>{stamp(c.created_at)}</time>{c.label}
        </li>)}
      </ol>
    </section>
  </div>;
}

function ProjectPanel({ data, view, edit }: { data: ProjectDetail; view: View; edit: (value: Edit) => void }) {
  const { project } = data;
  const complete = data.milestones.filter((m) => m.status === "done").length;
  return <>
    <div className="project-header">
      <div className="project-row-head">
        <h1>{project.name}</h1>
        <button className="btn" onClick={() => edit({ section: "project", record: project })}><Pencil size={14} />编辑项目</button>
      </div>
      <p>{project.goal}</p>
      <div className="project-meta">
        <span className="project-status">{projectStates[project.status]}</span>
        <span>负责人　{project.owner}</span>
        <span>更新于 {stamp(project.updated_at)}</span>
        <a href={"#autonomy/settings/" + project.project_id}>设置主动观察</a>
        {data.milestones.length > 0 && <a href={link(project.project_id, "milestones")}>
          里程碑完成 {complete} / {data.milestones.length}
        </a>}
      </div>
    </div>
    <nav className="project-tabs" aria-label="项目详情">
      {views.map((key) => <a key={key} href={link(project.project_id, key)} aria-current={view === key ? "page" : undefined}>
        {labels[key]}{key !== "overview" && <span>{data[key].length}</span>}
      </a>)}
    </nav>
    {view === "overview" ? <Overview data={data} edit={edit} /> : <Records data={data} section={view} edit={edit} />}
  </>;
}

export function ProjectsView({ api, projectId, view, revision }: {
  api: AtlasApi; projectId?: string; view?: string; revision: number;
}) {
  const [projects, setProjects] = useState<ProjectRow[] | null>(null);
  const [data, setData] = useState<ProjectDetail | null>(null);
  const [error, setError] = useState<"list" | "detail" | null>(null);
  const [retry, setRetry] = useState(0);
  const [edit, setEdit] = useState<Edit | null>(null);
  const selection = useRef("");
  const active = projectId || data?.project.project_id || projects?.[0]?.project_id;
  const current = views.find((v) => v === view) ?? "overview";
  const refresh = () => setRetry((n) => n + 1);

  useEffect(() => {
    setProjects(null);
    setData(null);
    setEdit(null);
    selection.current = "";
    const interval = window.setInterval(() => { if (!document.hidden) refresh(); }, 60000);
    window.addEventListener("focus", refresh);
    return () => { window.clearInterval(interval); window.removeEventListener("focus", refresh); };
  }, [api]);

  useEffect(() => {
    let live = true;
    setError(null);
    async function load() {
      let stage: "list" | "detail" = "list";
      try {
        const { projects: rows } = await api.listProjects();
        if (!live) return;
        setProjects(rows);
        const id = projectId || (rows.find((p) => p.project_id === selection.current) ?? rows[0])?.project_id;
        if (!id) { setData(null); return; }
        selection.current = id;
        stage = "detail";
        const detail = await api.projectDetail(id);
        if (live) setData(detail);
      } catch {
        if (live) setError(stage);
      }
    }
    void load();
    return () => { live = false; };
  }, [api, projectId, revision, retry]);

  useEffect(() => { setEdit(null); }, [projectId, view]);

  function saved(id: string) {
    setEdit(null);
    window.location.hash = link(id, edit?.section === "project" ? current : edit?.section ?? current);
    refresh();
  }

  return <div className="seam-grid seam-grid--two projects">
    <aside className="pane pane--deep">
      <div className="pane-head">
        <h2>项目{projects && " " + projects.length}</h2>
        <div className="action-row">
          <button className="btn" aria-label="刷新项目" onClick={refresh}><RefreshCw size={15} /></button>
          {Boolean(projects?.length) && <Add section="project" edit={setEdit} />}
        </div>
      </div>
      {error === "list" ? <Retry onRetry={refresh} /> : !projects ? <Loading /> : projects.length ? <>
        <div className="pane-list project-index">
          {projects.map((p) => <a key={p.project_id} href={link(p.project_id)} className="list-row" aria-current={active === p.project_id}>
            <span className="list-row-title">{p.name}</span>
            <span className="list-row-sub">{projectStates[p.status]}　待决定 {p.pending_count}　行动 {p.open_count}
              {p.blocked_count > 0 && <strong>　受阻 {p.blocked_count}</strong>}
            </span>
            <span className="list-row-sub">证据 {p.evidence_count}　{stamp(p.updated_at)}</span>
          </a>)}
        </div>
        <select className="select project-switch" aria-label="切换项目" value={active}
          onChange={(e) => { window.location.hash = link(e.target.value); }}>
          {projects.map((p) => <option key={p.project_id} value={p.project_id}>{p.name}　待决定 {p.pending_count}</option>)}
        </select>
      </> : <p className="project-quiet">还没有项目</p>}
    </aside>
    <div className="pane project-detail">
      {error === "list" ? null : error === "detail" ? <Retry onRetry={refresh} /> : projects?.length === 0 ?
        <div className="project-empty">
          <FolderKanban size={34} strokeWidth={1.5} />
          <h1>创建第一个项目</h1>
          <p>先写下目标，再把证据、待决定事项和下一步行动放在一起。</p>
          <Add section="project" edit={setEdit} />
        </div> : data && data.project.project_id === active ?
          <ProjectPanel data={data} view={current} edit={setEdit} /> : <Loading />}
    </div>
    {edit && <ProjectEditor api={api} projectId={active} edit={edit} evidence={data?.evidence ?? []}
      onClose={() => setEdit(null)} onSaved={saved} />}
  </div>;
}
