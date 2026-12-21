import { useEffect, useState } from "react";
import { ArrowLeft, Clock3, MessageCircle } from "lucide-react";
import { PrepareMail } from "../components/PrepareMail";
import type { AtlasApi } from "../lib/api";
import { changeText, problem, stamp } from "../lib/display";
import { projectStates } from "../lib/projects";
import { kinds } from "../lib/reports";
import type { PersonBrief } from "../lib/types";
import type { WorkspaceData } from "../lib/useWorkspace";
import "../styles/member.css";

type Props = { api:AtlasApi; id:string; itemId?:string; workspace:WorkspaceData; openChat:(text:string,pid:string)=>void };

export function MemberBrief({api,id,itemId,workspace,openChat}:Props) {
  const [brief,setBrief] = useState<PersonBrief>();
  const [error,setError] = useState("");
  const [retry,setRetry] = useState(0);
  const [acting,setActing] = useState(false);
  const [membershipError,setMembershipError] = useState("");
  const [feedback,setFeedback] = useState("");
  useEffect(()=>{
    let live=true;
    api.personBrief(id).then(data=>{if(live){setBrief(data);setError("");}})
      .catch(e=>{if(live)setError(problem(e,"暂时无法读取成员记录。"));});
    return ()=>{live=false;};
  },[api,id,retry,workspace.revision]);
  const back = <a className="member-back" href="#projects/members"><ArrowLeft size={15}/>全部成员</a>;
  if (error) return <div className="stack">{back}<div role="alert">{error} <button className="btn" onClick={()=>setRetry(x=>x+1)}>重试</button></div></div>;
  if (!brief) return <div role="status" className="state-panel">正在整理会前底稿…</div>;
  const {contact, questions, proposal, blockers, projects, commitments, reports, entries, activities} = brief;
  const open = commitments.filter(c=>!c.result);
  const last = brief.last_activity_at;
  const recent = entries.filter(e=>e.decision==="confirmed" && e.report_id===reports.find(r=>entries.some(x=>x.report_id===r.id && x.decision==="confirmed"))?.id);
  const available = workspace.projects.filter(p=>p.status==="active" &&
    !projects.some(a=>a.project_id===p.project_id && (a.joined_at || a.owned)));
  async function participate(pid:string, add:boolean) {
    if (!pid || acting) return;
    setActing(true); setMembershipError("");
    try { await api.setMembership(id,pid,add); await workspace.refresh(); }
    catch(e) { setMembershipError(problem(e,"关联未更新，请重试。")); }
    finally { setActing(false); }
  }
  const chat = (pid:string) => {
    const lines = questions.filter(q=>q.project_id===pid).map(q=>q.text+"\n依据："+q.quote);
    openChat(["准备和"+contact.display_name+"的下次讨论。", ...lines, "请帮我梳理需要当面核实的问题。"].join("\n"),pid);
  };
  async function choose(choice:"snooze"|"dismiss") {
    if (!proposal?.notice_id || acting) return;
    setActing(true);setFeedback("");
    try {
      await api.updateAutonomy({path:"notices/"+proposal.notice_id as `notices/${string}`,body:{choice}});
      setFeedback(choice==="dismiss"?"已忽略这次跟进。":"已推迟一小时。");
      await workspace.refresh();
    } catch(e) {setFeedback(problem(e,"提醒已变化，请重新查看。"));}
    finally {setActing(false);}
  }
  return <section className="brief">
    <div className="action-row spread">{back}<a href="#memory/contacts">管理联系人</a></div>
    <header className="brief-header">
      <div><small>会前底稿 · 近 14 天</small><h1>{contact.display_name}</h1>
        <p className="quiet">{last ? "最近记录在"+stamp(last) : "尚无活动记录"}{contact.addresses[0] && " · "+contact.addresses[0]}</p></div>
      <div className="action-row">
        <PrepareMail api={api} label="写邮件" contact={contact} subject="近期进展" body={contact.display_name+"，你好。\n\n"}/>
        {projects.filter(p=>p.status==="active").length===1 && <button className="btn" onClick={()=>chat(projects.find(p=>p.status==="active")!.project_id)}>
          <MessageCircle size={15}/>发起讨论</button>}
      </div>
    </header>
    {itemId && proposal?.notice_id!==itemId && !feedback && <p role="status">这条提醒已变化，下面是当前记录。</p>}
    {feedback && <p role="status">{feedback}</p>}
    <div className="brief-columns">
      <div>
        {proposal?.draft && <section className="brief-letter">
          <div className="action-row spread"><h2>跟进草稿</h2><a href={proposal.source.href}>核对出处</a></div>
          <p className="quiet">{proposal.reason}</p>
          <p className="prose">{proposal.draft}</p>
          <div className="action-row">
            <PrepareMail key={proposal.notice_id || proposal.draft} api={api} label="采用或修改" contact={contact} subject={proposal.subject}
              body={proposal.draft} noticeId={proposal.notice_id} disabled={acting}/>
            {proposal.notice_id && <><button className="btn subtle" disabled={acting} onClick={()=>void choose("snooze")}><Clock3 size={15}/>一小时后</button>
              <button className="btn subtle" disabled={acting} onClick={()=>void choose("dismiss")}>忽略</button></>}
          </div>
        </section>}
        <section><h2>见面时可以问</h2>
          {!questions.length && <p className="quiet">暂时没有需要追问的记录。</p>}
          {questions.map(q=><article className="brief-question" key={q.id}>
            <p>{q.text}</p><blockquote>{q.quote}</blockquote>
            <div className="action-row"><a href={q.href}>{q.page?"第 "+q.page+" 页原文":"查看记录"}</a>
              <button className="btn subtle" onClick={()=>chat(q.project_id)}>带入课题讨论</button></div>
          </article>)}
        </section>
        <section><h2>还卡在哪里</h2>
          {!blockers.length && <p className="quiet">没有记录在案的卡点。</p>}
          {blockers.map(b=><article className="entry" key={b.id}>
            <a href={"#projects/"+b.project_id+"/actions/"+b.id}>{b.prerequisite || b.title}</a>
            <div className="action-row"><small>{b.project_name}</small>
              {b.report_id && <a href={"#reports/"+b.report_id+"/"+b.line_id}>第 {b.page} 页原文</a>}</div>
          </article>)}
        </section>
        <section><div className="action-row spread"><h2>待兑现的承诺</h2><a href="#autonomy/commitments">登记承诺</a></div>
          {!open.length && <p className="quiet">暂时没有未兑现的承诺。</p>}
          {open.map(c=><article key={c.id} className="entry">
            <div className="action-row"><small>{c.direction==="incoming"?"对方答应我":"我答应对方"} · {c.project_name}</small>
              <span className={c.overdue?"attention":"quiet"}>{c.due_date?(c.overdue?"已逾期 · ":"到期 ")+c.due_date:"日期待定"}</span></div>
            <a href={"#autonomy/commitments/"+c.id}>{c.title}</a>
            {c.update && <a href={c.update.href}>{c.update.possible_delivery ? "可能已交，核对材料" : "查看相关进展"} · {c.update.label} · {stamp(c.update.at)}</a>}
            {c.report_id && <a href={"#reports/"+c.report_id+"/"+c.line_id}>回到周报原文</a>}
          </article>)}
          {commitments.length>open.length && <details><summary>已兑现 {commitments.length-open.length} 项</summary>
            {commitments.filter(c=>c.result).map(c=><a className="topic" key={c.id} href={"#autonomy/commitments/"+c.id}>{c.title} · {c.result}</a>)}</details>}
        </section>
      </div>
      <aside>
        <section><h2>关联课题</h2>
          {!projects.length && <p className="quiet">还没有关联课题。</p>}
          {projects.map(p=><article className="entry" key={p.project_id}>
            <a href={"#projects/"+p.project_id}>{p.name}</a>
            <small>{projectStates[p.status]} · {changeText(p.latest || "") || p.goal}</small>
            <div className="action-row">
              {p.joined_at && <button className="btn subtle" disabled={acting} onClick={()=>void participate(p.project_id,false)}>移除参与关系</button>}
              <button className="btn subtle" onClick={()=>chat(p.project_id)}><MessageCircle size={15}/>发起课题讨论</button></div>
          </article>)}
          {available.length>0 && <details><summary>关联参与的课题</summary>
            <form className="stack" onSubmit={e=>{e.preventDefault();void participate(String(new FormData(e.currentTarget).get("project")),true);}}>
              <select className="select" aria-label="参与的课题" name="project" required defaultValue="">
                <option value="">选择进行中的课题</option>
                {available.map(p=><option value={p.project_id} key={p.project_id}>{p.name}</option>)}
              </select>
              <small>保留原负责人。移除参与关系后，已有周报和承诺仍可查阅。</small>
              <button className="btn" disabled={acting}>关联课题</button>
            </form></details>}
          {membershipError && <p role="alert">{membershipError}</p>}
        </section>
        <section><h2>最近周报</h2>
          {!reports.length && <p className="quiet">还没有收到周报。</p>}
          {reports.filter(r=>r.state==="pending").map(r=><a className="topic" key={r.id} href={"#reports/"+r.id}>待核对 · {r.filename}</a>)}
          {recent.slice(0,5).map(e=><a className="entry" key={e.id} href={"#reports/"+e.report_id+"/"+e.id}>
            <small>{kinds[e.kind]} · {e.project_name} · 第 {e.page} 页</small>{e.summary}</a>)}
          {!!reports.length && <details><summary>查看全部 {reports.length} 份周报</summary>
            {reports.map(r=><a key={r.id} className="topic" href={"#reports/"+r.id}>{stamp(r.created_at)} · {r.filename}</a>)}</details>}
        </section>
        <section><h2>近 14 天的往来与记录</h2>
          {!activities.length && <p className="quiet">近期没有新的记录。</p>}
          {activities.map((a,i)=><a key={i} className="entry" href={a.href}>
            <small>{a.kind} · {stamp(a.at)}</small>{a.label}</a>)}
        </section>
      </aside>
    </div>
  </section>;
}
