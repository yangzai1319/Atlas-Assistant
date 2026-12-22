import { useState } from "react";
import { BookOpen, Check, History, PencilLine, RotateCcw, Search, Undo2, X } from "lucide-react";
import { Dialog } from "../components/Dialog";
import { message, type DemoState, type MemoryItem, type Mutate } from "../lib/demo";
import "../styles/demo-memory.css";

type Props = { data: DemoState; mutate: Mutate; projectId: string };
type Preference = DemoState["preferences"];
type Version = Pick<MemoryItem, "revision" | "status" | "body"> & { changed_at: string };
type Source = { title: string; body: string };
type Tab = "pending" | "current" | "past" | "preferences";
type Action = "approve" | "correct" | "withdraw" | "dismiss" | "restore";
type Panel =
  | { mode: "source" | "history"; item: MemoryItem; source?: Source; versions?: Version[]; failure?: string }
  | { mode: "edit"; item: MemoryItem; action: Action; text: string; from?: number }
  | { mode: "preferences"; previous: Preference; version: number };

const kinds = { fact: "研究进展", feedback: "教师指导", preference: "回答方式建议", suggestion: "课题建议" };
const statuses = { pending: "待审核", current: "当前有效", approved: "已发布", dismissed: "已忽略", withdrawn: "已撤回" };
const actions = { approve: "审核建议", correct: "纠错", withdraw: "撤回", dismiss: "忽略", restore: "恢复" };
const styles = {
  adaptive: "根据问题选择", brief: "先给结论和简要依据",
  explain: "分步讲解并举例", actions: "列出行动和完成条件",
};
const sourceName = (item: MemoryItem) => ({report: "周报", reply: "教师答复", practice: "课题回报"})[item.source_type];
const dateFormat = new Intl.DateTimeFormat("zh-CN", {
  year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
});

function dateLabel(value: string) {
  // Preference history uses SQLite UTC dates. Learning records include their offset.
  const date = new Date(value.includes("T") ? value : value.replace(" ", "T") + "Z");
  return Number.isNaN(date.valueOf()) ? "" : dateFormat.format(date);
}

function PreferenceText({ value }: { value: Preference }) {
  return <div className="learning-pref">
    <strong>{styles[value.style]}</strong>
    <small>交付前复核证据 · {value.review ? "已开启" : "已关闭"}</small>
  </div>;
}

export default function DemoMemory({ data, mutate, projectId }: Props) {
  const teacher = data.me.role === "teacher";
  const items = data.memory.items.filter(item =>
    (!projectId || item.project_id === projectId) &&
    (teacher || (data.me.role === "student" && item.owner_id === data.me.id && item.status === "current" &&
      (item.kind === "fact" || item.kind === "feedback"))));
  const pending = items.filter(item => item.status === "pending");
  const current = items.filter(item => item.status === "current");
  const past = items.filter(item => item.status !== "pending" && item.status !== "current");
  const [tab, setTab] = useState<Tab>(() =>
    pending.length ? "pending" : !current.length && past.length ? "past" : "current",
  );
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState("");
  const [panel, setPanel] = useState<Panel>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const project = (item: MemoryItem) => data.projects.find(p => p.id === item.project_id)?.name || "所属课题";
  const owner = (item: MemoryItem) => item.owner_name || (item.owner_id === data.me.id ? data.me.name : "课题成员");
  const tabs: [Tab, string, number?][] = [];
  if (teacher) tabs.push(["pending", "待审核", pending.length]);
  tabs.push(["current", teacher ? "当前进展与指导" : "我的进展与指导", current.length]);
  if (teacher) tabs.push(["past", "处理历史", past.length]);
  tabs.push(["preferences", "个人回答偏好"]);
  const group = tab === "pending" ? pending : tab === "past" ? past : current;
  const filters = tab === "past" ? ["approved", "dismissed", "withdrawn"] as const
    : tab === "pending" ? ["suggestion", "preference"] as const : ["fact", "feedback"] as const;
  const labels = { ...statuses, ...kinds };
  const term = query.trim().toLocaleLowerCase();
  const results = group.filter(item => (!filter || filter === (tab === "past" ? item.status : item.kind)) &&
    [owner(item), project(item), item.title, item.body, sourceName(item), kinds[item.kind]]
      .some(value => value.toLocaleLowerCase().includes(term)));
  const previous = data.memory.preferences.filter(p => p.version < data.preferences.version);

  function open(next?: Panel) {
    setError("");
    setNotice("");
    setPanel(next);
  }

  function edit(item: MemoryItem, action: Action, version?: Version) {
    open({ mode: "edit", item, action, text: version?.body ?? item.body, from: version?.revision });
  }

  async function read(item: MemoryItem, mode: "history" | "source") {
    const request = { mode, item };
    open(request);
    try {
      const result = await mutate("memory/" + item.id + "/" + mode, {});
      setPanel(active => active !== request ? active : mode === "history"
        ? { ...request, versions: result as Version[] }
        : { ...request, source: result as Source });
    } catch (reason) {
      setPanel(active => active === request ? { ...request, failure: message(reason) } : active);
    }
  }

  const changed = panel && (panel.mode === "preferences"
    ? panel.version !== data.preferences.version
    : !items.some(item => item.id === panel.item.id && item.revision === panel.item.revision));

  async function save() {
    if (busy || changed || !panel) return;
    setBusy(true);
    setError("");
    try {
      if (panel.mode === "preferences") {
        const { style, review } = panel.previous;
        await mutate("preferences", { style, review, version: panel.version });
        setNotice("已将第 " + panel.previous.version + " 版偏好保存为我的新设置。");
      } else if (panel.mode === "edit" && teacher) {
        const { action, item, text } = panel;
        await mutate("memory/" + item.id, {
          action, revision: item.revision,
          ...(action === "approve" || action === "correct" ? { text: text.trim() } : {}),
        });
        setNotice({
          approve: "已发布到「" + project(item) + "」的课题规则。",
          dismiss: "已忽略，可在处理历史中恢复。", withdraw: "已撤回，可在处理历史中恢复。",
          correct: "纠错已保存，可在版本历史中查看。",
          restore: item.status === "dismissed" ? "已放回待审核列表。" : "已恢复为当前有效记录。",
        }[action]);
      }
      setPanel(undefined);
    } catch (reason) {
      setError(message(reason));
    } finally {
      setBusy(false);
    }
  }

  const editing = panel?.mode === "edit" && (panel.action === "approve" || panel.action === "correct");
  const title = !panel ? "" : panel.mode === "preferences" ? "恢复个人回答偏好"
    : panel.mode === "edit" ? actions[panel.action]
    : panel.mode === "history" ? "版本历史" : "来源原文";
  const showMeta = (item: MemoryItem) => (
    <div className="learning-meta">
      <span>{owner(item)}</span><span>{sourceName(item)}</span><span>{project(item)}</span>
    </div>
  );

  return (
    <section className="demo-learning">
      <header className="demo-heading"><h1>持续学习</h1></header>
      <div className="learning-tabs" role="group" aria-label="学习记录分类">
        {tabs.map(([value, label, count]) => (
          <button key={value} className="btn subtle" aria-pressed={tab === value}
            onClick={() => { setTab(value); setQuery(""); setFilter(""); setNotice(""); }}>
            {label}{count !== undefined && <span>{count}</span>}
          </button>
        ))}
      </div>
      {notice && <p role="status" className="learning-notice">{notice}</p>}
      {tab === "preferences" ? (
        <section className="learning-preferences">
          <div className="learning-active">
            <h2>当前回答偏好 <small>{data.preferences.version ? "第 " + data.preferences.version + " 版" : "默认设置"}</small></h2>
            <PreferenceText value={data.preferences} />
            <small>适用于我的所有课题，随账号同步。</small>
          </div>
          <h2>偏好历史</h2>
          {!previous.length && <p className="learning-empty">调整助手偏好后，可以在这里恢复以前的设置。</p>}
          {previous.map(value => (
            <article key={value.version} className="learning-pref-row">
              <div>
                <small>第 {value.version} 版 · {dateLabel(value.created_at)}</small>
                <PreferenceText value={value} />
              </div>
              <button className="btn" onClick={() => open({ mode: "preferences", previous: value, version: data.preferences.version })}>
                <RotateCcw size={15} />恢复此版
              </button>
            </article>
          ))}
        </section>
      ) : (
        <>
          <div className="learning-tools">
            <label className="learning-search">
              <Search aria-hidden="true" size={16} />
              <input className="input" type="search" aria-label="搜索学习记录" value={query}
                onChange={event => setQuery(event.target.value)}
                placeholder={teacher ? "搜索姓名、课题或内容" : "搜索课题或内容"} />
            </label>
            <select className="select" aria-label="筛选记录" value={filter} onChange={event => setFilter(event.target.value)}>
              <option value="">{tab === "past" ? "全部状态" : "全部类型"}</option>
              {filters.map(value => <option key={value} value={value}>{labels[value]}</option>)}
            </select>
          </div>
          {!results.length && <div className="learning-empty">
            {term || filter ? <>没有匹配的记录。<button className="btn subtle" onClick={() => { setQuery(""); setFilter(""); }}>清除筛选</button></>
              : tab === "pending" ? "当前没有待审核的建议。"
              : tab === "past" ? "已发布、已忽略和已撤回的记录会显示在这里。"
              : "这里会显示已通过的周报进展和教师给出的指导。"}
          </div>}
          {results.map(item => (
            <article key={item.id} className="learning-entry">
              <div className="learning-line">
                <span className="learning-kind">{kinds[item.kind]}</span>
                {tab === "past" && <strong>{statuses[item.status]}</strong>}
                {showMeta(item)}
                <time dateTime={item.updated_at}>{dateLabel(item.updated_at)}</time>
              </div>
              <h2>{item.title}</h2>
              <p className="learning-body">{item.body}</p>
              {teacher && (
                <div className="learning-controls">
                  <button className="btn subtle" onClick={() => void read(item, "source")}><BookOpen size={15} />查看原文</button>
                  <button className="btn subtle" onClick={() => void read(item, "history")}><History size={15} />版本历史</button>
                  <div className="learning-decisions">
                    {item.status === "pending" ? <>
                      <button className="btn subtle" onClick={() => edit(item, "dismiss")}><X size={15} />忽略</button>
                      <button className="btn btn--primary" onClick={() => edit(item, "approve")}><Check size={15} />审核并编辑</button>
                    </> : item.status === "current" ? <>
                      <button className="btn subtle" onClick={() => edit(item, "withdraw")}><Undo2 size={15} />撤回</button>
                      <button className="btn" onClick={() => edit(item, "correct")}><PencilLine size={15} />纠错</button>
                    </> : item.status === "approved" ? <small>后续调整请前往课题规则</small> :
                      <button className="btn" onClick={() => edit(item, "restore")}><RotateCcw size={15} />恢复</button>}
                  </div>
                </div>
              )}
            </article>
          ))}
        </>
      )}
      {panel && (teacher || panel.mode === "preferences") && (
        <Dialog key={panel.mode} title={title} busy={busy} close={() => open()}>
          <div className="project-fields learning-dialog">
            {panel.mode === "preferences" ? <>
              <p>将第 {panel.previous.version} 版保存为「{data.me.name}」的新偏好，适用于我的所有课题。</p>
              <PreferenceText value={panel.previous} />
            </> : <>
              {showMeta(panel.item)}
              <strong>{panel.mode === "source" && panel.source ? panel.source.title : panel.item.title}</strong>
              {panel.mode === "edit" ? (
                editing ? <>
                  {panel.action === "approve" ?
                    <p className="learning-warning">批准后将发布到整个课题「{project(panel.item)}」，影响全体成员后续收到的回答。请先移除姓名和个人细节。</p>
                    : panel.from ? <>
                      <small>已载入第 {panel.from} 版，可继续编辑。保存后会新增一个版本。</small>
                      <details>
                        <summary>对照当前内容</summary>
                        <p className="learning-body">{panel.item.body}</p>
                      </details>
                    </> : <small>将保存为新版本，原文和旧版本会保留。</small>}
                  <label className="field-group">
                    {panel.action === "approve" ? "课题规则内容" : "纠正后的内容"}
                    <textarea className="textarea" value={panel.text} rows={6} disabled={busy} maxLength={1600}
                      onChange={event => setPanel({ ...panel, text: event.target.value })} />
                    <small>{panel.text.length} / 1600 字</small>
                  </label>
                </> : <>
                  <p className="learning-body">{panel.item.body}</p>
                  <p>{panel.action === "dismiss" ? "忽略后会移入处理历史，原有的教师指导会保留。"
                    : panel.action === "withdraw" ? "撤回后，这条记录和引用它的回答将停止使用。"
                    : panel.item.status === "dismissed" ? "恢复后会回到待审核列表，等待重新审核。"
                    : "恢复后，这条记录将再次生效。"}</p>
                </>
              ) : panel.failure ? <div role="alert">{panel.failure}
                <button className="btn subtle" onClick={() => void read(panel.item, panel.mode)}>重试</button>
              </div> : panel.source ? <p className="learning-body">{panel.source.body}</p>
              : panel.versions ? <>
                {!panel.versions.length && <p>暂无版本记录。</p>}
                {panel.versions.map(version => (
                  <section key={version.revision} className="learning-version">
                    <small>第 {version.revision} 版 · {statuses[version.status]} · {dateLabel(version.changed_at)}</small>
                    <p className="learning-body">{version.body}</p>
                    {panel.item.status === "current" && version.revision < panel.item.revision &&
                      <button className="btn" disabled={changed} onClick={() => edit(panel.item, "correct", version)}>
                        <RotateCcw size={15} />用此版本纠错
                      </button>}
                  </section>
                ))}
              </> : <p role="status">正在读取…</p>}
            </>}
            {changed && <p role="alert">记录已更新，请关闭后重新打开。</p>}
            {error && <p role="alert">{error}</p>}
            {(panel.mode === "edit" || panel.mode === "preferences") && (
              <div className="learning-decisions">
                <button className="btn subtle" disabled={busy} onClick={() => open()}>取消</button>
                <button className={"btn " + (panel.mode === "edit" && panel.action === "withdraw" ? "btn--danger" : "btn--primary")}
                  disabled={busy || changed || (panel.mode === "edit" && editing && !panel.text.trim())}
                  onClick={() => void save()}>
                  {busy ? "正在保存…" : panel.mode === "preferences" ? "恢复到我的账号"
                    : panel.action === "approve" ? "批准并发布到整个课题"
                    : panel.action === "correct" ? "保存纠错" : "确认" + actions[panel.action]}
                </button>
              </div>
            )}
          </div>
        </Dialog>
      )}
    </section>
  );
}
