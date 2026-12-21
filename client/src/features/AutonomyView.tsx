import { useCallback, useEffect, useRef, useState } from "react";
import { Check, Clock3, RefreshCw } from "lucide-react";
import type { AtlasApi } from "../lib/api";
import { noticeNames, type Dashboard, type HistoryEvent, type Notice, type Run } from "../lib/autonomy";
import { AutonomySettings, ProjectSelect } from "./AutonomySettings";
import "../styles/autonomy.css";

const tabs = { inbox: "提醒", commitments: "承诺", rules: "规则", history: "历史", settings: "设置" };
const stamp = (t: string) => new Date(t).toLocaleString("zh-CN", { dateStyle: "short", timeStyle: "short" });
const actions: Record<string, string> = {
  suggested: "生成提醒", planned: "调整计划", closed: "条件变化", snooze: "稍后提醒", ack: "已知悉", save: "保存证据",
  enable: "启用规则", paused: "暂停规则", resumed: "恢复规则", created: "已建待办", skipped: "跳过创建",
  dismiss: "已忽略", configured: "更新设置", promised: "登记承诺", fulfilled: "已兑现", rescheduled: "承诺改期",
};
const projectName = (data: Dashboard, pid: string | null) => data.projects.find(p => p.project_id === pid)?.name;
const destination = (n: Notice) => n.kind === "commitment" ? "#autonomy/commitments" :
  n.kind === "source" ? "#autonomy/settings/" + n.project_id :
    "#projects/" + n.project_id + "/" + (n.kind === "review" ? "decisions" : n.kind === "deadline" ? "milestones" :
      n.kind === "research" || n.kind === "opportunity" ? "evidence" : "actions");

function Plan({ data }: { data: Dashboard }) {
  const [expanded, setExpanded] = useState(false);
  const used = data.plan.reduce((sum, t) => sum + (t.deferred ? 0 : t.minutes), 0);
  return <aside className="pane pane--deep auto-plan">
    <button type="button" className="auto-toggle" aria-controls="plan-list" aria-expanded={expanded}
      onClick={() => setExpanded(!expanded)}>
      今日计划　{used} / {data.schedule.minutes} 分钟<span>{expanded ? "收起" : "展开"}</span>
    </button>
    <div id="plan-list">
    <div className="pane-head"><h2>今日计划</h2><a href="#autonomy/settings">调整资源</a></div>
    <div className="auto-budget">
      <span className="measured">{used} / {data.schedule.minutes} 分钟</span>
      <span>{data.schedule.compute_available ? "算力可用" : "算力暂停"}</span>
      <progress value={used} max={data.schedule.minutes || 1} aria-label="已分配时间" />
    </div>
    {data.plan.length === 0 && <div className="state-panel">
      <p>暂无可安排的行动。</p><a href="#projects">去项目安排下一步</a>
    </div>}
    {data.plan.map((t, i) => <div className="auto-task" key={t.id}>
      <div className="project-meta"><span>{t.deferred || "第 " + (i + 1) + " 项"}</span><span>{t.minutes} 分钟</span></div>
      <a href={"#projects/" + t.project_id + "/actions"}>{t.title}</a>
      <p>{projectName(data, t.project_id)}</p>
      <details className="project-source"><summary>安排依据</summary><p>{t.reason}</p></details>
    </div>)}
    </div>
  </aside>;
}

function Reminder({ data, item: n, run }: { data: Dashboard; item: Notice; run: Run }) {
  const [note, setNote] = useState("");
  const candidate = n.kind === "candidate";
  const evidence = n.kind === "research" || n.kind === "opportunity";
  const act = (choice: "ack" | "dismiss" | "snooze" | "enable" | "save") =>
    void run({ path: `notices/${n.id}`, body: { choice, note } }, {
      ack: "已记录反馈", dismiss: "已忽略这条提醒", snooze: "一小时后在免打扰时段外提醒",
      enable: "已启用每周待办，可在规则中暂停", save: "已保存为待核对的项目证据",
    }[choice]);
  return <article className="project-row">
    <div className="project-meta">
      <span className={n.priority === 3 ? "auto-urgent" : ""}>{["", "低", "中", "高"][n.priority]}优先级</span>
      <span>{noticeNames[n.kind]}</span>
      <time dateTime={n.created_at}>{stamp(n.created_at)}</time>
      {n.project_id && <a href={destination(n)}>{projectName(data, n.project_id)} ↗</a>}
    </div>
    <h3>{n.title}</h3>
    <p>{n.reason}</p>
    {n.kind === "opportunity" && n.payload.ref && <p className="project-note">来源　{n.payload.ref}　{n.payload.published}</p>}
    {candidate && <p>执行要求　{n.payload.approval === "required" ? "需要审批" : "人工处理"}
      {n.payload.prerequisite && " · " + n.payload.prerequisite}</p>}
    <p className="auto-next">{n.suggestion}</p>
    <details className="project-source"><summary>添加反馈说明</summary>
      <input className="input" aria-label="反馈说明" maxLength={500} value={note}
        onChange={e => setNote(e.target.value)} placeholder="随下方选择一起保存" />
    </details>
    <div className="action-row">
      {candidate && <button className="btn btn--primary" onClick={() => act("enable")}>确认启用每周待办</button>}
      {evidence && <button className="btn" onClick={() => act("save")}>存为待核对证据</button>}
      {!candidate && <button className="btn" onClick={() => act("ack")}><Check size={15} />知道了</button>}
      <button className="btn" onClick={() => act("snooze")}><Clock3 size={15} />稍后 1 小时</button>
      <button className="btn" onClick={() => act("dismiss")}>忽略</button>
    </div>
  </article>;
}

function Inbox({ data, run }: { data: Dashboard; run: Run }) {
  const [filter, setFilter] = useState("");
  const items = data.notices.filter(n => !filter || n.kind === filter);
  return <>
    <div className="project-toolbar">
      <h2>待处理 {items.length}</h2>
      <select className="select" aria-label="筛选提醒" value={filter} onChange={e => setFilter(e.target.value)}>
        <option value="">全部提醒</option>
        {Object.entries(noticeNames).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select>
    </div>
    {items.map(item => <Reminder key={item.id} item={item} data={data} run={run} />)}
    {!items.length && <div className="state-panel">
      {filter ? <button className="btn" onClick={() => setFilter("")}>暂无匹配项，查看全部提醒</button> :
        !data.projects.length ? <a href="#projects">创建第一个项目，开始跟踪进展</a> :
          <><p>当前没有待处理提醒。</p><a href="#autonomy/settings">设置晨报时间与观察来源</a></>}
    </div>}
  </>;
}

function Commitments({ data, run }: { data: Dashboard; run: Run }) {
  return <>
    {data.projects.length ? <form className="project-row" onSubmit={async e => {
      e.preventDefault();
      const form = e.currentTarget;
      const f = new FormData(form);
      if (await run({ path: "commitments", body: { title: String(f.get("title")), project_id: String(f.get("project_id")),
        person: String(f.get("person")), due_date: String(f.get("due_date")) } }, "已登记承诺")) form.reset();
    }}>
      <h2>登记承诺</h2>
      <div className="auto-fields">
        <ProjectSelect data={data} />
        <label className="field-group"><span className="field-label">向谁承诺</span>
          <input className="input" name="person" required maxLength={160} /></label>
        <label className="field-group"><span className="field-label">截止日期</span>
          <input className="input" type="date" name="due_date" required /></label>
      </div>
      <label className="field-group"><span className="field-label">交付内容</span>
        <input className="input" name="title" required maxLength={160} /></label>
      <div><button className="btn btn--primary">登记承诺</button></div>
    </form> : <div className="state-panel"><a href="#projects">创建项目后登记承诺</a></div>}
    {data.commitments.map(c => <article className="project-row" key={c.id}>
      <div className="project-meta"><span>{c.result ? "已兑现" : "待兑现"}</span><span>{c.due_date}</span>
        <a href={"#projects/" + c.project_id}>{projectName(data, c.project_id)}</a></div>
      <h3>{c.person} · {c.title}</h3>
      {!c.result && <details className="project-source" key={c.updated_at}>
        <summary>更改截止日期</summary>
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
        <input aria-label="兑现结果" name="result" className="input" placeholder="实际交付与验收结果" required maxLength={2000} />
        <button className="btn">确认兑现</button>
      </form>}
    </article>)}
    {data.commitments.length === 0 && <p className="state-panel">登记后会在到期前三天、当天及逾期时提醒。</p>}
  </>;
}

function Rules({ data, run }: { data: Dashboard; run: Run }) {
  const candidates = data.notices.filter(n => n.kind === "candidate");
  return <>
    {data.rules.map(r => <article key={r.notice_id} className="project-row">
      <h3>{r.title}</h3>
      <div className="project-meta">{projectName(data, r.project_id)} · {r.enabled ? "下次检查 " + r.next_due : "已暂停"}</div>
      <p>每 7 天创建同条件待办，已有同名未完成行动时跳过。</p>
      <div><button className="btn" onClick={() => void run({ path: `rules/${r.notice_id}`, body: { enabled: !r.enabled } },
        r.enabled ? "规则已暂停" : "规则已恢复，七天后检查")}>{r.enabled ? "暂停规则" : "恢复规则"}</button></div>
    </article>)}
    {candidates.map(n => <Reminder key={n.id} item={n} data={data} run={run} />)}
    {!candidates.length && !data.rules.length && <div className="state-panel">
      <p>同一项目内，标题、前置要求、审批与验收条件相同的行动完成三次后，Atlas 会建议每周创建待办。</p>
      <a href="#projects">查看项目行动</a>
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
      <div className="project-meta"><time>{stamp(e.created_at)}</time>{projectName(data, e.project_id)}
        <span>{e.actor === "worker" ? "后台检查" : e.actor === "dev-client" ? "本机" : e.actor}</span></div>
      <h3>{actions[e.action] ?? e.action}{e.title && " · " + e.title}</h3>
      {e.reason && <p>{e.reason}</p>}{e.suggestion && <p>{e.suggestion}</p>}
      {e.detail && e.action !== "suggested" && (["configured", "planned"].includes(e.action) ?
        <details className="project-source"><summary>查看当时记录</summary><p>{e.detail}</p></details> : <p>{e.detail}</p>)}
    </article>)}
    {status === "more" && <button className="btn" onClick={() => setBefore(events.at(-1)?.seq)}>查看更早记录</button>}
    {status === "error" && <button className="btn" onClick={() => setRetry(retry + 1)}>读取历史失败，重试</button>}
    {status === "loading" && <div className="state-panel project-loading" role="status">正在加载历史…<span /></div>}
    {status === "end" && !events.length && <p className="state-panel">建议和你的选择会保存在这里。</p>}
  </>;
}

export default function AutonomyView({ api, page, projectId, onCount }: {
  api: AtlasApi; page?: string; projectId?: string; onCount: (count: number) => void;
}) {
  const [data, setData] = useState<Dashboard>();
  const [feedback, setFeedback] = useState("");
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
      onCount(next.quiet ? 0 : next.notices.length);
      setError("");
    } catch {
      if (id === requestId.current) setError("读取主动工作区失败，请检查连接后重试。");
    }
  }, [api, onCount]);
  useEffect(() => {
    setData(undefined);
    void load();
    const timer = window.setInterval(() => { if (!document.hidden) void load(); }, 60000);
    window.addEventListener("focus", load);
    return () => { requestId.current++; window.clearInterval(timer); window.removeEventListener("focus", load); };
  }, [load]);
  useEffect(() => { setFeedback(""); }, [tab]);

  const run: Run = async (command, success) => {
    setBusy(true);
    setError("");
    setFeedback("");
    let saved = false;
    try {
      await api.updateAutonomy(command);
      saved = true;
      if (!command.path.startsWith("notices/") && !command.path.startsWith("rules/") && command.path !== "scan") {
        await api.updateAutonomy({ path: "scan" });
      }
      setFeedback(success);
      setRevision(r => r + 1);
      await load();
    } catch (e) {
      setError(saved ? "记录已保存，检查未完成。请稍后重新检查。" : String(e).includes("409") ?
        "记录已变化，请刷新后再试。" : String(e).includes("422") ?
          "请核对必填项、估时和来源设置。" : "操作未完成，请检查连接并刷新核对。");
    } finally {
      setBusy(false);
    }
    return saved;
  };

  const retry = <div className="state-panel state-panel--error" role="alert">{error}
    <button className="btn" onClick={() => void load()}>重新加载</button></div>;
  if (!data) return error ? retry : <div className="state-panel project-loading" role="status">正在读取提醒…<span /><span /></div>;
  return <div className="seam-grid seam-grid--wide projects autonomy">
    <Plan data={data} />
    <section className="pane project-detail">
      <header className="project-header">
        <div className="project-row-head"><h1>主动推进</h1>
          <button className="btn" disabled={busy} onClick={() => void run({ path: "scan" }, "检查完成")}>
            <RefreshCw size={15} />{busy ? "处理中…" : "立即检查"}</button>
        </div>
        <div className="project-meta">
          <span>{data.last ? "上次检查 " + stamp(data.last.finished) : "等待首次检查，请启动 Worker 或点击立即检查"}</span>
          {data.quiet && <span>免打扰至 {data.schedule.quiet_end}，新提醒延后送达</span>}
        </div>
      </header>
      <nav className="project-tabs" aria-label="主动推进">
        {Object.entries(tabs).map(([key, label]) => <a href={"#autonomy/" + key} key={key}
          aria-current={tab === key ? "page" : undefined}>{label}</a>)}
      </nav>
      {error && retry}
      {feedback && <p className="auto-feedback" role="status">{feedback}</p>}
      <fieldset disabled={busy} className="auto-body" aria-busy={busy}>
        {tab === "inbox" && <Inbox data={data} run={run} />}
        {tab === "commitments" && <Commitments data={data} run={run} />}
        {tab === "rules" && <Rules data={data} run={run} />}
        {tab === "history" && <History key={revision} data={data} api={api} />}
        {tab === "settings" && <AutonomySettings data={data} projectId={projectId} run={run} />}
      </fieldset>
    </section>
  </div>;
}
