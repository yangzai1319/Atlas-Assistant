import { useId, useRef, useState } from "react";
import { BookmarkPlus, Pause, Play, Search, Trash2 } from "lucide-react";
import { Dialog } from "../components/Dialog";
import { message, requestId, type DemoState, type Mutate } from "../lib/demo";
import "../styles/demo-literature.css";

type Work = {
  doi: string; title: string; authors: string[]; year: number | null; venue: string;
  volume: string; issue: string; pages: string; kind: string; source: "Crossref";
  verified: false; fetched_at?: number;
};
type Topic = {
  id: string; project_id: string | null; query: string; paused: boolean; due: number;
  attempted_at: number | null; checked_at: number | null; error: string | null;
  new_count: number | null; skipped: number;
};
export type LiteratureState = { enabled: boolean; subscriptions: Topic[] };
type Results = {
  query: string; page: number; items: Work[]; total: number; skipped: number;
  fetched_at: number; cached: boolean; has_more: boolean;
};
type ReadingList = { items: Work[]; checked_at: number; new_count: number | null };
type Props = {
  data: DemoState & { literature?: LiteratureState }; mutate: Mutate; projectId: string;
  onUse: (item: { title: string; body: string; project_id: string | null }) => void;
};

const when = (seconds: number) => new Date(seconds * 1000).toLocaleString();
const shortTitle = (title: string) => Array.from(title).slice(0, 120).join("");
const authors = (work: Work) => work.authors.join(", ") || "作者未列出";
const publication = (work: Work) => [
  work.venue, work.volume && "卷 " + work.volume, work.issue && "期 " + work.issue,
  work.pages && "页 " + work.pages,
].filter(Boolean).join(" · ");

function references(items: Work[], query: string, fetched: number) {
  const lines = items.map((work, index) => [
    (index + 1) + ". " + authors(work) + " (" + (work.year ?? "年份未列出") + "). " + work.title,
    publication(work), "DOI " + work.doi, "获取于 " + new Date((work.fetched_at ?? fetched) * 1000).toISOString(),
  ].filter(Boolean).join("\n"));
  return ["来源：Crossref 公开题录 · 待核", "检索词：" + query, "", lines.join("\n\n")].join("\n");
}

function Papers({ items, query, fetched, project, newCount, mutate, onUse }:
  Pick<Props, "mutate" | "onUse"> & {
    items: Work[]; query: string; fetched: number; project: string | null; newCount?: number | null;
  }) {
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState<string[]>([]);
  const [error, setError] = useState("");
  const attempts = useRef(new Map<string, string>());
  const batch = newCount ? items.slice(0, newCount) : items;
  const body = references(batch, query, fetched);
  const fits = body.length <= 8000;
  const batchKey = batch.length === 1 ? batch[0].doi : "batch";
  async function save(work?: Work) {
    const key = work?.doi ?? batchKey;
    const id = attempts.current.get(key) ?? requestId();
    attempts.current.set(key, id);
    setSaving(true);
    setError("");
    try {
      await mutate("notes", {
        title: shortTitle(work ? "文献：" + work.title : "文献清单：" + query),
        body: work ? references([work], query, fetched) : body,
        project_id: project, source_id: null, request_id: id,
      });
      setSaved((previous) => [...previous, key]);
    } catch (reason) {
      setError(message(reason));
    } finally {
      setSaving(false);
    }
  }
  return <div className="literature-papers">
    {batch.length > 1 && (fits
      ? <button className="btn" type="button" disabled={saving || saved.includes(batchKey)} onClick={() => void save()}>
        <BookmarkPlus size={15} aria-hidden="true" />
        {saved.includes(batchKey) ? "清单已保存" : (newCount ? "保存新增引用清单" : "保存引用清单") + "（" + batch.length + "）"}
      </button>
      : <p className="literature-muted">清单超过笔记的 8000 字限制，请逐条保存。</p>)}
    {error && <p className="literature-error" role="alert">{error}</p>}
    <span role="status" className="literature-muted">{saving ? "正在保存…" : saved.length ? "已存入个人笔记" : ""}</span>
    {items.map((work, index) => <article className="literature-card" key={work.doi}>
      <div className="literature-card-head">
        <span className="literature-tag">{index < (newCount ?? 0) && <strong>本次新增 · </strong>}Crossref · 待核</span>
        <span className="literature-doi">DOI {work.doi}</span>
      </div>
      <h3>{work.title}</h3>
      <p>{authors(work)} · {work.year ?? "年份未列出"}</p>
      {publication(work) && <p>{publication(work)}</p>}
      {work.fetched_at && <p>首次检出于 {when(work.fetched_at)}</p>}
      <div className="literature-actions">
        <button className="btn" type="button" disabled={saving || saved.includes(work.doi)}
          aria-label={(saved.includes(work.doi) ? "已保存 " : "保存到笔记 ") + work.title}
          onClick={() => void save(work)}>{saved.includes(work.doi) ? "已保存" : "保存到笔记"}</button>
        <button className="btn subtle" type="button" aria-label={"带入任务 " + work.title}
          onClick={() => onUse({ title: shortTitle("文献：" + work.title),
            body: references([work], query, fetched), project_id: project })}>带入任务</button>
      </div>
    </article>)}
  </div>;
}

function Subscription({ topic, project, enabled, mutate, onUse }:
  Pick<Props, "mutate" | "onUse"> & { topic: Topic; project: string; enabled: boolean }) {
  const [list, setList] = useState<ReadingList>();
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [removed, setRemoved] = useState(false);
  const id = useId();
  if (removed) return null;
  const toggle = topic.paused ? "恢复跟踪" : "暂停跟踪";
  async function act(action: "items" | "pause" | "remove") {
    setBusy(action);
    setError("");
    const path = "literature/subscriptions/" + topic.id;
    try {
      if (action === "items") {
        setList(await mutate(path + "/items", {}) as ReadingList);
      } else if (action === "pause") {
        await mutate(path + "/pause", { paused: !topic.paused });
      } else {
        await mutate(path, null);
        setRemoved(true);
      }
    } catch (reason) {
      setList(undefined);
      setError(message(reason));
    } finally {
      setBusy("");
    }
  }
  return <section aria-labelledby={id + "-name"} className="literature-subscription">
    <div className="literature-topic">
      <div>
        <h3 id={id + "-name"}>{topic.query}</h3>
        <small>{project} · {topic.paused ? "已暂停" : enabled ? "跟踪中" : "服务未启用"}</small>
        <small>{topic.checked_at
          ? "最近成功 " + when(topic.checked_at) + (topic.new_count === null ? " · 首次记录" : " · 新增 " + topic.new_count + " 条")
          : "尚无成功记录"}</small>
        {topic.error && <p className="literature-error" role="status">
          {topic.attempted_at && when(topic.attempted_at)} 检查未完成。{topic.error}</p>}
        {topic.skipped > 0 && <small>上次成功检查跳过 {topic.skipped} 条重复或不完整的题录。</small>}
        {enabled && !topic.paused && <small>{topic.due * 1000 <= Date.now() ? "等待检查" : "下次检查约在 " + when(topic.due)}</small>}
      </div>
      <div className="literature-actions">
        {topic.checked_at && <button className="btn" type="button" disabled={!!busy} aria-expanded={!!list}
          aria-controls={id} onClick={() => list ? setList(undefined) : void act("items")}>
          {busy === "items" ? "读取中…" : list ? "收起题录" : "查看题录"}</button>}
        <button className="btn" type="button" disabled={!!busy || (topic.paused && !enabled)}
          aria-label={toggle + " " + topic.query} onClick={() => void act("pause")}>
          {topic.paused ? <Play size={14} aria-hidden="true" /> : <Pause size={14} aria-hidden="true" />}
          {busy === "pause" ? "更新中…" : toggle}</button>
        <button className="btn subtle" type="button" disabled={!!busy} aria-label={"移除主题 " + topic.query}
          onClick={() => { setError(""); setConfirm(true); }}><Trash2 size={14} aria-hidden="true" />移除</button>
      </div>
    </div>
    {!confirm && error && <p role="alert" className="literature-error">{error}</p>}
    <div id={id} hidden={!list}>
      {list && (list.items.length
        ? <Papers items={list.items} query={topic.query} project={topic.project_id} fetched={list.checked_at}
            newCount={list.new_count} mutate={mutate} onUse={onUse} />
        : <p className="literature-empty" role="status">这个主题暂时没有匹配的题录。</p>)}
    </div>
    {confirm && <Dialog title="移除跟踪主题" busy={!!busy} close={() => setConfirm(false)}>
      <div className="project-fields literature-dialog">
        <p>移除“{topic.query}”后将停止检查，并删除该主题的题录和去重记录。已保存的个人笔记会保留。</p>
        {error && <p role="alert" className="literature-error">{error}</p>}
        <div className="action-row">
          <button type="button" className="btn" disabled={!!busy} onClick={() => setConfirm(false)}>取消</button>
          <button type="button" className="btn btn--primary" disabled={!!busy}
            onClick={() => void act("remove")}>{busy ? "移除中…" : "确认移除"}</button>
        </div>
      </div>
    </Dialog>}
  </section>;
}

function Library({ data, mutate, projectId, onUse }: Props) {
  const literature = data.literature;
  const enabled = !!literature?.enabled;
  const [query, setQuery] = useState("");
  const [result, setResult] = useState<Results>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [term, setTerm] = useState<string>();
  const [topicProject, setTopicProject] = useState(projectId);
  const privacy = useId();
  const projects = new Map(data.projects.map((p) => [p.id, p.name]));
  const topics = (literature?.subscriptions ?? []).filter((topic) =>
    (!projectId || topic.project_id === projectId) && (topic.project_id === null || projects.has(topic.project_id)));

  async function search(text: string, page: number) {
    if (!text.trim() || busy || !enabled) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      setResult(await mutate("literature/search", { query: text.trim(), page }) as Results);
    } catch (reason) {
      setError(message(reason));
    } finally {
      setBusy(false);
    }
  }

  async function subscribe() {
    if (!term?.trim() || busy || !enabled) return;
    setBusy(true);
    setError("");
    try {
      const response = await mutate("literature/subscriptions", {
        query: term.trim(), project_id: topicProject || null,
      }) as { existing: boolean };
      setNotice(response.existing ? "此主题已在列表中，原有跟踪状态已保留。" : "已添加主题，首次检查将建立对照记录。");
      setTerm(undefined);
    } catch (reason) {
      setError(message(reason));
    } finally {
      setBusy(false);
    }
  }

  function openTopic() {
    setError("");
    setNotice("");
    setTerm(query.trim());
    setTopicProject(projectId);
  }

  return <section className="demo-literature">
    <div className="demo-heading">
      <h1>公开文献</h1>
      <button className="btn" type="button" disabled={!enabled || busy} onClick={openTopic}>跟踪主题</button>
    </div>
    <form className="literature-search" onSubmit={(event) => { event.preventDefault(); void search(query, 1); }}>
      <label className="demo-search">
        <Search size={17} aria-hidden="true" />
        <input type="search" value={query} maxLength={120} disabled={!enabled || busy} autoComplete="off"
          placeholder="输入公开关键词或论文标题" aria-label="公开文献检索词" aria-describedby={privacy}
          onChange={(event) => { setQuery(event.target.value); setError(""); }} />
      </label>
      <button className="btn btn--primary" disabled={!enabled || busy || !query.trim()} type="submit">
        {busy && term === undefined ? "检索中…" : "检索"}
      </button>
    </form>
    <p id={privacy} className="literature-muted">{enabled
      ? "仅将你提交的检索词发给 Crossref。请勿填写个人信息、未公开材料或网址。"
      : "公开检索和后台检查尚未启用。已有题录仍可查看和保存。"}</p>
    {term === undefined && error && <p className="literature-error" role="alert">{error}</p>}
    <p role="status" className="literature-muted">{notice}</p>

    {result && enabled && <section className="literature-results" aria-label="公开检索结果">
      <div className="demo-section-head">
        <h2>检索结果</h2>
        <div className="literature-actions">
          <button className="btn subtle" type="button" disabled={result.page <= 1 || busy}
            onClick={() => void search(result.query, result.page - 1)}>上一页</button>
          <button className="btn subtle" type="button" disabled={!result.has_more || busy}
            onClick={() => void search(result.query, result.page + 1)}>下一页</button>
        </div>
      </div>
      <p className="literature-muted" role="status">“{result.query}” · 第 {result.page} 页 · 共约 {result.total} 条
        {" · "}{result.cached ? "缓存于 " : "获取于 "}{when(result.fetched_at)}
        {result.skipped > 0 && " · 跳过 " + result.skipped + " 条重复或不完整的题录"}</p>
      {result.items.length
        ? <Papers key={JSON.stringify([result.query, result.page, result.fetched_at])} items={result.items}
            query={result.query} fetched={result.fetched_at} project={projectId || null} mutate={mutate} onUse={onUse} />
        : <p className="literature-empty">没有匹配的题录，试试更短的关键词。</p>}
    </section>}

    <section className="literature-watch" aria-label="我的主题">
      <div className="demo-section-head">
        <h2>我的主题</h2>
        <span className="literature-muted">仅自己可见 · 当前范围 {topics.length} 个</span>
      </div>
      <p className="literature-muted">首次检查建立对照记录。此后约每 12 小时检查最新登记的 20 条，按 DOI 去重，保留最近检出的 20 条。</p>
      {topics.map((topic) => <Subscription key={topic.id + ":" + topic.checked_at} topic={topic}
        project={topic.project_id ? projects.get(topic.project_id)! : "个人"} enabled={enabled}
        mutate={mutate} onUse={onUse} />)}
      {!topics.length && <p className="literature-empty">
        {projectId ? "当前课题暂无跟踪主题。" : "暂无跟踪主题。"}{enabled && "点击“跟踪主题”添加公开关键词。"}
      </p>}
    </section>

    {term !== undefined && enabled && <Dialog title="跟踪个人主题" busy={busy}
      close={() => { setTerm(undefined); setError(""); }}>
      <form className="project-fields literature-dialog" onSubmit={(event) => { event.preventDefault(); void subscribe(); }}>
        <label className="field-group">公开检索词
          <input className="input" required maxLength={120} value={term} disabled={busy} autoComplete="off"
            aria-describedby={privacy + "-topic"} onChange={(event) => setTerm(event.target.value)} />
        </label>
        <label className="field-group">关联课题
          <select className="select" value={topicProject} disabled={busy || !!projectId}
            onChange={(event) => setTopicProject(event.target.value)}>
            <option value="">不关联课题</option>
            {data.projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        </label>
        <p id={privacy + "-topic"} className="quiet">确认后，应用将定期向 Crossref 发送此处填写的公开检索词。
          关联课题仅用于本地归类。每人最多 8 个主题，可随时暂停或移除。</p>
        {error && <p className="literature-error" role="alert">{error}</p>}
        <div className="action-row">
          <button type="button" className="btn" disabled={busy}
            onClick={() => { setTerm(undefined); setError(""); }}>取消</button>
          <button className="btn btn--primary" type="submit" disabled={busy || !term.trim()}>
            {busy ? "添加中…" : "确认跟踪"}</button>
        </div>
      </form>
    </Dialog>}
  </section>;
}

export default function DemoLiterature(props: Props) {
  const { data, projectId } = props;
  const scope = data.projects.map((project) => project.id).sort();
  if (data.me.role !== "teacher" && data.me.role !== "student") return null;
  if (projectId && !scope.includes(projectId)) return <p role="status">该课题当前不可访问。</p>;
  // Drop drafts and in-flight results synchronously when the owner or access scope changes.
  return <Library key={JSON.stringify([data.me.id, data.me.role, projectId, scope, data.literature?.enabled])}
    {...props} />;
}
