import { useCallback, useEffect, useRef, useState } from "react";
import { Check, ChevronDown, ChevronUp, Clock3, RefreshCw, X } from "lucide-react";
import type { AtlasApi } from "../lib/api";
import { noticeNames, scheduleDetail, utcLabel, type Dashboard, type HistoryEvent, type Notice, type Run } from "../lib/autonomy";
import { Dialog } from "../components/Dialog";
import { problem, stamp } from "../lib/display";
import { projectStates } from "../lib/projects";
import { AutonomySettings, ProjectSelect } from "./AutonomySettings";
import "../styles/autonomy.css";

const tabs = { inbox: "提醒", commitments: "承诺", rules: "规则", history: "历史", settings: "设置" };

const actions: Record<string, string> = {
  suggested: "生成提醒", planned: "调整今日计划", closed: "提醒已撤下", snooze: "延后提醒", ack: "已知悉", save: "已保存证据",
  enable: "启用规则", paused: "暂停规则", resumed: "恢复规则", created: "已创建待办", skipped: "跳过创建",
  dismiss: "已忽略", configured: "更新设置", promised: "登记承诺", fulfilled: "已兑现", rescheduled: "承诺改期",
};
const projectName = (data: Dashboard, pid: string | null) => data.projects.find(p => p.project_id === pid)?.name;

// A date-only deadline follows the schedule's calendar, which can differ from this device's day.
function scheduleDate(value: string, offset: number) {
  const now = new Date();
  if (offset === -now.getTimezoneOffset()) return stamp(value, now);
  const day = new Date(now.getTime() + offset * 60000).toISOString().slice(0, 10);
  return stamp(value, new Date(day + "T12:00:00"));
}

function destination(n: Notice) {
  const project = "#projects/" + n.project_id;
  const item = n.payload.id ? "/" + n.payload.id : "";
  switch (n.kind) {
    case "student_quiet": case "student_followup": return "#projects/members/"+n.payload.contact_id+"/"+n.id;
    case "commitment": return "#autonomy/commitments" + item;
    case "source": return "#autonomy/settings/" + n.project_id;
    case "comparison": return project + "/evidence/" + n.payload.evidence_id;
    case "review": return project + "/decisions" + (n.payload.decision_id ? "/" + n.payload.decision_id : "");
    case "deadline": return project + "/milestones" + item;
    case "research": case "opportunity": return project + "/evidence";
    default: return project + "/actions";
  }
}

function Plan({ data }: { data: Dashboard }) {
  const [expanded, setExpanded] = useState(false);
  const scheduled = data.plan.filter(t => !t.deferred);
  const used = scheduled.reduce((sum, t) => sum + t.minutes, 0);
  const budget = data.schedule.minutes;
  const duration = <span className="num">{used} / {budget} 分钟</span>;
  return <aside className="pane pane--deep auto-plan">
    <button type="button" className="btn auto-toggle" aria-controls="plan-list" aria-expanded={expanded}
      onClick={() => setExpanded(!expanded)}>
      今日计划{duration}{expanded ? <ChevronUp size={16}/> : <ChevronDown size={16}/>}
    </button>
    <div id="plan-list">
    <div className="pane-head"><h2>今日计划</h2><a href="#autonomy/settings" onClick={() => setExpanded(false)}>调整日程</a></div>
    <div className="auto-budget">
      <span>已安排 {scheduled.length} 项</span>{duration}
      {budget > 0 && <progress value={used} max={budget} aria-label="已安排时间" aria-valuetext={used + " 分钟"} />}
      <span>{budget ? "剩余 " + Math.max(0, budget - used) + " 分钟" : "今天未分配时间"}</span>
      <span>{data.schedule.compute_available ? "算力可用" : "暂不用算力"}</span>
    </div>
    {data.plan.length === 0 && <div className="state-panel">
      <p>{data.last ? "暂无可安排的待办。" : "检查后会在这里显示计划。"}</p><a href="#projects">查看课题</a>
    </div>}
    {data.plan.map((t, i) => <div className="auto-task" key={t.id}>
      <div className="project-meta"><span>{t.deferred ? "暂缓 · " + t.deferred : "第 " + (i + 1) + " 项"}</span><span>{t.minutes} 分钟</span></div>
      <a href={"#projects/" + t.project_id + "/actions/" + t.id}>{t.title}</a>
      <p>{projectName(data, t.project_id)}</p>
      <details className="project-source"><summary>安排依据</summary><p>{t.reason}</p></details>
    </div>)}
    </div>
  </aside>;
}

function ComparisonSource({api,id,index,page,line}:{api:AtlasApi;id:string;index:number;page:number|null;line:number|null}) {
  const label=page?"第 "+page+" 页原文":"第 "+line+" 行原文";
  const [open,setOpen]=useState(false);
  const [source,setSource]=useState<{url?:string; text?:string; warning?:string}>();
  useEffect(()=>{
    if(!open) return;
    let live=true, url="";
    setSource(undefined);
    api.comparisonSource(id,index).then(async ({blob,match})=>{
      if(blob.type==="image/png"){
        if(live){
          url=URL.createObjectURL(blob);
          setSource({url,warning:match==="full"?"":"标记可能不完整，请核对整页。"});
        }
      } else {
        const text=await blob.text();
        if(live) setSource({text});
      }
    }).catch(()=>{if(live)setSource({warning:"原件暂时无法预览，请打开文件核对。"});});
    return ()=>{live=false;if(url)URL.revokeObjectURL(url);};
  },[api,id,index,open]);
  return <>
    <button type="button" className="citation-link" onClick={()=>setOpen(true)}>{label}</button>
    {open && <Dialog title={label} close={()=>setOpen(false)}>
      {!source && <p role="status">正在读取原件…</p>}
      {source?.warning && <p role="status">{source.warning}</p>}
      {source?.url && <img src={source.url} alt={label}/>}
      {source?.text && <pre className="citation-lines">{source.text.split("\n").map((text,i)=>
        Number.parseInt(text,10)===line ? <mark key={i}>{text}</mark> : <span key={i}>{text}</span>)}</pre>}
    </Dialog>}
  </>;
}

function Reminder({ api, data, item: n, run, current }: { api:AtlasApi; data: Dashboard; item: Notice; run: Run; current?: boolean }) {
  const [note, setNote] = useState("");
  const candidate = n.kind === "candidate";
  const evidence = n.kind === "research" || n.kind === "opportunity";
  const act = (choice: "ack" | "dismiss" | "snooze" | "enable" | "save") =>
    void run({ path: `notices/${n.id}`, body: { choice, note } }, {
      ack: "已处理这条提醒", dismiss: "已忽略这条提醒", snooze: "已延后 1 小时。免打扰期间会顺延至下一次可提醒的检查。",
      enable: "已启用每周待办，可在规则中暂停", save: "已保存为待核对的课题证据",
    }[choice]);
  return <article className="project-row" aria-current={current || undefined}>
    <div className="project-meta">
      <span className={n.priority === 3 ? "auto-urgent" : ""}>{["", "低", "中", "高"][n.priority]}优先级</span>
      <span>{noticeNames[n.kind]}</span>
      <time dateTime={n.created_at}>{stamp(n.created_at)}</time>
      {n.project_id && <a href={destination(n)}>{projectName(data, n.project_id)}</a>}
    </div>
    {n.kind==="comparison" ? <h3><a href={"#media/"+n.payload.asset_id}>{n.payload.filename}</a></h3> : <h3>{n.title}</h3>}
    {n.kind==="review" && n.payload.report_id ? <div className="evidence-pair">
      <div><small>此前决定</small><p>{n.payload.outcome}</p><a href={destination(n)}>查看决定</a></div>
      <div><small>新周报</small><p>{n.payload.quote}</p>
        <a href={"#reports/"+n.payload.report_id+"/"+n.payload.line_id}>核对第 {n.payload.page} 页原文</a></div>
    </div> : n.kind!=="comparison" && <p>{n.reason}</p>}
    {n.kind==="comparison" && <section className="comparison">
      {n.payload.items?.map((item,i)=><article className="entry" key={i}>
        <h3>{item.difference}</h3>
        <div className="evidence-pair">
          <div><a href={["#projects",n.project_id,item.baseline_kind,item.baseline_id].join("/")}>
            {item.baseline_kind==="decisions"?"此前决定":"原有基线"}</a><p>{item.baseline_quote}</p></div>
          <div><ComparisonSource api={api} id={n.id} index={i} page={item.page} line={item.line}/>
            <p>{item.quote}</p></div>
        </div>
        <p><small>适用条件</small> {item.condition}</p>
      </article>)}
    </section>}
    {n.payload.draft && <><p className="prose">{n.payload.draft}</p>
      <a href={destination(n)}>查看成员近况与跟进稿</a></>}
    {n.kind === "opportunity" && n.payload.ref && <p className="project-note">来源 {n.payload.ref} {n.payload.published && stamp(n.payload.published)}</p>}
    {candidate && <p>{n.payload.approval === "required" ? "执行前需另行审批" : "手动处理"}
      {n.payload.prerequisite && " · " + n.payload.prerequisite}</p>}
    {n.kind==="comparison" ? <small>核对后保留原有决定和基线。</small> : n.suggestion && <p className="auto-next">{n.suggestion}</p>}
    <details className="project-source"><summary>添加备注</summary>
      <textarea className="textarea" aria-label="处理备注" maxLength={500} value={note}
        onChange={e => setNote(e.target.value)} placeholder="备注会随下方操作一起保存" />
    </details>
    <div className={candidate || evidence ? "action-row auto-confirm" : "action-row"}>
      {candidate && <button className="btn btn--primary" onClick={() => act("enable")}>确认启用每周待办</button>}
      {evidence && <button className="btn btn--primary" onClick={() => act("save")}>存为待核对证据</button>}
      {!candidate && <button className={evidence ? "btn" : "btn btn--primary"} onClick={() => act("ack")}><Check size={15} />{n.kind==="comparison"?"已核对":"知道了"}</button>}
      <button className="btn" onClick={() => act("snooze")}><Clock3 size={15} />1 小时后提醒</button>
      <button className="btn subtle" onClick={() => act("dismiss")}>忽略</button>
    </div>
  </article>;
}

function Inbox({ api, data, run, selected }: { api:AtlasApi; data: Dashboard; run: Run; selected?: string }) {
  const [filter, setFilter] = useState("");
  const items = data.notices.filter(n => !filter || n.kind === filter)
    .sort((a,b) => Number(b.id === selected) - Number(a.id === selected));
  return <>
    <div className="project-toolbar">
      <h2>待处理 <span className="num">{items.length}</span></h2>
      <select className="select" aria-label="筛选提醒" value={filter} onChange={e => setFilter(e.target.value)}>
        <option value="">全部提醒</option>
        {Object.entries(noticeNames).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select>
    </div>
    {data.notices.length === 200 && <p className="project-note">当前仅显示优先级最高的 200 条提醒，筛选范围为这 200 条。</p>}
    {items.map(item => <Reminder api={api} key={item.id} item={item} data={data} run={run} current={item.id === selected} />)}
    {!items.length && <div className="state-panel">
      {filter ? <><p>暂无此类提醒。</p><button className="btn" onClick={() => setFilter("")}>查看全部提醒</button></> :
        !data.projects.length ? <a href="#projects">创建第一个课题，开始跟踪进展</a> :
          <><p>当前没有待处理提醒。</p><a href="#autonomy/settings">设置晨报时间与观察来源</a></>}
    </div>}
  </>;
}

function Commitments({ data, run, selected }: { data: Dashboard; run: Run; selected?: string }) {
  const [incoming, setIncoming] = useState(false);
  const [personName, setPersonName] = useState("");
  const [selectedContact, setSelectedContact] = useState("");
  const [formError, setFormError] = useState("");
  const matches = data.contacts.filter(c => c.display_name === personName.trim());
  const contactLabel = (c:Dashboard["contacts"][number]) =>
    c.display_name+" · "+(c.addresses[0] || "编号 "+c.contact_id.slice(-6));
  return <>
    {data.projects.length ? <form className="project-row" onSubmit={async e => {
      e.preventDefault();
      const form = e.currentTarget;
      const f = new FormData(form);
      const person = incoming ? String(f.get("person")).trim() : personName.trim();
      const contact = incoming ? data.contacts.find(c=>c.contact_id===person)
        : selectedContact ? matches.find(c=>c.contact_id===selectedContact) : matches.length===1 ? matches[0] : undefined;
      if (incoming && !data.contacts.length) { setFormError("还没有联系人，请先添加成员后再登记对方的承诺。"); return; }
      if (incoming && !contact) {setFormError("请选择作出承诺的成员。");return;}
      if (!incoming && (matches.length>1 || selectedContact) && !contact) { setFormError("有多位同名联系人，请先选择具体成员。"); return; }
      setFormError("");
      if (await run({ path: "commitments", body: { direction: incoming?"incoming":"outgoing",contact_id:contact?.contact_id,title: String(f.get("title")), project_id: String(f.get("project_id")),
        person: contact?.display_name ?? person, due_date: String(f.get("due_date")) } }, "已登记承诺")) { form.reset(); setIncoming(false);setPersonName("");setSelectedContact(""); }
    }}>
      <div className="action-row"><h2>登记承诺</h2>
        <select className="select" aria-label="承诺方向" value={incoming?"incoming":"outgoing"} onChange={e=>{setIncoming(e.target.value==="incoming");setFormError("");setSelectedContact("");setPersonName("");}}>
          <option value="outgoing">我答应对方</option><option value="incoming">对方答应我</option>
        </select>
      </div>
      <div className="auto-fields">
        <ProjectSelect data={data} />
        <label className="field-group"><span className="field-label">{incoming?"谁答应了我":"我答应了谁"}</span>
           {incoming ? data.contacts.length ? <select className="select" name="person" required defaultValue="">
            <option value="">选择成员</option>{data.contacts.map(c=><option key={c.contact_id} value={c.contact_id}>{contactLabel(c)}</option>)}
           </select> : <span className="field-help attention">还没有联系人，<a href="#memory/contacts">先添加成员</a></span> : <><input className="input" list="promise-contacts" name="person" required maxLength={160} value={personName}
             onChange={e=>{setPersonName(e.target.value);setSelectedContact("");setFormError("");}} />
           <datalist id="promise-contacts">{data.contacts.map(c=><option key={c.contact_id} value={c.display_name}/>)}</datalist>
           {matches.length===1 && <small>已关联 {contactLabel(matches[0])}</small>}
           {matches.length>1 && !selectedContact && <small role="status">有同名联系人，请选择具体成员。</small>}
           {matches.length>1 && <select required className="select" aria-label="选择同名联系人" value={selectedContact} onChange={e=>{setSelectedContact(e.target.value);setFormError("");}}>
             <option value="">选择具体联系人</option>{matches.map(c=><option key={c.contact_id} value={c.contact_id}>{contactLabel(c)}</option>)}
           </select>}
           {!matches.length && personName.trim() && <small className="field-help">只记姓名，暂不关联联系人。</small>}
           </>}</label>
        <label className="field-group"><span className="field-label">截止日期</span>
          <input className="input" type="date" name="due_date" required /></label>
      </div>
      <label className="field-group"><span className="field-label">交付内容</span>
        <input className="input" name="title" required maxLength={160} /></label>
       {formError && <p className="field-help attention" role="alert">{formError}</p>}
       <div><button className="btn btn--primary" disabled={incoming && !data.contacts.length}>登记承诺</button></div>
    </form> : <div className="state-panel"><a href="#projects">创建课题后登记承诺</a></div>}
    {[...data.commitments].sort((a,b) => Number(b.id === selected) - Number(a.id === selected))
      .map(c => <article className="project-row" key={c.id} aria-current={c.id === selected || undefined}>
      <div className="project-meta"><span>{c.result ? "已兑现" : "待兑现"}</span>
        {c.due_date ? <time dateTime={c.due_date}>截止日期 {scheduleDate(c.due_date, data.schedule.offset)}</time> : <span>日期待定</span>}
        <a href={"#projects/" + c.project_id}>{projectName(data, c.project_id)}</a></div>
      <h3>{c.direction==="incoming"?c.person+"答应我":"我答应"+c.person} · {c.title}</h3>
      {c.report_id && <a href={["#reports",c.report_id,c.line_id].join("/")}>查看周报原文</a>}
      {c.contact_id && <a href={"#projects/members/"+c.contact_id}>查看会前底稿</a>}
      {!c.result && <details className="project-source" key={c.updated_at}>
        <summary>{c.due_date ? "更改截止日期" : "补充截止日期"}</summary>
        <form className="action-row" onSubmit={e => {
          e.preventDefault();
          const due_date = String(new FormData(e.currentTarget).get("new_date"));
          void run({ path: `commitments/${c.id}`, body: { due_date, updated_at: c.updated_at } }, "已更新截止日期");
        }}>
          <input className="input" name="new_date" type="date" aria-label="新截止日期" required defaultValue={c.due_date} />
          <button className="btn">确认改期</button>
        </form>
      </details>}
      {c.result ? <p>{c.result}</p> : <form className="action-row" onSubmit={e => {
        e.preventDefault();
        const result = String(new FormData(e.currentTarget).get("result"));
        void run({ path: `commitments/${c.id}/fulfill`, body: { result } }, "已记录兑现结果");
      }}>
        <input aria-label="兑现结果" name="result" className="input" placeholder="实际交付内容和结果" required maxLength={2000} />
        <button className="btn">确认兑现</button>
      </form>}
    </article>)}
    {data.projects.length > 0 && !data.commitments.length && <p className="state-panel">还没有登记承诺。</p>}
  </>;
}

function Rules({ api, data, run }: { api:AtlasApi; data: Dashboard; run: Run }) {
  const candidates = data.notices.filter(n => n.kind === "candidate");
  return <>
    {data.rules.map(r => {
      const project = data.projects.find(p => p.project_id === r.project_id);
      return <article key={r.notice_id} className="project-row">
        <div className="project-meta">
          <span>{r.enabled ? "已启用" : "已暂停"}</span>
          {project && project.status !== "active" ? <span>课题{projectStates[project.status]}，暂不创建待办</span> :
            !!r.enabled && <time dateTime={r.next_due}>下次检查 {scheduleDate(r.next_due, data.schedule.offset)}</time>}
          {project && <a href={"#projects/" + r.project_id + "/actions"}>{project.name}</a>}
        </div>
        <h3>{r.title}</h3>
        <p>每 7 天按原条件创建一条待办。已有同名行动未完成时，跳过本次创建。</p>
        <div><button className="btn" onClick={() => void run({ path: `rules/${r.notice_id}`, body: { enabled: !r.enabled } },
          r.enabled ? "规则已暂停" : "规则已恢复，从今天起重新计算 7 天")}>{r.enabled ? "暂停规则" : "恢复规则"}</button></div>
      </article>;
    })}
    {candidates.map(n => <Reminder api={api} key={n.id} item={n} data={data} run={run} />)}
    {!candidates.length && !data.rules.length && <div className="state-panel">
      <p>暂时没有每周重复的待办。</p>
      <a href="#projects">查看课题行动</a>
    </div>}
  </>;
}

function History({ api, data }: { api: AtlasApi; data: Dashboard }) {
  const [events, setEvents] = useState<HistoryEvent[]>([]);
  const [before, setBefore] = useState<number>();
  const [retry, setRetry] = useState(0);
  const [status, setStatus] = useState("loading");
  useEffect(() => {
    let live = true;
    setStatus("loading");
    api.autonomyHistory(before).then(r => {
      if (!live) return;
      setEvents(old => before ? old.concat(r.events) : r.events);
      setStatus(r.events.length === 50 ? "more" : "end");
    }).catch(() => { if (live) setStatus("error"); });
    return () => { live = false; };
  }, [api, before, retry]);
  return <>
    {events.map(e => <article className="project-row" key={e.seq}>
      <div className="project-meta"><time dateTime={e.created_at}>{stamp(e.created_at)}</time>{projectName(data, e.project_id)}
         <span>{e.actor === "worker" ? "自动检查" : "我"}</span></div>
      <h3>{actions[e.action] ?? "记录更新"}{e.title && " · " + e.title}</h3>
      {e.reason && <p>{e.reason}</p>}{e.suggestion && <p>{e.suggestion}</p>}
      {e.detail && e.action !== "suggested" && (e.action === "created" && e.project_id ?
        <a href={"#projects/" + e.project_id + "/actions/" + e.detail}>查看待办</a> :
        ["configured", "planned"].includes(e.action) ?
          <details className="project-source"><summary>查看当时记录</summary>
            <p>{e.action === "configured" ? scheduleDetail(e.detail) : e.detail}</p>
          </details> : <p>{e.detail}</p>)}
    </article>)}
    {status === "more" && <div className="state-panel"><button className="btn" onClick={() => setBefore(events.at(-1)?.seq)}>查看更早记录</button></div>}
    {status === "error" && <div className="state-panel state-panel--error" role="alert">暂时无法读取历史记录。
      <button className="btn" onClick={() => setRetry(retry + 1)}>重试</button></div>}
    {status === "loading" && <div className="state-panel" role="status">正在读取历史记录…</div>}
    {status === "end" && !events.length && <p className="state-panel">建议和你的选择会保存在这里。</p>}
  </>;
}

export default function AutonomyView({ api, page, projectId }: {
  api: AtlasApi; page?: string; projectId?: string;
}) {
  const [data, setData] = useState<Dashboard>();
  const [feedback, setFeedback] = useState<{ text: string; failed?: boolean }>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  const requestId = useRef(0);
  const tab = Object.keys(tabs).find(key => page === key) ?? "inbox";
  const load = useCallback(async () => {
    const id = ++requestId.current;
    try {
      const next = await api.autonomy();
      if (id !== requestId.current) return;
      setData(next);
      setError("");
    } catch (e) {
      if (id === requestId.current) setError(problem(e, "暂时无法读取提醒与计划。"));
    }
  }, [api]);
  useEffect(() => {
    setData(undefined);
    void load();
    const timer = window.setInterval(() => { if (!document.hidden) void load(); }, 60000);
    window.addEventListener("focus", load);
    return () => { requestId.current++; window.clearInterval(timer); window.removeEventListener("focus", load); };
  }, [load]);
  const ready = !!data;
  useEffect(() => {
    setFeedback(undefined);
    if (ready && projectId && (tab === "settings" || tab === "commitments")) {
      const selector = tab === "settings" ? "#auto-project" : ".auto-body article[aria-current]";
      document.querySelector(selector)?.scrollIntoView({ block: "start" });
    }
  }, [tab, projectId, ready]);

  const run: Run = async (command, success) => {
    setBusy(true);
    setFeedback(undefined);
    let saved = false;
    try {
      await api.updateAutonomy(command);
      saved = true;
      if (!command.path.startsWith("notices/") && !command.path.startsWith("rules/") && command.path !== "scan") {
        await api.updateAutonomy({ path: "scan" });
      }
      setFeedback({ text: success });
    } catch (e) {
      const text = saved ? "已保存。提醒与计划尚未重新检查，请稍后点击「立即检查」。" :
        String(e).includes("HTTP 422") ? "请核对必填项、用时和来源设置。" :
          String(e).includes("同名联系人") ? "有同名联系人，请刷新后选择具体成员。" :
          problem(e, "操作未完成，请检查连接并刷新核对。");
      setFeedback({ text, failed: true });
    } finally {
      if (saved) {
        setRevision(r => r + 1);
        await load();
      }
      setBusy(false);
    }
    return saved;
  };

  const retry = <div className="state-panel state-panel--error" role="alert">{error}
    <button className="btn" disabled={busy} onClick={() => void load()}>重新加载</button></div>;
  if (!data) return error ? retry : <div className="state-panel" role="status">正在读取提醒与计划…</div>;
  return <div className="seam-grid seam-grid--wide projects autonomy">
    <Plan data={data} />
    <section className="pane project-detail">
      <header className="project-header">
        <div className="project-row-head"><h1>提醒与计划</h1>
          <button className="btn" disabled={busy} onClick={() => void run({ path: "scan" }, "检查完成")}>
            <RefreshCw size={15} />{busy ? "处理中…" : "立即检查"}</button>
        </div>
        <div className="project-meta">
          <span>{data.last ? "上次检查 " + stamp(data.last.finished) : "尚未检查"}</span>
          {data.schedule.offset !== -new Date().getTimezoneOffset() && <span>日程时区 {utcLabel(data.schedule.offset)}</span>}
          {data.quiet && <span>免打扰至 {data.schedule.quiet_end}，新提醒延后送达</span>}
        </div>
      </header>
      <nav className="project-tabs" aria-label="提醒与计划">
        {Object.entries(tabs).map(([key, label]) => <a href={"#autonomy/" + key} key={key}
          aria-current={tab === key ? "page" : undefined}>{label}</a>)}
      </nav>
      {error && retry}
      {feedback && <div className="auto-feedback" role={feedback.failed ? "alert" : "status"}>
        <span>{feedback.text}</span>
        {feedback.failed && <button className="btn" disabled={busy}
          onClick={() => { setFeedback(undefined); void load(); }}>刷新</button>}
        <button className="btn icon" aria-label="关闭提示" onClick={() => setFeedback(undefined)}><X size={16}/></button>
      </div>}
      <fieldset disabled={busy} className="auto-body" aria-busy={busy}>
        {tab === "inbox" && <Inbox api={api} key={projectId} data={data} run={run} selected={projectId} />}
        {tab === "commitments" && <Commitments data={data} run={run} selected={projectId} />}
        {tab === "rules" && <Rules api={api} data={data} run={run} />}
        {tab === "history" && <History key={revision} data={data} api={api} />}
        {tab === "settings" && <AutonomySettings data={data} projectId={projectId} run={run} />}
      </fieldset>
    </section>
  </div>;
}
