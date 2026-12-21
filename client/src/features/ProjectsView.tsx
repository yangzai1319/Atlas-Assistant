import { useEffect, useState, type ReactNode } from "react";
import { Check, ChevronRight, MessageCircle, Pencil, Plus, Search } from "lucide-react";
import type { AtlasApi } from "../lib/api";
import type { Evidence, Milestone, ProjectDetail, Section } from "../lib/projects";
import { actionStates, confidenceNames, decisionStates, milestoneStates, projectStates, sourceNames } from "../lib/projects";
import type { MediaAsset } from "../lib/types";
import { changeText, draftStates, problem, sourceLabel, stamp } from "../lib/display";
import type { WorkspaceData } from "../lib/useWorkspace";
import { ProjectEditor, type Edit } from "./ProjectEditor";
import { Members } from "./Members";
import { MemberBrief } from "./MemberBrief";
import "../styles/projects.css";
import "../styles/research.css";

const labels = { overview: "概览", decisions: "决定", actions: "行动", milestones: "节点", evidence: "资料与证据" };
type View = keyof typeof labels;
const views = Object.keys(labels) as View[];
const link = (id: string, view: View = "overview") => "#projects/" + id + "/" + view;
type Editor = (value: Edit) => void;
interface Props {
  api: AtlasApi; projectId?: string; view?: string; itemId?: string; workspace: WorkspaceData;
  openChat: (text: string, id: string) => void; onOpenLightbox: (asset: MediaAsset) => void;
}

function Add({ section, edit }: { section: Edit["section"]; edit: Editor }) {
  return <button className="btn subtle" onClick={() => edit({ section })}>
    <Plus aria-hidden size={16}/>添加{section === "project" ? "课题" : labels[section]}
  </button>;
}

function EvidenceInfo({ item, props }: { item: Evidence; props: Props }) {
  const asset = item.source_type === "media" && props.workspace.assets.find(a => a.asset_id === item.source_ref);
  return <details className="project-source">
    <summary>{sourceNames[item.source_type]} <span>{sourceLabel(item.source_label)}</span></summary>
    {item.source_excerpt && <p>{item.source_excerpt}</p>}
    {item.report && <a href={["#reports",item.report.report_id,item.report.line_id].join("/")}>核对第 {item.report.page} 页原文</a>}
    {item.source_time && <time dateTime={item.source_time}>{stamp(item.source_time)}</time>}
    {asset && asset.media_kind === "image" ? <button className="image-open" onClick={() => props.onOpenLightbox(asset)}>
      <img src={props.api.mediaStreamUrl(asset.asset_id,false)} alt={asset.filename}/></button> :
      asset && <a href={"#media/" + asset.asset_id}>打开文件</a>}
    {item.source_type === "draft" && <a href={"#inbox/" + item.source_ref}>查看邮件</a>}
  </details>;
}

function Records({ data, section, edit, props }: { data: ProjectDetail; section: Section; edit: Editor; props: Props }) {
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const { itemId, workspace, api } = props;
  const evidence = new Map(data.evidence.map(e => [e.id,e]));
  const focus = (id: string) => id === itemId ? -1 : 0;
  async function toggle(m: Milestone) {
    setBusy(m.id); setError("");
    try {
      await api.saveProjectRecord(data.project.project_id,"milestones",m.id,{
        title:m.title, due_date:m.due_date, status:m.status === "done" ? "pending" : "done",
      },m.updated_at);
      await workspace.refresh();
    } catch (e) { setError(problem(e, "未能更新进度，请重试。")); }
    finally { setBusy(""); }
  }
  const rows: { id:string; rank:number; node:ReactNode }[] = [];
  function row(id: string, title: string, state: string, rank: number, content: ReactNode, value?: Edit, evidenceId?: string | null) {
    const source = evidence.get(evidenceId || "");
    rows.push({id,rank,node:<article className="project-row" aria-current={id === itemId || undefined} key={id}>
      <div className="project-row-head"><h3>{title}</h3>
        <div className="action-row"><span className="project-status">{state}</span>
          {value && <button className="btn subtle" onClick={() => edit(value)} aria-label={"编辑" + title}><Pencil aria-hidden size={14}/>编辑</button>}
        </div>
      </div>
      {content}
      {source && <div className="research-citation">
        <small>引用证据 · {confidenceNames[source.confidence]}</small><p>{source.summary}</p>
        <EvidenceInfo item={source} props={props}/>
      </div>}
    </article>});
  }
  if (section === "milestones") for (const m of [...data.milestones].sort((a,b) => (a.due_date || "9999").localeCompare(b.due_date || "9999"))) {
    row(m.id,m.title,milestoneStates[m.status],Number(m.status === "done"),<div className="action-row">
      {m.due_date && <time dateTime={m.due_date}>{stamp(m.due_date)}到期</time>}
      <button className="btn subtle" disabled={!!busy} onClick={() => void toggle(m)}>
        <Check size={15}/>{m.status === "done" ? "重新打开" : "标为完成"}</button>
    </div>,{section,record:m});
  }
  if (section === "decisions") for (const d of data.decisions) {
    row(d.id,d.title,decisionStates[d.status],Number(d.status === "decided"),(d.outcome || d.rationale) && <dl>
      {d.outcome && <><dt>结论</dt><dd>{d.outcome}</dd></>}
      {d.rationale && <><dt>理由</dt><dd>{d.rationale}</dd></>}
    </dl>,{section,record:d},d.evidence_id);
  }
  if (section === "actions") for (const a of data.actions) {
    row(a.id,a.title,actionStates[a.status],Number(a.status === "done"),<dl>
      {a.prerequisite && <><dt>{a.status === "blocked" ? "受阻原因" : "前提"}</dt><dd>{a.prerequisite}</dd></>}
      <dt>完成标准</dt><dd>{a.acceptance}</dd>
      {a.result && <><dt>结果</dt><dd>{a.result}</dd></>}
      {a.approval === "required" && <><dt>执行前</dt><dd>需另行审批</dd></>}
    </dl>,{section,record:a},a.evidence_id);
  }
  if (section === "evidence") for (const e of data.evidence) {
    row(e.id,e.summary,confidenceNames[e.confidence],0,<EvidenceInfo item={e} props={props}/>);
  }
  return <section className="research-records" aria-label={labels[section]}>
    <div className="project-toolbar"><h2>{rows.length ? "共 " + rows.length + " 条记录" : "暂无记录"}</h2><Add section={section} edit={edit}/></div>
    {error && <p role="alert">{error}</p>}
    {itemId && !rows.some(r => r.id === itemId) && <p role="alert">这条记录暂时找不到。</p>}
    {rows.sort((a,b) => focus(a.id)-focus(b.id) || a.rank-b.rank).map(r => r.node)}
  </section>;
}

function Overview({data,props,edit}: {data:ProjectDetail;props:Props;edit:Editor}) {
  const {project:p,decisions,actions,changes,evidence,milestones} = data;
  const {lanes,mail: drafts} = props.workspace;
  const reports = props.workspace.weekly?.reports.filter(r=>r.project_id===p.project_id && r.state==="pending") ?? [];
  const notes = evidence.slice(0,3);
  const topics = lanes.filter(l => l.metadata?.project_id === p.project_id);
  const mail = drafts.filter(d => evidence.some(e => e.source_type === "draft" && e.source_ref === d.draft_id));
  const pending = decisions.filter(d => d.status === "pending");
  const open = actions.filter(a => a.status !== "done");
  const next = milestones.filter(m => m.status === "pending").sort((a,b) => (a.due_date || "9999").localeCompare(b.due_date || "9999"))[0];
  return <div className="research-overview">
    <section>
      <h2>接下来</h2>
      {pending.map(d => <button className="work-item" key={d.id} onClick={() => edit({section:"decisions", record:d})}>
        <span>待决定</span><strong>{d.title}</strong><ChevronRight size={15}/>
        {(d.rationale || d.evidence_id) && <small>{d.rationale || evidence.find(e => e.id === d.evidence_id)?.summary}</small>}
      </button>)}
      {open.map(a => <button className="work-item" key={a.id} onClick={() => edit({section:"actions",record:a})}>
        <span>{actionStates[a.status]}</span><strong>{a.title}</strong><ChevronRight size={15}/>
        <small>{a.prerequisite || a.acceptance}</small>
      </button>)}
      {next && <a className="work-item" href={link(p.project_id,"milestones") + "/" + next.id}>
        <span>节点</span><strong>{next.title}</strong><ChevronRight size={15}/>
        {next.due_date && <small>{stamp(next.due_date)}到期</small>}</a>}
      {!pending.length && !open.length && !next && <p className="quiet">暂无待办。</p>}
    </section>
    <section>
      <div className="research-heading"><h2>资料与讨论</h2><a href={link(p.project_id,"evidence")}>全部资料</a></div>
      {reports.map(r=><a className="topic" key={r.id} href={"#reports/"+r.id}>待核对 · {r.person} · {r.filename}</a>)}
      {topics.map(l => <a key={l.lane_id} className="action-row topic" href={"#chat/" + l.lane_id}>
        <MessageCircle size={15}/>{l.title}<time dateTime={l.updated_at}>{stamp(l.updated_at)}</time></a>)}
      {mail.map(d => <a key={d.draft_id} className="topic" href={"#inbox/" + d.draft_id}>{draftStates[d.state]} / {d.subject}</a>)}
      {notes.map(e => <article className="entry" key={e.id}><p>{e.summary}</p><small>{confidenceNames[e.confidence]}</small>
        <EvidenceInfo item={e} props={props}/></article>)}
      {!reports.length && !notes.length && !topics.length && !mail.length && <p className="quiet">暂无资料或讨论。</p>}
    </section>
    {(data.digest || changes.length > 0) && <section className="research-history">
      <h2>最近进展</h2>
      {data.digest && <details><summary>上次汇总</summary><p>{data.digest.summary}</p><time>{stamp(data.digest.created_at)}</time></details>}
      <ol>{changes.map(c => <li key={c.seq}><time dateTime={c.created_at}>{stamp(c.created_at)}</time><p>{changeText(c.label)}</p></li>)}</ol>
    </section>}
  </div>;
}

export function ProjectsView(props:Props) {
  if (props.projectId === "members") return props.view && props.view !== "meeting"
    ? <MemberBrief key={props.view} id={props.view} {...props}/> : <Members {...props}/>;
  return <Projects {...props}/>;
}
function Projects(props: Props) {
  const {api,projectId,view,workspace,openChat} = props;
  const { projects,revision,refresh } = workspace;
  const [query,setQuery] = useState("");
  const [filter,setFilter] = useState("");
  const [expanded, setExpanded] = useState(false);
  const [edit,setEdit] = useState<Edit | null>(null);
  const [data,setData] = useState<ProjectDetail>();
  const [error,setError] = useState("");
  const current = views.find(v => v === view) ?? "overview";
  const rows = projects.filter(p => (!filter || p.status === filter) &&
    [p.name,p.owner,p.goal].some(t => t.toLowerCase().includes(query.trim().toLowerCase())));
  const [picked, setPicked] = useState(projectId || projects[0]?.project_id);
  const active = rows.find(row => row.project_id === (projectId || picked))?.project_id
    ?? (projectId && !query && !filter ? projectId : rows[0]?.project_id);
  useEffect(() => {
    if (active) setPicked(active);
  }, [active]);
  const p = data?.project.project_id === active ? data?.project : undefined;
  const owners = workspace.contacts.filter(c => c.display_name === p?.owner);
  useEffect(() => {
    let live = true;
    setError("");
    if (active) api.projectDetail(active).then(r => { if (live) setData(r); })
      .catch(() => { if (live) setError("未能读取课题，请重试。"); });
    return () => { live = false; };
  }, [api,active,revision]);
  useEffect(() => { setEdit(null); }, [projectId,view]);
  const saved = (id: string) => {
    setEdit(null);
    if (edit?.section === "project") { setQuery(""); setFilter(""); }
    window.location.hash = link(id,edit?.section === "project" ? "overview" : edit?.section ?? current);
    void refresh();
  };
  if (workspace.issues.includes("课题")) return null;
  return <div className="seam-grid seam-grid--two projects research">
    <aside className="pane research-index" aria-label="课题列表">
      <div className="research-heading"><h2>课题</h2><Add section="project" edit={setEdit}/></div>
      {!!projects.length && <div className="research-filters">
        <label><Search size={16} aria-hidden/><input type="search" aria-label="搜索课题" placeholder="课题或负责人" className="input" value={query} onChange={e => setQuery(e.target.value)}/></label>
        <select aria-label="课题状态" className="select" value={filter} onChange={e => setFilter(e.target.value)}>
          <option value="">全部状态</option>
          {Object.entries(projectStates).map(([k,v]) => <option key={k} value={k}>{v}</option>)}
        </select>
      </div>}
      <div id="project-index" className="pane-list project-index" data-expanded={expanded}>
        {rows.map((r) => <a className="list-row" key={r.project_id} href={link(r.project_id)} onClick={() => setExpanded(false)} aria-current={active === r.project_id}>
          <strong className="list-row-title">{r.name}</strong>
          <span className="list-row-sub"><span>{r.owner}</span>
            {r.status !== "active" && <span>{projectStates[r.status]}</span>}
            {r.pending_count > 0 && <span>{r.pending_count} 项待决定</span>}
            {r.blocked_count > 0 && <span className="attention">{r.blocked_count} 项受阻</span>}
          </span></a>)}
        {!rows.length && !!projects.length && <button className="btn subtle" onClick={() => {setQuery("");setFilter("");}}>清除筛选</button>}
      </div>
      {rows.length > 4 && <button className="btn subtle list-toggle" aria-controls="project-index" aria-expanded={expanded}
        onClick={() => setExpanded(!expanded)}>{expanded ? "收起课题" : "查看全部 " + rows.length + " 个课题"}</button>}
    </aside>
    <section className="pane project-detail">
      {error ? <div role="alert">{error}<button className="btn" onClick={() => void refresh()}>重试</button></div> :
        !active ? <div className="research-empty" role="status">
          <h1>{projects.length ? "没有匹配的课题" : "还没有课题"}</h1>
          <p>{projects.length ? "换个关键词或调整课题状态。" : "添加课题后，可以在这里记录目标、决定和下一步行动。"}</p>
        </div> :
        !p || !data ? <p role="status">正在读取课题…</p> : <>
        <header className="project-header">
          <div className="project-row-head"><h1>{p.name}</h1>
            <div className="action-row">
              <button className="btn icon" onClick={() => setEdit({section:"project",record:p})} aria-label="编辑课题" title="编辑课题"><Pencil size={16}/></button>
              <button className="btn subtle" onClick={() => openChat("",p.project_id)}><MessageCircle size={16}/>发起讨论</button>
            </div>
          </div>
          <div className="project-meta"><span>{projectStates[p.status]}</span>
            {owners.length===1
              ? <a href={"#projects/members/"+owners[0].contact_id}>负责人 {p.owner}</a>
              : <span>负责人 {p.owner}</span>}
            <time dateTime={p.updated_at}>{stamp(p.updated_at)} 更新</time><a href={"#autonomy/settings/" + p.project_id}>提醒设置</a></div>
          <p>{p.goal}</p>
        </header>
        <nav className="project-tabs" aria-label="课题详情">
          {views.map(key => <a key={key} href={link(p.project_id,key)} aria-current={current === key ? "page" : undefined}>{labels[key]}</a>)}
        </nav>
        {current === "overview" ? <Overview props={props} data={data} edit={setEdit}/> :
          <Records props={props} key={active + current} data={data} section={current} edit={setEdit}/>}
      </>}
    </section>
    {edit && <ProjectEditor owners={workspace.contacts.map(c=>c.display_name)} api={api} projectId={active} edit={edit} evidence={data?.evidence ?? []}
      onClose={() => setEdit(null)} onSaved={saved}/>}
  </div>;
}
