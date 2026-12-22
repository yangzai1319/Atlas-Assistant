import { useEffect, useState, type FormEvent } from "react";
import { ArrowUpRight, BookOpen, LockKeyhole, Search } from "lucide-react";
import { Dialog } from "../components/Dialog";
import { message, type DemoState, type Material, type Mutate } from "../lib/demo";
import "../styles/demo-knowledge.css";

type Result = Material & { ref: string; excerpt: string; kind: string; stamp: string; version: number; private?: boolean };
type Props = { data: DemoState; mutate: Mutate; projectId: string; onUse: (item: Material) => void };

export default function DemoKnowledge({ data, mutate, projectId, onUse }: Props) {
  const [query, setQuery] = useState("");
  const [kind, setKind] = useState("");
  const [results, setResults] = useState<Result[]>([]);
  const [selected, setSelected] = useState<Result>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [submitted, setSubmitted] = useState("");
  const kinds = data.knowledge.kinds;
  const scope = { project_id: projectId || null, across: !projectId };
  function project(id: string | null) {
    return id ? data.projects.find(p => p.id === id)?.name || "课题" : "个人空间";
  }
  async function search(filter = kind, term = query) {
    setBusy(true); setError(""); setSelected(undefined);
    try {
      const response = await mutate("knowledge", { ...scope, q: term.trim(), kind: filter || null }) as { results: Result[] };
      setResults(response.results); setSubmitted(term.trim());
    } catch (reason) { setError(message(reason)); setResults([]); }
    finally { setBusy(false); }
  }
  useEffect(() => { void search(); }, [projectId]);
  async function open(item: Result) {
    setBusy(true); setError("");
    try {
      const doc = await mutate("knowledge", { ...scope, ref: item.ref }) as Result;
      setSelected({ ...doc, private: item.private });
    } catch (reason) {
      setResults(current => current.filter(r => r.ref !== item.ref));
      setError(message(reason));
    } finally { setBusy(false); }
  }
  function submit(event: FormEvent) { event.preventDefault(); void search(); }
  return <section className="knowledge-page">
    <header className="demo-heading"><h1>统一知识库</h1><small>可查阅 {data.knowledge.indexed} 条资料</small></header>
    <form className="knowledge-search" onSubmit={submit}>
      <label><Search size={18} /><input value={query} maxLength={400} type="search"
        onChange={event => setQuery(event.target.value)} placeholder="搜索实验、周报、反馈和笔记" aria-label="搜索知识库" /></label>
      <select className="select" value={kind} disabled={busy} aria-label="资料来源" onChange={e => {
        setKind(e.target.value); void search(e.target.value);
      }}>
        <option value="">全部来源</option>
        {Object.entries(kinds).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
      </select>
      <button className="btn btn--primary" disabled={busy}>{busy ? "检索中…" : "检索"}</button>
    </form>
    <div className="demo-section-head">
      <h2>{submitted ? "检索结果" : "可用资料"} <small>{results.length === 40 ? "前 40 条" : results.length}</small></h2>
      <small>{projectId ? project(projectId) + "及个人资料" : "全部授权课题和个人资料"}</small>
    </div>
    {error && <p role="alert">{error}</p>}
    {!results.length && !busy && !error && <div className="demo-blank"><BookOpen size={24} />
      <strong>{submitted || kind ? "没有找到相符的资料" : "还没有可检索的资料"}</strong>
      <span>{submitted || kind ? "试试其他关键词或来源。" : "保存第一条笔记、提交周报或添加课题记录后，就能在这里查到。"}</span>
    </div>}
    {results.map(item => <button className="knowledge-row" key={item.ref} disabled={busy} onClick={() => void open(item)}>
      <span className="knowledge-meta"><b>{kinds[item.kind]}</b> {project(item.project_id)}
        {item.private && <><LockKeyhole size={13} />仅自己</>}
        <time>{item.stamp?.slice(0,10)}</time></span>
      <strong>{item.title}</strong>
      <span className="knowledge-excerpt">{item.excerpt}</span>
    </button>)}
    {selected && <Dialog title={kinds[selected.kind]} close={() => setSelected(undefined)}>
      <section className="knowledge-doc">
        <h2>{selected.title}</h2>
        <small>{project(selected.project_id)} · 版本 {selected.version}{selected.private && " · 仅自己可见"}</small>
        <p>{selected.body}</p>
        <button className="btn btn--primary" onClick={() => onUse(selected)}><ArrowUpRight size={15} />带入任务</button>
      </section>
    </Dialog>}
  </section>;
}
