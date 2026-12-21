import { useEffect, useLayoutEffect, useRef, useState, type FormEvent } from "react";
import { ArrowLeft, Check, Clock3, FileText, Mail, MessageCircle, Pencil, RotateCcw, Upload, ZoomIn } from "lucide-react";
import { AutoTextarea } from "../components/AutoTextarea";
import { ProjectEditor } from "./ProjectEditor";
import { PrepareMail } from "../components/PrepareMail";
import { Dialog } from "../components/Dialog";
import type { AtlasApi } from "../lib/api";
import { problem, stamp } from "../lib/display";
import { kinds, reportCount, type Entry, type Kind, type Report, type ReportSummary, type Review } from "../lib/reports";
import { projectStates } from "../lib/projects";
import type { WorkspaceData } from "../lib/useWorkspace";
import "../styles/reports.css";

type Props = { openChat:(text:string,projectId?:string)=>void; api: AtlasApi; data: WorkspaceData; id?: string; lineId?: string };

function postponed(report: ReportSummary) {
  return report.state === "pending" && !!report.snooze_until && Date.parse(report.snooze_until) > Date.now();
}

function reportStatus(report: ReportSummary) {
  if (report.state === "ignored") return "已忽略";
  if (report.state === "reviewed") return "已核对";
  if (postponed(report)) return "已推迟";
  return report.pending ? reportCount(report) : "请查看原件";
}

export function ReportsView(props: Props) {
  const { api, data, id } = props;
  const [report, setReport] = useState<Report>();
  const [error,setError] = useState("");
  const [busy,setBusy] = useState(false);
  const [retry,setRetry] = useState(0);
  useEffect(() => {
    setError(""); setReport(undefined);
    if (!id) return;
    let live = true;
    api.report(id).then(r => { if (live) setReport(r); })
      .catch(e => { if (live) setError(problem(e,"未能读取周报。")); });
    return () => { live = false; };
  }, [api,id,retry]);

  if (id) {
    if (error) return <div className="reading action-row" role="alert">{error}
      <button className="btn" onClick={() => setRetry(v=>v+1)}>重试</button><a href="#reports">全部周报</a></div>;
    if (!report || report.id !== id) return <p role="status">正在读取周报…</p>;
    return <ReviewSheet key={report.id} {...props} report={report} update={setReport}/>;
  }
  const list = data.weekly?.reports ?? [];
  const muted = data.weekly?.muted;
  const groups = [
    { title: "待核对", items: list.filter(r => r.state === "pending" && !postponed(r)) },
    { title: "已推迟", items: list.filter(postponed) },
    { title: "已处理", items: list.filter(r => r.state !== "pending") },
  ];
  async function run(task: () => Promise<void>) {
    setBusy(true); setError("");
    try { await task(); await data.refresh(); }
    catch (err) { setError(problem(err, "未能完成操作，请检查 PDF 或连接后重试。")); }
    finally { setBusy(false); }
  }
  return <section className="reading report-index">
    <header className="action-row spread"><h1>学生周报</h1>
      <label className="btn btn--primary report-upload" aria-busy={busy}><Upload size={16}/>{busy ? "处理中…" : "导入 PDF"}
        <input type="file" aria-label="导入 PDF" accept=".pdf,application/pdf" disabled={busy} onChange={e=>{
          const file = e.currentTarget.files?.[0]; e.currentTarget.value="";
          if (file) void run(async () => {
            const asset = await api.uploadBrowserFile(file);
            const result = await api.importReport(asset.asset_id);
            window.location.hash = "reports/" + result.id;
          });
        }}/>
      </label></header>
    {error && <p role="alert">{error}</p>}
    {data.weekly && <div className="action-row report-preference">
      <span className="quiet">{muted || !data.weekly.desk_limit ? "新周报只在这里显示。" : "案头每天最多展示 "+data.weekly.desk_limit+" 条普通建议。"}</span>
      <button className="btn subtle" disabled={busy} onClick={() => void run(async () => { await api.muteReports(!muted); })}>
        {muted ? "恢复案头提示" : "不再提示周报"}</button></div>}
    {!data.weekly && (data.loading ? <p role="status">正在读取周报…</p> :
      <div role="alert" className="action-row">暂时无法读取周报。<button className="btn" onClick={()=>void data.refresh()}>重试</button></div>)}
    {!list.length && data.weekly && <div className="report-empty">
      <h2>还没有收到周报</h2><p>导入一份 PDF 后，可以对照原文核对进展、承诺和卡点。</p>
    </div>}
    {groups.map(({title, items}) => !!items.length && <section className="report-group" key={title}>
      <h2>{title}<span>{items.length}</span></h2>
      {items.map(r => <a className="report-link" href={"#reports/" + r.id} key={r.id}>
        <FileText size={16}/>
        <span className="report-description">
          <strong>{r.person || "待确认作者"}{r.project_name && " · " + r.project_name}</strong>
          <span>{r.filename}</span>
        </span>
        <span className="report-activity" data-pending={r.state === "pending"}>
          <span>{reportStatus(r)}</span>
          <time dateTime={r.created_at}>{stamp(r.created_at)}</time>
        </span>
      </a>)}
    </section>)}
  </section>;
}

function Source({ api, report, entry }: { api: AtlasApi; report: Report; entry: Entry }) {
  const [url, setUrl] = useState("");
  const [error,setError] = useState(false);
  const [match,setMatch] = useState<"full"|"partial"|"none">("none");
  const [zoom,setZoom] = useState(false);
  useEffect(() => {
    let current = true, objectURL = "";
    api.reportPage(report.id,entry.id).then(result => {
      if (current) { objectURL = URL.createObjectURL(result.blob); setUrl(objectURL); setMatch(result.match); }
    }).catch(()=>{ if(current) setError(true); });
    return () => { current=false; if (objectURL) URL.revokeObjectURL(objectURL); };
  },[api,report.id,entry.id]);
  return <aside className="original-page" id={"source-"+entry.id} aria-label={"第 "+entry.page+" 页原文"}>
    <div className="action-row spread"><h2>原文 · 第 {entry.page} 页</h2><a href={"#media/"+report.asset_id}>查看文件</a></div>
    <blockquote>{entry.quote}</blockquote>
    {url && match==="partial" && <small className="source-match-note">原文只匹配到部分文字，请对照整句核实。</small>}
    {url && match==="none" && <small className="source-match-note">页面文字没有找到这段引文，请人工核对原页。</small>}
    {error ? <p role="alert">原页暂时无法预览，请打开文件核对。</p> : !url ? <p role="status">正在打开原页…</p> :
      <button className="paper-preview" aria-label="放大原页" onClick={()=>setZoom(true)}>
        <img src={url} alt={"周报第 "+entry.page+" 页"}/>
        <span><ZoomIn size={16}/>放大原页</span>
      </button>}
    {zoom && <Dialog title={"第 "+entry.page+" 页"} close={()=>setZoom(false)}>
      <div className="report-zoom" role="region" tabIndex={0} aria-label="周报原文，使用方向键滚动">
        <img src={url} alt="周报原文"/>
      </div>
    </Dialog>}
  </aside>;
}

function ReviewSheet({api, data, openChat, lineId, report:r, update}: Props & {report:Report; update:(v:Report)=>void}) {
  const sheet = useRef<HTMLElement>(null);
  const [narrow,setNarrow] = useState(false);
  const [collapsed,setCollapsed] = useState("");
  useLayoutEffect(()=>{
    const el = sheet.current!;
    const resize = () => setNarrow(el.clientWidth < 824);
    resize();
    const observer = new ResizeObserver(resize);
    observer.observe(el);
    return () => observer.disconnect();
  },[]);
  const [cid,setCid] = useState(r.contact_id || "");
  const [pid,setPid] = useState(r.project_id || "");
  const [active,setActive] = useState(lineId || r.entries.find(e=>e.decision==="pending")?.id);
  const [editing,setEditing] = useState("");
  const [edits,setEdits] = useState<Record<string,Entry>>({});
  const [newFor,setNewFor] = useState("");
  const [dialogError,setDialogError] = useState("");
  const [newTarget,setNewTarget] = useState<"contact"|"project"|"">("");
  const [projectEditing,setProjectEditing] = useState("");
  const [saving,setSaving] = useState(false);
  const [message,setMessage] = useState("");
  const [error,setError] = useState("");
  const [stale,setStale] = useState(false);
  const source = r.entries.find(e=>e.id===active) ?? r.entries[0];
  const pending = r.entries.filter(e=>e.decision==="pending").map(e=>edits[e.id] ?? e);
  const complete = (e:Entry) => !!e.summary.trim();
  const linked = data.contacts.some(c=>c.contact_id===cid);
  const edit = (entry:Entry) => setEdits(prev=>({...prev,[entry.id]:entry}));
  const projectOptions = data.projects.filter(p=>p.status==="active" || p.project_id===r.project_id);
  const defaultProject = projectOptions.find(p=>p.project_id===pid);
  const target = (e:Entry) => e.assigned_project_id || pid;
  const canConfirm = (entry:Entry) => complete(entry) && linked && projectOptions.some(p=>p.project_id===target(entry));
  const author = data.contacts.find(c=>c.contact_id===cid);
  const confirmed = r.entries.filter(e=>e.decision==="confirmed");
  const groups = [...new Set(confirmed.map(e=>e.project_id).filter((v):v is string=>!!v))];
  const feedback = (kind:Kind) => confirmed.find(e=>e.kind===kind)?.summary.trim().replace(/[。.!！]+$/,"");
  const issue=feedback("blocker"), plan=feedback("commitment"), progress=feedback("progress");
  const body = [(author?.display_name || r.person)+"，你好。", "",
    issue ? "周报里提到「"+issue+"」，方便带上相关记录，下次碰面时一起看看吗？" :
    progress ? "看到「"+progress+"」这项进展了，下次我们一起看一下结果。" : "周报收到了。",
    plan && "关于「"+plan+"」，如果时间上有困难，提前和我说一声。"].filter(v=>v!==undefined).join("\n");
  function discuss(projectId:string) {
    const context=confirmed.filter(e=>e.project_id===projectId).map(e=>
      kinds[e.kind]+" · 第 "+e.page+" 页 "+e.summary+"\n原文「"+e.quote+"」").join("\n");
    openChat(r.person+"的周报《"+r.filename+"》\n"+context+"\n请先梳理最值得当面追问的两点。",projectId);
  }
  function addProject(line="") { setNewFor(line); setNewTarget("project"); }
  function createdProject(id:string) {
    const row=pending.find(e=>e.id===newFor);
    if (row) edit({...row,assigned_project_id:id});
    else setPid(id);
    setProjectEditing(""); setNewTarget(""); void data.refresh();
  }
  const ready = r.state==="pending";
  const snoozed = postponed(r);
  const ignored = r.entries.some(e=>e.decision==="ignored") || r.state==="ignored";
  useEffect(()=>{
    if (lineId) {
      setActive(lineId);
      setCollapsed("");
      document.getElementById("entry-"+lineId)?.scrollIntoView({block:"center"});
    }
  },[lineId]);

  async function save(operation: Review["operation"], entries:Entry[] = [], ignore=false) {
    if (saving) return;
    setError(""); setMessage(""); setSaving(true);
    try {
      const next = await api.reviewReport(r.id, {
        version:r.version, operation, contact_id:cid || undefined, project_id:defaultProject?.project_id,
        choices:entries.map(e=>ignore ? {id:e.id,action:"ignore"} : {
          id:e.id,action:"confirm",kind:e.kind,summary:e.summary.trim(),due_date:e.kind==="commitment"?e.due_date:null,
          contact_id:cid || undefined,project_id:target(e) || undefined,
        }),
      });
      update(next);
      setEdits(previous=>Object.fromEntries(Object.entries(previous).filter(([key])=>next.entries.some(e=>e.id===key && e.decision==="pending"))));
      setMessage(operation==="later" ? "明天再提醒。" : operation==="restore" ? "已放回待核对列表。" :
        operation==="ignore" || ignore ? "已忽略，原件仍保留。" : "已收进课题。");
      if (entries.some(e=>e.id===editing) || operation==="ignore") setEditing("");
      setActive(next.entries.find(e=>e.decision==="pending")?.id ?? active);
      await data.refresh();
    } catch (e) {
      setStale(String(e).includes("409"));
      if (String(e).includes("422")) await data.refresh();
      setError(String(e).includes("课题")?"课题状态已变化，请重新选择归属。":problem(e,"未能保存，改动已保留在本页。"));
    } finally { setSaving(false); }
  }
  async function createTarget(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (saving || !newTarget) return;
    const form=new FormData(event.currentTarget), value=(key:string)=>String(form.get(key)??"").trim();
    setSaving(true); setDialogError("");
    try {
      if (!value("name")) { setDialogError("请填写姓名。"); return; }
      const address=value("address");
      const {contact}=await api.upsertContact({display_name:value("name"),relationship:"student",
        addresses:address?[address]:[],style_rules_md:""});
      setCid(contact.contact_id); setNewTarget(""); await data.refresh();
    } catch(e) { setDialogError(problem(e,"未能保存联系人。")); }
    finally { setSaving(false); }
  }
  async function retract(entry:Entry) {
    if (saving) return;
    setSaving(true); setError(""); setMessage("");
    try { update(await api.retractReportEntry(r.id,entry.id,r.version)); setActive(entry.id); setEditing(entry.id); setMessage("已撤回确认，内容回到待核对。"); await data.refresh(); }
    catch(e) {
      if (/引用|修改|关联记录/.test(String(e))) setError("这条记录已被修改或引用，请先核对课题中的关联记录。");
      else { setStale(String(e).includes("409")); setError(problem(e,"暂时无法撤回，请重试。")); }
    }
    finally { setSaving(false); }
  }
  return <section className="weekly" ref={sheet} data-single={narrow || !source}>
    <header className="report-title">
      <a className="report-back" href="#reports"><ArrowLeft size={15}/>全部周报</a>
      <h1>{r.person ? r.person+"的周报" : "核对周报"}</h1>
      <div className="action-row report-meta">
        <span>{ready && !snoozed && pending.length > 0 ? "待核对 · " : ""}{reportStatus(r)}</span>
        <time dateTime={r.created_at}>{stamp(r.created_at)}</time>
      </div>
      <div className="action-row report-files">
        <a href={"#media/"+r.asset_id}><FileText size={16}/>{r.filename}</a>
        {r.draft_id && <a href={"#inbox/"+r.draft_id}><Mail size={16}/>查看来信</a>}
      </div>
    </header>
    <div className="report-body">
      <div className="review-main">
        {ready ? <>
          <div className="report-target">
            <label className="field-group">汇报人<select className="select" value={cid} disabled={saving || !!r.confirmed}
              onChange={e=>setCid(e.target.value)}><option value="">选择联系人</option>
              {data.contacts.map(c=><option key={c.contact_id} value={c.contact_id}>
                {c.display_name}{c.addresses[0] ? " · "+c.addresses[0] : ""}</option>)}</select></label>
            <label className="field-group">默认课题<select className="select" value={defaultProject?.project_id || ""} disabled={saving}
              onChange={e=>setPid(e.target.value)}><option value="">逐条指定</option>
              {projectOptions.map(p=><option key={p.project_id} value={p.project_id}>{p.name} · {p.owner}{p.status!=="active" ? " · "+projectStates[p.status] : ""}</option>)}</select></label>
          </div>
          <div className="action-row report-basis"><small>{cid===r.contact_id && pid===r.project_id && !r.confirmed ? r.basis : "默认课题只用于未指定归属的条目"}</small>
            {!r.confirmed && <button className="btn subtle" disabled={saving} onClick={()=>{setDialogError("");setNewTarget("contact");}}>添加联系人</button>}
            <button className="btn subtle" disabled={saving} onClick={()=>addProject()}>添加课题</button></div>
          {defaultProject && defaultProject.status!=="active" &&
            <p role="status">原课题{projectStates[defaultProject.status]}。确认后仍归入「{defaultProject.name}」，也可以另选进行中的课题。</p>}
          {!linked && <p className="quiet">请先选择汇报人，再确认收录。</p>}
          {pending.some(e=>!projectOptions.some(p=>p.project_id===target(e))) &&
            <p className="quiet">请选择默认课题，或为未分配的内容单独选择课题。</p>}
          {newTarget==="contact" && <Dialog title="添加学生" busy={saving} close={()=>setNewTarget("")}>
            <form className="project-fields" onSubmit={e=>void createTarget(e)}>
              <label className="field-group">姓名<input className="input" name="name" defaultValue={r.person} maxLength={100} required/></label>
              <label className="field-group">邮箱（可选）<input className="input" type="email" name="address"/></label>
              {dialogError && <p role="alert">{dialogError}</p>}
              <button className="btn btn--primary" disabled={saving}>保存并选用</button>
            </form>
          </Dialog>}
          {newTarget==="project" && <ProjectEditor api={api} edit={{section:"project"}} evidence={[]}
            owners={data.contacts.map(c=>c.display_name)} defaultOwner={author?.display_name || r.person || "我"}
            onClose={()=>setNewTarget("")} onSaved={createdProject}/>}
        </> : <div className="action-row">
          {r.contact_id && <a href={"#projects/members/"+r.contact_id}>查看{r.person}的会前底稿</a>}
          {groups.map(id=><a key={id} href={"#projects/"+id}>{data.projects.find(p=>p.project_id===id)?.name}</a>)}
        </div>}
        {r.warning && <p role="alert">{r.warning}</p>}
        {!r.entries.length && <p className="report-no-lines">没有可核对的条目。<a href={"#media/"+r.asset_id}>查看 PDF 原件</a></p>}
        {r.entries.map((original,index)=>{
          const e = original.decision==="pending" ? edits[original.id] ?? original : original;
          const open = editing===e.id && e.decision==="pending";
          const assigned=projectOptions.find(p=>p.project_id===target(e));
          const showSource = e.id === source?.id && (!narrow || collapsed !== e.id);
          return <article key={e.id} id={"entry-"+e.id} className="review-row" data-selected={showSource} data-decision={e.decision}>
            <div className="action-row line-label">
              <h3><span>{index+1}.</span> {kinds[e.kind]}</h3>
              <button className="btn subtle source-toggle" aria-pressed={showSource} aria-controls={showSource ? "source-"+e.id : undefined}
                onClick={()=>{setActive(e.id);setCollapsed(narrow && showSource ? e.id : "");}}>
                <FileText size={14}/><span>p.{e.page}</span></button>
              {e.decision==="pending" && !open && projectEditing!==e.id &&
                <button className="btn subtle assign-line" disabled={saving} onClick={()=>setProjectEditing(e.id)}>
                  {assigned ? (e.assigned_project_id ? "归入 "+assigned.name+
                    (assigned.status==="active"?"":" · "+projectStates[assigned.status]) : "改归属") : "选择课题"}
                </button>}
            </div>
            {open ? <div className="stack edit-entry">
              <select className="select" aria-label="类型" disabled={saving} value={e.kind}
                onChange={ev=>edit({...e,kind:ev.target.value as Kind})}>
                {Object.entries(kinds).map(([k,name])=><option value={k} key={k}>{name}</option>)}</select>
              <AutoTextarea className="textarea" aria-label="归档内容" maxLength={500} value={e.summary} disabled={saving}
                onChange={ev=>edit({...e,summary:ev.target.value})}/>
            </div> : <p>{e.summary}</p>}
            {narrow && showSource && <div className="mobile-source"><Source key={e.id} api={api} report={r} entry={e}/></div>}
            {e.decision==="pending" && (projectEditing===e.id || open) && <div className="entry-project">
              <span>归入</span>
              <select className="select" aria-label="这条内容归属课题" value={e.assigned_project_id || ""} disabled={saving}
                onChange={ev=>{
                  if(ev.target.value==="new") addProject(e.id);
                  else {edit({...e,assigned_project_id:ev.target.value || null});setProjectEditing("");}
                }}>
                <option value="">{defaultProject?"沿用默认 · "+defaultProject.name:"选择课题"}</option>
                {projectOptions.map(p=><option key={p.project_id} value={p.project_id}>
                  {p.name}{p.status!=="active" && " · "+projectStates[p.status]}</option>)}
                <option value="new">添加课题…</option>
              </select>
              {!open && <button className="btn subtle" disabled={saving} onClick={()=>setProjectEditing("")}>收起</button>}
            </div>}
            {e.kind==="commitment" && (e.decision==="pending" ? <label className="due-input">承诺日期
              <input className="input" aria-label="承诺日期" type="date" value={e.due_date || ""} disabled={saving}
                onChange={ev=>edit({...e,due_date:ev.target.value || null})}/>
              <small>{e.due_date ? (original.due_date===e.due_date ? "参考日期 "+r.anchor : "手动指定") : "留空只记录承诺，暂不提醒"}</small></label> :
              <small>{e.due_date ? "核对时约定 "+e.due_date : "日期待定"}</small>)}
            {e.decision==="pending" ? <div className="action-row line-actions">
              <button className="btn subtle line-confirm" disabled={!canConfirm(e) || saving || stale} onClick={()=>void save("review",[e])}>
                <Check size={15}/>确认</button>
              <button className="btn subtle" disabled={saving} onClick={()=>{setActive(e.id);setEditing(open?"":e.id);}}>
                <Pencil size={14}/>{open?"收起":"修改"}</button>
              <button className="btn subtle" disabled={saving || stale} onClick={()=>void save("review",[e],true)}>忽略</button>
            </div> : <div className="action-row">
              <small>{e.decision==="confirmed"?"已收录":"已忽略"}</small>
              {e.evidence_id && <a href={["#projects",e.project_id || r.project_id,"evidence",e.evidence_id].join("/")}>{e.target_project_name || "课题记录"}</a>}
              {e.kind==="commitment" && e.record_id && <a href={"#autonomy/commitments/"+e.record_id}>查看承诺</a>}
              {e.kind==="blocker" && e.record_id && <a href={["#projects",e.project_id || r.project_id,"actions",e.record_id].join("/")}>查看卡点</a>}
              {e.decision==="confirmed" && <button className="btn subtle" disabled={saving || stale} onClick={()=>void retract(e)}>撤回确认</button>}
            </div>}
          </article>;
        })}
        {message && <p role="status">{message}</p>}
        {error && <p role="alert">{error} {stale && <button className="btn" onClick={()=>window.location.reload()}>重新读取</button>}</p>}
        <div className="action-row review-actions">
          {ready && <>
            {!!pending.length && <button className="btn btn--primary" disabled={saving || stale || !pending.every(canConfirm)}
              onClick={()=>void save("review",pending)}><Check size={16}/>确认并收录 {pending.length} 条</button>}
            {!snoozed && <button className="btn" disabled={saving || stale} onClick={()=>void save("later")}><Clock3 size={15}/>明天再看</button>}
            <button className="btn subtle" disabled={saving || stale} onClick={()=>void save("ignore")}>{r.confirmed?"忽略剩余":"忽略整份"}</button>
          </>}
          {(ignored || snoozed) && <button className="btn subtle" disabled={saving || stale} onClick={()=>void save("restore")}>
            <RotateCcw size={15}/>{ignored?"恢复已忽略内容":"取消推迟"}</button>}
          {!ready && <a href="#desk">回到今日案头</a>}
          {r.state==="reviewed" && !!confirmed.length && <>
            <PrepareMail api={api} contact={author} subject="周报反馈" label={"给"+r.person+"写反馈"} body={body} disabled={saving}/>
            {groups.map(id=><button key={id} className="btn" onClick={()=>discuss(id)}><MessageCircle size={15}/>
              {groups.length===1?"发起课题讨论":"讨论"+data.projects.find(p=>p.project_id===id)?.name}</button>)}
          </>}
        </div>
      </div>
      {!narrow && source && <div className="desktop-source"><Source key={source.id} api={api} report={r} entry={source}/></div>}
    </div>
  </section>;
}
