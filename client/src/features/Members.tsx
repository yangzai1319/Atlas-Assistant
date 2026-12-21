import { useEffect, useRef, useState, type FormEvent } from "react";
import { ChevronRight, Printer, Search } from "lucide-react";
import type { AtlasApi } from "../lib/api";
import type { MemberSummary } from "../lib/types";
import { problem, stamp } from "../lib/display";
import type { WorkspaceData } from "../lib/useWorkspace";
import "../styles/member.css";

type Props = { api:AtlasApi; workspace:WorkspaceData; view?:string };
type Overview = Awaited<ReturnType<AtlasApi["memberOverview"]>>;
const memberLink = (id:string) => "#projects/members/"+id;
const reportLink = (id:string,entry:string) => "#reports/"+id+"/"+entry;
const agendaFilters = [
  {name:"全部", short:"全部", test:(_:MemberSummary)=>true},
  {name:"有卡点", short:"卡点", test:(m:MemberSummary)=>m.blockers.length>0},
  {name:"承诺到期", short:"到期", test:(m:MemberSummary)=>m.due.length>0},
  {name:"周报待核对", short:"待核对", test:(m:MemberSummary)=>m.pending>0},
  {name:"久未更新", short:"未更新", test:(m:MemberSummary)=>m.quiet},
];

function signals(row?:MemberSummary) {
  if (!row) return [];
  return [
    row.blockers.length && row.blockers.length+" 个卡点",
    row.overdue && row.overdue+" 项逾期",
    row.pending && row.pending+" 份周报待核对",
    row.quiet && (row.quiet_days == null ? "久未更新" : row.quiet_days+" 天未更新"),
    row.due.some(c=>c.overdue && c.update?.possible_delivery) && "可能已交，核对材料",
  ].filter((s):s is string=>!!s);
}

function talkingPoint(row:MemberSummary, focus:number) {
  const blocker=row.blockers[0], due=row.due[0];
  const topics=[
    row.progress && "进展 · "+row.progress.summary,
    blocker && "卡点 · "+(blocker.prerequisite || blocker.title),
    due && (due.update?.possible_delivery?"核对是否已交":due.overdue?"逾期":"到期")+" · "+due.due_date+" "+due.title,
    row.pending>0 && "待核对 · "+(row.reports.find(r=>r.state==="pending")?.filename || "周报"),
    row.quiet && (row.quiet_days == null ? "久未更新" : row.quiet_days+" 天未更新")+" · 了解进展和所需支持",
  ];
  const text=(focus>0 && topics[focus]) || topics.slice(1).find(Boolean) || topics[0] ||
    (row.reports[0] ? "周报 · "+row.reports[0].filename : "了解进展和所需支持");
  return text.length>46?text.slice(0,45)+"…":text;
}

export function Members({api,workspace,view}:Props) {
  const meeting = view==="meeting";
  const [focus,setFocus]=useState(0);
  const [outline,setOutline]=useState(true);
  const [query,setQuery]=useState("");
  const [overview,setOverview]=useState<Overview>();
  const [error,setError]=useState("");
  const [retry,setRetry]=useState(0);
  const {contacts, projects, revision}=workspace;
  useEffect(()=>{
    let live=true;
    api.memberOverview().then(data=>{ if(live){setOverview(data);setError("");} })
      .catch(e=>{ if(live)setError(problem(e,"成员近况暂时无法读取。")); });
    return ()=>{live=false;};
  },[api,revision,retry]);
  const search=query.trim().toLowerCase();
  const members=contacts.map(c=>{
    const row=overview?.members.find(m=>m.contact_id===c.contact_id);
    const alerts=signals(row);
    const names=row?.projects.map(p=>p.name) ?? [];
    const rank=(row?.blockers.length?8:0)+(row?.overdue?4:0)+(row?.pending?2:0)+(row?.quiet?1:0);
    const email=contacts.some(v=>v.contact_id!==c.contact_id && v.display_name===c.display_name) ? c.addresses[0] : "";
    return {c,row,alerts,names,rank,email};
  }).filter(({c,row,names,alerts})=>meeting
    ? c.relationship==="student" && row && (alerts.length || row.reports.length || row.due.length)
    : [c.display_name,...c.addresses,...names].some(v=>v.toLowerCase().includes(search)))
    .sort((a,b)=>b.rank-a.rank || b.alerts.length-a.alerts.length ||
      Number(!!b.row?.reports.length)-Number(!!a.row?.reports.length) || a.c.display_name.localeCompare(b.c.display_name,"zh-CN"));
  const missing=[...new Set(projects.map(p=>p.owner))].filter(n=>n!=="我" && n.toLowerCase().includes(search) &&
    !contacts.some(c=>c.display_name===n));
  const retryButton=error && <p role="alert">{error} <button className="btn" onClick={()=>setRetry(v=>v+1)}>重试</button></p>;
  const visible=members.filter(({row})=>row && agendaFilters[focus].test(row));
  if (meeting) return <section className="reading meeting" data-outline={outline}>
    <header className="member-heading">
      <h1>本周组会</h1>
      <div className="action-row meeting-controls">
        <label className="print-option"><input type="checkbox" checked={outline} onChange={e=>setOutline(e.target.checked)}/>只印提纲</label>
        <button className="btn subtle" disabled={!visible.length} onClick={()=>window.print()}>
          <Printer size={16} aria-hidden/>{outline ? "打印提纲" : "打印全文"}
        </button>
      </div>
    </header>
    {overview && <p className="member-meta">
      <span><time dateTime={overview.since}>{overview.since}</time> 至 <time dateTime={overview.today}>{overview.today}</time></span>
      <span>含未来 7 天到期的承诺</span>
    </p>}
    {retryButton}
    {!overview && !error && <p role="status">正在汇总近况…</p>}
    {overview && !members.length && <p className="quiet">近七天没有需要带到组会的记录。</p>}
    {overview && !!members.length && <>
      <div className="agenda-filters meeting-controls" role="group" aria-label="按近况筛选">
        {agendaFilters.map(({name,short,test},i)=>{
          const count=members.filter(({row})=>row && test(row)).length;
          return <button key={name} aria-label={name+" "+count} aria-pressed={focus===i} disabled={!count}
            onClick={()=>setFocus(i)}><span>{name}</span><span>{short}</span> <small>{count}</small></button>;
        })}
      </div>
      <p className="meeting-scope">{agendaFilters[focus].name} · {visible.length} 位同学 · {outline ? "组会提纲" : "完整记录"}</p>
      {!visible.length && <p className="quiet">这组记录已处理完。<button className="btn subtle" onClick={()=>setFocus(0)}>查看全部</button></p>}
      {outline && <table className="meeting-outline">
        <thead><tr><th scope="col">成员</th><th scope="col">本次先看 · 每人摘一项</th><th scope="col">决定与下周安排</th></tr></thead>
        <tbody>{visible.map(({c,row,email})=>row && <tr key={c.contact_id}>
          <td><strong>{c.display_name}</strong><small>{email || row.projects.map(p=>p.name).join("、")}</small></td>
          <td>{talkingPoint(row,focus)}</td><td/>
        </tr>)}</tbody>
      </table>}
      {members.map(({c,row,alerts,email})=>row && <div key={c.contact_id} hidden={!agendaFilters[focus].test(row)}>
        <MeetingRow name={c.display_name} email={email} row={row} alerts={alerts} api={api}
          next={overview.next_week} refresh={workspace.refresh}/>
      </div>)}
    </>}
  </section>;
  return <section className="reading roster">
    <header className="member-heading">
      <h1>成员</h1><a className="btn subtle" href="#memory/contacts">管理联系人</a>
    </header>
    <label className="roster-search">
      <Search size={16} aria-hidden/>
      <input className="input" aria-label="搜索成员" placeholder="搜索姓名、邮箱或课题" type="search" value={query} onChange={e=>setQuery(e.target.value)}/>
    </label>
    {retryButton}
    {!overview && !error && <p className="quiet" role="status">正在读取成员近况…</p>}
    {(overview || error) && !members.length && !missing.length && <p role="status" className="member-empty">
      {search ? <>没有匹配的成员。<button className="btn subtle" onClick={()=>setQuery("")}>清除搜索</button></>
        : <>还没有成员。<a href="#memory/contacts">添加联系人</a></>}
    </p>}
    {!!members.length && <ul className="member-list">
      {members.map(({c,names,alerts,row,email})=>{
        const status=alerts.join(" · ") || (row?.reports.length ? "收到新周报" : "");
        return <li key={c.contact_id}><a className="member-link" href={memberLink(c.contact_id)}>
          <span><strong>{c.display_name}</strong>
            <small>{[names.join("、"),email].filter(Boolean).join(" · ") || c.addresses[0] || "查看会前底稿"}</small></span>
          {status && <span className="member-signals">{status}</span>}
          <ChevronRight size={16} aria-hidden/>
        </a></li>;
      })}
    </ul>}
    {!!missing.length && <section className="roster-missing">
      <h2>尚未关联的负责人</h2>
      {missing.map(n=><article key={n} className="entry">
        <div className="member-heading"><h3>{n}</h3><a href="#memory/contacts">补充联系人</a></div>
        {projects.filter(p=>p.owner===n).map(p=><a key={p.project_id} href={"#projects/"+p.project_id}>{p.name}</a>)}
      </article>)}
    </section>}
  </section>;
}

function MeetingRow({api,row,name,email,alerts,next,refresh}:{
  api:AtlasApi; row:MemberSummary; name:string; email?:string; alerts:string[]; next:string; refresh:()=>Promise<void>
}) {
  const [mode,setMode]=useState<"decision"|"promise" | "">("");
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [saved,setSaved]=useState("");
  const opener=useRef<HTMLButtonElement | null>(null);
  const savedLink=useRef<HTMLAnchorElement | null>(null);
  useEffect(()=>{ if (saved) savedLink.current?.focus(); },[saved]);
  const decision=mode==="decision";
  const progress=row.progress;
  const question=row.questions[0];
  const previous=row.projects.find(p=>p.decision && p.project_id===question?.project_id) ??
    row.projects.filter(p=>p.decision).sort((a,b)=>b.decision!.updated_at.localeCompare(a.decision!.updated_at))[0];
  function start(value:typeof mode, trigger?:HTMLButtonElement) {
    if (trigger) opener.current=trigger;
    else opener.current?.focus();
    setMode(value);setError("");setSaved("");
  }
  async function submit(e:FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (busy || !mode) return;
    const form=new FormData(e.currentTarget);
    const get=(key:string)=>String(form.get(key) ?? "").trim();
    const pid=get("project"), text=get("text");
    if (!text || (decision && !get("reason"))) {setError("请补全这条记录。");return;}
    setBusy(true);setError("");
    try {
      if(decision) {
        const result=await api.saveProjectRecord(pid,"decisions",undefined,{
          title:("组会 · "+name+" · "+text).slice(0,160),status:"decided",outcome:text,rationale:get("reason")});
        if ("item" in result) setSaved("#projects/"+pid+"/decisions/"+result.item.id);
      } else {
        const result=await api.updateAutonomy({path:"commitments",body:{project_id:pid,contact_id:row.contact_id,
          person:name,direction:"incoming",title:text,due_date:get("due")}}) as {id:string};
        setSaved("#autonomy/commitments/"+result.id);
      }
      setMode("");await refresh();
    } catch(e) {setError(problem(e,"记录未保存，请核对后重试。"));}
    finally {setBusy(false);}
  }
  return <article className="meeting-row">
    <header><h2><a href={memberLink(row.contact_id)}>{name}</a></h2>
      {email && <small>{email}</small>}
      {!!row.projects.length && <small>{row.projects.map(p=>p.name).join("、")}</small>}
      {!!alerts.length && <span className="member-signals">{alerts.join(" · ")}</span>}
    </header>
    <div className="meeting-notes">
      {row.blockers.map(b=><p key={b.id}><b>卡点</b>{b.prerequisite || b.title}{" "}
        <a className="meeting-ref" href={b.report_id && b.line_id?reportLink(b.report_id,b.line_id):"#projects/"+b.project_id+"/actions/"+b.id}>
          {b.page?"第 "+b.page+" 页":"查看记录"}</a></p>)}
      {row.due.map(c=><p key={c.id}><b>{c.update?.possible_delivery?"待核实":c.overdue?"已逾期":"将到期"}</b>
        <a href={"#autonomy/commitments/"+c.id}>{c.title}</a> · {c.due_date}{" "}
        {c.update && <a href={c.update.href}>{c.update.possible_delivery?"可能已交，核对材料":"查看进展"}</a>}</p>)}
      {progress && <p><b>进展</b>{progress.summary} <a className="meeting-ref" href={reportLink(progress.report_id,progress.id)}>第 {progress.page} 页</a></p>}
      {previous?.decision && <p><b>上次决定</b><a href={"#projects/"+previous.project_id+"/decisions/"+previous.decision.id}>
        {row.projects.length>1 && previous.name+" · "}{previous.decision.outcome}</a></p>}
      {question && <p><b>追问</b><a href={question.href}>{question.text}</a></p>}
      {!!row.reports.length && <div className="meeting-sources">
        {row.reports.map(r=><a className="meeting-paper" key={r.id} href={"#reports/"+r.id}>
          <span>{r.state==="pending"?"待核对":"已核对"} · {r.filename}</span>
          <time dateTime={r.created_at}>{stamp(r.created_at)}</time></a>)}
      </div>}
      <div className="action-row meeting-controls">
        {row.projects.length ? <>
          <button className="btn subtle" disabled={busy} aria-pressed={decision} onClick={e=>start("decision",e.currentTarget)}>记下决定</button>
          <button className="btn subtle" disabled={busy} aria-pressed={mode==="promise"} onClick={e=>start("promise",e.currentTarget)}>下周承诺</button>
        </> : <a href={memberLink(row.contact_id)}>先关联课题</a>}
        {saved && <span role="status"><a ref={savedLink} href={saved}>已记录，查看详情</a></span>}
      </div>
      {mode && <form className="meeting-record" aria-label={name+(decision?"的组会决定":"的下周承诺")} key={mode} onSubmit={submit}>
        {row.projects.length===1 ? <>
          <input type="hidden" name="project" value={row.projects[0].project_id}/>
          <p className="meeting-record-context">{row.projects[0].name}</p>
        </> : <label className="field-group meeting-record-project">课题<select className="select" name="project" required disabled={busy}>
          <option value="">选择课题</option>{row.projects.map(p=><option value={p.project_id} key={p.project_id}>{p.name}</option>)}
        </select></label>}
        <label className="field-group meeting-record-main">{decision?"组会决定":name+"答应交付什么"}
          <input autoFocus className="input" name="text" maxLength={decision?2000:160} disabled={busy} required/></label>
        {decision ? <label className="field-group">理由<input className="input" name="reason" maxLength={2000} disabled={busy} required/></label>
          : <label className="field-group">截止日期<input className="input" name="due" type="date" defaultValue={next} disabled={busy} required/></label>}
        {error && <p role="alert">{error}</p>}
        <div className="action-row"><button disabled={busy} className="btn btn--primary">{busy?"正在保存…":decision?"确认决定":"登记承诺"}</button>
          <button disabled={busy} className="btn subtle" type="button" onClick={()=>start("")}>取消</button></div>
      </form>}
    </div>
  </article>;
}
