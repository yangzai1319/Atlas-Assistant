import { useState } from "react";
import { ArrowUpRight, Bell, BookOpen, CalendarDays, ChevronRight, CircleAlert, FilePenLine, Mail,
  MessageCircle, NotebookPen, Scale, ShieldCheck, UsersRound, ChevronDown, ChevronUp, type LucideIcon } from "lucide-react";
import type { AtlasApi } from "../lib/api";
import type { WorkspaceData } from "../lib/useWorkspace";
import { changeText, dateKey, needsReply, stamp } from "../lib/display";
import { AutoTextarea } from "../components/AutoTextarea";
import { reportCount } from "../lib/reports";
import { PrepareMail } from "../components/PrepareMail";
import "../styles/desk.css";

type Entry = { icon: LucideIcon; title: string; meta: string; date: string; href: string; urgent?: boolean; review?: boolean };

export function DeskView({ api, data, openChat }: {
  api: AtlasApi; data: WorkspaceData; openChat: (text: string, pid?:string) => void;
}) {
  const { mail, approvals, projects, snapshots, agenda, items, loading, issues } = data;
  const [text, setText] = useState("");
  const [saving, setSaving] = useState(false);
  const [suggestion,setSuggestion]=useState<Awaited<ReturnType<AtlasApi["noteProposal"]>>>();
  const [chosen,setChosen]=useState("");
  const options=projects.filter(p=>p.status==="active");
  const target=options.find(p=>p.project_id===(chosen || suggestion?.project_id));
  const person=data.contacts.find(c=>c.contact_id===suggestion?.contact_id) ??
    (issues.includes("联系人") || loading ? suggestion?.contact : undefined);
  async function suggest() {
    if (saving || !text.trim()) return;
    setChosen(""); setSaving(true);setNotice("正在查找关联…");
    try { setSuggestion(await api.noteProposal(text.trim())); setNotice(""); }
    catch { setNotice("暂时无法查找关联，随手记已留在输入框。"); }
    finally { setSaving(false); }
  }
  async function collectNote() {
    if (!target || saving || !text.trim()) return;
    setSaving(true);
    try {
      await api.saveProjectRecord(target.project_id,"evidence",undefined,{
        source_type:"manual",source_ref:"今日案头 · 随手记",summary:text.trim(),confidence:"unverified"});
      setNotice("已收进"+target.name+"，待核对。");setSuggestion(undefined);setText("");await data.refresh();
    } catch {setNotice("收录未完成，内容仍保留在这里。");}
    finally {setSaving(false);}
  }
  const [notice, setNotice] = useState("");
  const [filter,setFilter]=useState(0);
  const [all, setAll] = useState(false);
  const now = agenda ? new Date(new Date(Date.now()+agenda.schedule.offset*60000).toISOString().slice(0,10)+"T12:00:00") : new Date();
  const today = dateKey(now);
  const queue: Entry[] = [];
  const dates: Entry[] = [];
  for (const a of approvals) if (a.status === "pending") queue.push({
    icon: ShieldCheck, title: a.summary, meta: "操作授权", date: a.created_at, href: "#ops/" + a.approval_id, urgent: true,
  });
  const latest = snapshots[0];
  if (latest && ["critical","warning"].includes(latest.status)) queue.push({
    icon: CircleAlert, title: "磁盘空间不足", meta: "已用 " + latest.metrics.disk_used_pct + "%",
    date: latest.created_at, href: "#ops", urgent: true,
  });
  const reports = data.spotlight?.reports ?? [];
  for (const r of reports) queue.push({
    icon: FilePenLine, title: (r.person || "待确认作者") + "的周报", date: r.created_at,
    meta: [r.project_name, reportCount(r), mail.some(m=>m.draft_id===r.draft_id && needsReply(m.state)) && "待回信"].filter(Boolean).join(" / "),
    href: "#reports/" + r.id, review:true,
  });
  for (const d of mail) if (needsReply(d.state) && !reports.some(r=>r.draft_id===d.draft_id)) queue.push({
    icon: Mail, title: d.subject || "无主题邮件", date: d.received_at || d.updated_at,
    meta: [d.state === "SEND_FAILED" ? "发送未完成" : "待回复", d.sender_name].filter(Boolean).join(" / "),
    href: "#inbox/" + d.draft_id,
  });
  for (const i of items) {
    const href = ["#projects", i.project_id, i.section, i.id].join("/");
    if (i.due_date) dates.push({ icon: CalendarDays, title: i.title, date: i.due_date, meta: i.owner + " / " + i.name, href });
    else queue.push({
      icon: i.section === "decisions" ? Scale : CircleAlert, title: i.title,
      meta: [i.section === "decisions" ? "待决定" : "受阻", i.name, i.detail].filter(Boolean).join("  /  "),
      date: i.updated_at, href,
    });
  }
  for (const c of agenda?.commitments ?? []) if (!c.result && c.due_date) dates.push({
    icon: CalendarDays, title: c.title, date: c.due_date, meta: c.person, href: "#autonomy/commitments/" + c.id,
  });
  if (!agenda?.quiet) for (const n of agenda?.notices ?? []) {
    const student = n.kind==="student_followup" || n.kind==="student_quiet";
    if ((student || n.kind==="comparison" || (n.kind==="review" && n.payload.report_id)) && data.spotlight?.notices.includes(n.id)) queue.push({
      icon:student?Mail:Scale, date:n.created_at,
      title:n.kind==="comparison" && n.payload.filename ? n.payload.filename+" · 待核对" : n.title,
      meta:n.payload.items?.[0]?.difference || (student && n.payload.draft?"查看跟进稿 · ":"")+n.reason,
      href:student?"#projects/members/"+n.payload.contact_id+"/"+n.id:"#autonomy/inbox/"+n.id,review:true,
    });
    if (["source", "research"].includes(n.kind) && (n.priority >= 3 || data.spotlight?.notices.includes(n.id))) queue.push({
      icon: CircleAlert, title: n.title, date: n.created_at, meta: n.reason,
      href: "#autonomy/inbox/" + n.id, urgent: n.priority >= 3,
    });
  }
  queue.sort((a,b) => Number(!!b.urgent) - Number(!!a.urgent) || Number(!!b.review) - Number(!!a.review) || (a.review && b.review ? 0 : a.date.localeCompare(b.date)));
  dates.sort((a,b) => a.date.localeCompare(b.date));
  const tabs = ["全部","周报","邮件","其他"];
  const groupOf=(item:Entry)=>item.href.startsWith("#reports/")?1:item.href.startsWith("#inbox/")?2:3;
  const filtered=filter ? queue.filter(row=>groupOf(row)===filter) : queue;
  async function saveNote() {
    if (saving || !text.trim()) return;
    setSaving(true);
    setNotice("");
    try {
      await api.createFact({ title: text.trim().split("\n")[0].slice(0, 60), content: text.trim(), scope: "research", tags: ["随手记"] });
      setText(""); setSuggestion(undefined); setNotice("已保存到笔记"); await data.refresh();
    } catch { setNotice("保存未完成，请检查连接。"); }
    finally { setSaving(false); }
  }

  return <div className="desk">
    <header className="desk-heading">
      <div className="date-leaf" aria-hidden="true">
        <svg viewBox="0 0 54 56" fill="none" stroke="currentColor" strokeLinecap="round">
          <rect x="3" y="7" width="48" height="46" rx="4"/>
          <path d="M3 19h48" stroke="var(--color-link-blue)"/>
          <path d="M15 3v8M39 3v8" strokeWidth="3"/>
        </svg><b>{now.getDate()}</b>
      </div>
      <div><h1>今日案头</h1>
        <time dateTime={today}>{now.toLocaleDateString("zh-CN",{year:"numeric", month:"long", day:"numeric"})}
          <span>{now.toLocaleDateString("zh-CN",{weekday:"long"})}</span></time>
      </div>
      <a className="btn subtle" href="#projects/members/meeting"><UsersRound size={16}/>本周组会</a>
    </header>
    <div className="desk-notes">
        <form className="quick-note" onSubmit={e => { e.preventDefault(); if (text.trim()) openChat(text.trim()); }}>
          <div className="quick-line"><NotebookPen size={18}/>
          <AutoTextarea aria-label="随手记" rows={1} maxLength={8000} placeholder="随手记下想法、线索或问题…"
            disabled={saving} value={text} onChange={e => { setText(e.target.value); setNotice(""); setSuggestion(undefined); }}
            onKeyDown={e => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && !e.nativeEvent.isComposing) e.currentTarget.form?.requestSubmit(); }}/></div>
          <div className="action-row">
            <button className="btn subtle" type="button" disabled={saving || !text.trim()} onClick={() => void saveNote()}>
              存为笔记</button>
            {text.trim() && <button type="button" className="btn subtle" disabled={saving} onClick={()=>void suggest()}>找关联</button>}
            <span role="status" className="quiet">{notice}</span>
            <button className={text.trim()?"btn btn--primary":"btn subtle"} disabled={saving || !text.trim()}>带入对话<ArrowUpRight size={16}/></button>
          </div>
        </form>
        {suggestion && <section className="note-suggestion">
          <p>{suggestion.reason}</p>
          {!options.some(p=>p.project_id===suggestion.project_id) && (options.length ?
            <label className="field-group">选择归属课题
              <select className="select" value={chosen} onChange={e=>setChosen(e.target.value)}>
                <option value="">选一个课题…</option>
                {options.map(p=><option key={p.project_id} value={p.project_id}>{p.name} · {p.owner}</option>)}
              </select>
            </label> : !loading && <a href="#projects">去添加课题</a>)}
          <div className="action-row">
            {target && <a href={"#projects/"+target.project_id}>{target.name}</a>}
            {person && <a href={"#projects/members/"+person.contact_id}>{person.display_name}</a>}
          </div>
          <div className="action-row">
            {target && <>{text.trim().length<=2000 ? <button className="btn" disabled={saving} onClick={()=>void collectNote()}>收进课题资料</button> :
              <small>课题摘要限 2000 字，可以先存为笔记。</small>}
              <button className="btn" disabled={saving} onClick={()=>openChat(text.trim(),target.project_id)}>带入课题讨论</button></>}
            {person && <PrepareMail api={api} contact={person} subject={target?.name || "一条线索"} label={"写给"+person.display_name}
              body={person.display_name+"，你好。\n\n"+suggestion.draft}/>}
            <button className="btn subtle" onClick={()=>setSuggestion(undefined)}>收起</button>
          </div>
        </section>}
    </div>
    <section className="desk-block">
      <div className="desk-head">
        <h2>等你处理{!loading && <span>{filtered.length}</span>}</h2>
        {!!queue.length && <div className="queue-filter" role="group" aria-label="筛选待办">
          {tabs.map((name,i)=><button key={name} aria-pressed={filter===i}
            onClick={()=>{setFilter(i);setAll(false);}}>{name}</button>)}
        </div>}
      </div>
      {loading ? <p role="status">正在整理待办…</p> : !filtered.length &&
        <p>{issues.length ? "待办尚未完整载入。" : filter ? "这类待办已经处理完了。" : "暂时没有待办。"}
          {filter===1 && <a href="#reports">查看周报</a>}{filter===2 && <a href="#inbox">查看邮件</a>}</p>}
      {filtered.slice(0,all?undefined:6).map(({icon:Icon,href,title,date,meta,urgent})=>
        <a className="task" href={href} key={href}>
          <Icon size={18} className={urgent?"attention":undefined}/>
          <span className="task-text"><strong>{title}</strong><small>{meta}</small></span>
          <time dateTime={date}>{stamp(date)}</time>
        </a>)}
      {filtered.length>6 && <button className="desk-more" onClick={()=>setAll(!all)} aria-expanded={all}>
        {all ? <><ChevronUp size={15}/>收起</> : <><ChevronDown size={15}/>另有 {filtered.length-6} 项</>}</button>}
    </section>
        <section className="desk-block">
          <div className="desk-head"><h2>近期日程</h2>
            <a href="#autonomy"><Bell size={15}/>提醒{agenda && !agenda.quiet && agenda.notices.length > 0 ? " " + agenda.notices.length : ""}</a>
          </div>
          {loading ? <p>正在读取日程…</p> : dates.length === 0 && <p>{issues.includes("提醒") || issues.includes("课题进度") ? "日程尚未完整载入。" : "暂无到期事项。"}</p>}
          {dates.slice(0, 4).map(renderDate)}
          {dates.length > 4 && <details><summary>另有 {dates.length - 4} 项</summary>{dates.slice(4).map(renderDate)}</details>}
        </section>
        <section className="desk-block">
          <div className="desk-head"><h2>课题近况</h2><div className="action-row">
            <a href="#projects">全部课题<ChevronRight size={15}/></a></div></div>
          {loading ? <p>正在读取课题…</p> : !projects.length && (issues.includes("课题") ? <p>课题暂不可用。</p> :
            <a className="btn subtle" href="#projects"><FilePenLine size={16}/>添加课题</a>)}
          {projects.slice(0, 4).map(p => <a key={p.project_id} className="recent" href={"#projects/" + p.project_id}>
            <BookOpen size={16}/><span className="task-text"><strong>{p.name}</strong><small>{changeText(p.latest_change) || p.goal}</small></span>
            <time dateTime={p.updated_at}>{stamp(p.updated_at)}</time>
          </a>)}
        </section>
        {!!agenda?.plan.some(p => !p.deferred) && <section className="desk-block">
          <div className="desk-head"><h2>接下来</h2><a href="#autonomy">今日计划</a></div>
          {agenda.plan.filter(p => !p.deferred).slice(0, 3).map(p => <a className="recent" key={p.id}
            href={["#projects",p.project_id,"actions",p.id].join("/")}><MessageCircle size={15}/>{p.title}<small>{p.minutes} 分钟</small></a>)}
        </section>}
  </div>;

  function renderDate({title,meta,date,href}: Entry) {
    return <a className="due" key={href} href={href}>
      <time dateTime={date} className={date < today ? "attention" : ""}>{stamp(date,now)}</time>
      <span className="task-text"><strong>{title}</strong><small>{meta}</small></span>
      {date < today && <small>已逾期</small>}
    </a>;
  }
}
