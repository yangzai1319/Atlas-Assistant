import { Archive, ArchiveRestore, ArrowUp, Check, Copy, History, Paperclip, Pencil, Plus, Search, X } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { AutoTextarea } from "../components/AutoTextarea";
import { RichContent } from "../components/RichContent";
import { Collect } from "../components/Collect";
import { Dialog } from "../components/Dialog";
import { isTauriRuntime, type AtlasApi } from "../lib/api";
import { problem, stamp } from "../lib/display";
import type { ChatMessage, Lane, MediaAsset } from "../lib/types";
import type { WorkspaceData } from "../lib/useWorkspace";
import "../styles/chat.css";

interface Props {
  api: AtlasApi; data: WorkspaceData; topic?: string; projectId?: string;
  prefill: string; clearPrefill: () => void; onOpenLightbox: (asset: MediaAsset) => void;
}

function chatTitle(lane: Lane) {
  return lane.lane_id === "chat:general" && lane.title === "科研总控对话" ? "日常讨论" : lane.title;
}

export function ChatView(props: Props) {
  const { data, topic, projectId } = props;
  const [last] = useState(() => data.lanes[0]?.lane_id);
  const [history,setHistory] = useState(false);
  const [query,setQuery]=useState("");
  const [archives, setArchives] = useState<Lane[] | null>();
  const [restoring, setRestoring] = useState(false);
  const [error, setError] = useState("");
  // Keep the composer and in-flight turn mounted when the new lane gets its URL.
  const [opened, setOpened] = useState<{ lane: Lane; key: string }>();
  const [draftKey, setDraftKey] = useState("new");
  useEffect(() => {
    if (opened && topic === opened.lane.lane_id) setDraftKey("new/" + topic);
  }, [opened, topic]);
  const lanes = opened && !data.lanes.some(l => l.lane_id === opened.lane.lane_id)
    ? [opened.lane, ...data.lanes] : data.lanes;
  const selected = topic === "new" ? undefined : lanes.find(l => l.lane_id === (topic || last));
  const id = selected?.lane_id;
  const key = id ? (id === opened?.lane.lane_id ? opened.key : id) : [draftKey, topic, projectId].join("/");
  const projects = new Map(data.projects.map(p => [p.project_id, p.name]));
  function projectName(lane: Lane) {
    const pid = lane.metadata?.project_id;
    return pid && (projects.get(pid) || "关联课题暂不可用");
  }

  async function showArchives() {
    setArchives(null); setError("");
    try {
      const { lanes } = await props.api.listLanes("chat", true);
      setArchives(current => current === undefined ? undefined : lanes.filter(l => l.status === "archived"));
    } catch (e) { setError(problem(e, "读取归档失败，请重新打开。")); }
  }

  async function restore(lane: Lane) {
    setRestoring(true); setError("");
    try {
      await props.api.editChat(lane.lane_id, { status: "active" });
      await data.refresh();
      setArchives(undefined);
    } catch (e) { setError(problem(e, "恢复未完成，请稍后重试。")); }
    finally { setRestoring(false); }
  }

  const term=query.trim().toLowerCase();
  const matches=lanes.filter(l=>[chatTitle(l),projectName(l)].some(s=>s?.toLowerCase().includes(term)));
  return <div className="discussion">
    <div className="discussion-tools">
      <button className="btn subtle" onClick={()=>{setHistory(true);setQuery("");}}><History size={16}/>最近对话</button>
      <button className="btn subtle" aria-label="已归档对话" onClick={() => void showArchives()}><ArchiveRestore size={16}/>归档</button>
      <a href="#chat/new" className="btn chat-new"><Plus size={16}/>新对话</a>
    </div>
    {history && <Dialog title="最近对话" close={()=>setHistory(false)}>
      <label className="jump-input"><Search size={17}/><input type="search" aria-label="搜索对话和课题"
        placeholder="查找对话或课题" value={query} onChange={e=>setQuery(e.target.value)}/></label>
      <div className="chat-index">
        {!matches.length && <p className="state-panel">{query?"没有匹配的对话。":"还没有对话。"}</p>}
        {matches.map(l=><a key={l.lane_id} className="list-row" aria-current={id===l.lane_id}
          href={"#chat/"+l.lane_id} onClick={()=>setHistory(false)}>
          <strong className="list-row-title">{chatTitle(l)}</strong>
          {l.metadata?.project_id && <small className="chat-project">{projectName(l)}</small>}
          <time dateTime={l.updated_at}>{stamp(l.updated_at)}</time>
        </a>)}
      </div>
    </Dialog>}
    {archives !== undefined && <Dialog title="已归档对话" close={() => setArchives(undefined)} busy={restoring}>
      <div className="project-fields">
        {error ? <p role="alert">{error}</p> : !archives ? <p role="status">正在读取…</p> :
          !archives.length && <p className="quiet">还没有归档的对话。</p>}
        {archives?.map(l => <div className="action-row spread chat-archive" key={l.lane_id}>
          <div><strong>{chatTitle(l)}</strong><small>{projectName(l)}</small></div>
          <button className="btn" disabled={restoring} onClick={() => void restore(l)}>恢复到列表</button>
        </div>)}
      </div>
    </Dialog>}
    {topic && topic !== "new" && !selected ? <p role="alert">暂时找不到这段对话。</p> :
      <Conversation key={key} {...props} topic={id} projectId={selected ? selected.metadata?.project_id : projectId}
        onArchived={() => {
          if (opened?.lane.lane_id === id) setOpened(undefined);
          window.location.hash = "chat/new";
        }}
        onCreated={lane => {
          setOpened({ lane, key });
          window.location.hash = "chat/" + lane.lane_id;
        }}
        name={selected ? chatTitle(selected) : "新对话"}/>}
  </div>;
}

type Pending = { after: number; content_md: string; media_ids: string[]; role: "user"; priorStream: string };

// A read started before the POST can finish after both receipts arrive.
function newer(old: ChatMessage[] | null, next: ChatMessage[]) {
  return old && (old.at(-1)?.seq ?? 0) > (next.at(-1)?.seq ?? 0) ? old : next;
}

function matches(message: ChatMessage, pending: Pending) {
  return message.seq > pending.after && message.role === "user" && message.content_md === pending.content_md
    && message.media_ids.length === pending.media_ids.length
    && message.media_ids.every((id, i) => id === pending.media_ids[i]);
}

function CopyMessage({ text }: { text: string }) {
  const [status, setStatus] = useState("");
  useEffect(() => {
    if (!status) return;
    const timer = window.setTimeout(() => setStatus(""), 2500);
    return () => window.clearTimeout(timer);
  }, [status]);
  return <button type="button" className="btn subtle msg-copy" aria-live="polite" onClick={async () => {
    try {
      await navigator.clipboard.writeText(text);
      setStatus("已复制");
    } catch { setStatus("复制失败，请手动复制"); }
  }}>{status === "已复制" ? <Check size={15}/> : <Copy size={15}/>}{status || "复制"}</button>;
}

function Conversation({ api, data, name, topic: id, projectId, prefill, clearPrefill, onOpenLightbox, onCreated, onArchived }:
  Props & { name: string; onCreated: (lane: Lane) => void; onArchived: () => void }) {
  const { refresh, revision, projects, assets, stream, approvals } = data;
  const project = projects.find(p => p.project_id === projectId);
  const [text, setText] = useState(prefill);
  const [files, setFiles] = useState<MediaAsset[]>([]);
  const [uploaded, setUploaded] = useState<MediaAsset[]>([]);
  const [pending, setPending] = useState<Pending>();
  const [messages, setMessages] = useState<ChatMessage[] | null>(id ? null : []);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [readError, setReadError] = useState(false);
  const [action, setAction] = useState<"rename" | "archive">();
  const [title, setTitle] = useState("");
  const [actionError, setActionError] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const log = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  const sending = useRef(false);
  const confirmed = pending && messages?.some(m => matches(m, pending));
  const lastConfirmed = useRef<Pending | undefined>(undefined);
  useLayoutEffect(() => {
    if (confirmed) lastConfirmed.current = pending;
  }, [confirmed, pending]);
  const entries = pending && !confirmed ? [...(messages ?? []), pending] : messages;
  const last = entries?.at(-1);
  const liveText = id && stream.id === id && last?.role !== "assistant" ? stream.text : "";
  // An interrupted turn may leave a prefix in the lane's delta buffer.
  const partial = pending?.priorStream && liveText.startsWith(pending.priorStream)
    ? liveText.slice(pending.priorStream.length) : liveText;
  const initial = useRef(prefill);
  useEffect(() => { if (initial.current) { initial.current = ""; clearPrefill(); } }, [clearPrefill]);
  useEffect(() => {
    if (!id) return;
    let live = true;
    api.getMessages(id).then(r => {
      if (!live) return;
      const next = r.messages.filter(m => m.lane_id === id);
      setMessages(old => newer(old, next));
      setReadError(false);
    }).catch(() => { if (live) setReadError(true); });
    return () => { live = false; };
  }, [id, api, revision]);

  useLayoutEffect(() => {
    const el = log.current!;
    const observer = new ResizeObserver(() => {
      if (follow.current) el.scrollTop = el.scrollHeight;
    });
    observer.observe(el);
    observer.observe(el.firstElementChild!);
    return () => observer.disconnect();
  }, []);

  function attach(asset: MediaAsset) {
    setFiles(prev => prev.some(a => a.asset_id === asset.asset_id) ? prev : [...prev, asset]);
  }

  async function add(files?: File[]) {
    setBusy("上传中…"); setError("");
    try {
      if (!files) {
        const asset = await api.pickAndUploadNativeFile();
        if (asset) attach(asset);
      } else for (const file of files) {
        const asset = await api.uploadBrowserFile(file);
        attach(asset);
      }
    } catch { setError("上传未完成，请检查文件后重试。"); }
    finally { setBusy(""); }
  }

  async function send() {
    if (sending.current || busy || !messages || (!text.trim() && !files.length)) return;
    sending.current = true;
    const route = window.location.hash;
    let laneId = id;
    const turn: Pending = {
      after: messages.at(-1)?.seq ?? 0, role: "user", priorStream: stream.id === id ? stream.text : "",
      content_md: text.trim() || "请整理附件中的要点，注明依据和待核对的地方。",
      media_ids: files.map(f => f.asset_id),
    };
    setBusy("正在回复…"); setError("");
    setPending(turn); setText(""); setFiles([]);
    if (files.length) setUploaded(prev => [...prev.filter(a => !turn.media_ids.includes(a.asset_id)), ...files]);
    follow.current = true;
    try {
      if (!laneId) {
        const { lane } = await api.createLane(Array.from(turn.content_md).slice(0, 40).join(""), "chat",
          projectId ? { project_id: projectId } : undefined);
        laneId = lane.lane_id;
        if (log.current && window.location.hash === route) onCreated(lane);
      }
      const { user_message, assistant_message } = await api.postMessage(laneId, turn.content_md, turn.media_ids);
      if (user_message.lane_id !== laneId || assistant_message.lane_id !== laneId) throw new Error("Lane mismatch");
      setMessages(old => {
        const byId = new Map(old?.map(m => [m.message_id, m]));
        byId.set(user_message.message_id, user_message);
        byId.set(assistant_message.message_id, assistant_message);
        return [...byId.values()].sort((a, b) => a.seq - b.seq);
      });
    } catch (e) {
      // The server stores the user message before generating the reply.
      let saved = lastConfirmed.current === turn;
      if (!saved && laneId && log.current) {
        try {
          const result = await api.getMessages(laneId);
          const history = result.messages.filter(m => m.lane_id === laneId);
          saved = history.some(m => matches(m, turn));
          setMessages(old => newer(old, history)); setReadError(false);
        } catch { setReadError(true); }
      }
      if (saved || lastConfirmed.current === turn) setError("消息已保存，请查看对话记录确认回复。");
      else {
        setText(text); setFiles(files);
        setError(problem(e, laneId ? "发送状态待确认，请先核对对话记录。" : "新对话创建失败，请重试。"));
        // A workspace refresh while offline can unmount the restored draft.
        if (log.current) return;
      }
    } finally {
      sending.current = false;
      setPending(undefined); setBusy("");
    }
    if (laneId) void refresh();
  }

  async function editChat() {
    if (!id || busy || !action) return;
    setBusy("保存中…"); setActionError("");
    try {
      await api.editChat(id, action === "rename" ? { title: title.trim() } : { status: "archived" });
      setAction(undefined);
      if (action === "archive" && log.current) onArchived();
      await refresh();
    } catch (e) { setActionError(problem(e, "对话更新未完成，请重试。")); }
    finally { setBusy(""); }
  }

  const empty=!!entries && !entries.length && !partial && !readError;
  const starters = project ? [
    { label: "整理当前课题", value: `请基于「${project.name}」整理目前已知的进展、卡点和下一步。` },
    ...(project.goal ? [{ label: "检查课题目标", value: `请对照课题目标「${project.goal}」列出目前还缺的证据。` }] : []),
  ] : [];
  return <section className={"pane thread"+(empty?" thread-empty":"")}>
    <div className="pane-head">
      <div>{project && <a href={"#projects/" + projectId}>{project.name}</a>}<h1>{name}</h1></div>
      {id && <button className="btn icon" aria-label="重命名或归档对话" title="重命名或归档对话" disabled={!!busy}
        onClick={() => { setAction("rename"); setTitle(name); setActionError(""); }}><Pencil size={16}/></button>}
      {id && !!messages?.length && <button type="button" className="btn subtle" disabled={!!busy} onClick={async () => {
        setBusy("整理中…"); setError("");
        try { await api.compactLane(id); await refresh(); }
        catch { setError("整理未完成，请稍后重试。"); } finally { setBusy(""); }
      }}><Archive size={15}/>整理前文</button>}
    </div>
    {action && <Dialog title={action === "rename" ? "重命名对话" : "归档这段对话？"} busy={!!busy} close={() => setAction(undefined)}>
      <form className="project-fields" onSubmit={e => { e.preventDefault(); void editChat(); }}>
        {action === "rename" ? <>
          <label className="field-group">对话名称<input className="input" maxLength={160} required value={title}
            disabled={!!busy} onChange={e => setTitle(e.target.value)}/></label>
          <div className="action-row spread">
            <button type="button" className="btn" disabled={!!busy} onClick={() => { setActionError(""); setAction("archive"); }}>
              <Archive size={15}/>归档对话</button>
            <button className="btn btn--primary" disabled={!!busy || !title.trim() || title.trim() === name}>保存名称</button>
          </div>
        </> : <>
          <p>「{name}」将从对话列表移除。历史消息和附件会保留，可从“已归档对话”恢复。</p>
          {(text || files.length > 0) && <p role="alert">还有未发送的内容，归档后输入框会清空。</p>}
          <div className="action-row spread">
            <button type="button" className="btn" disabled={!!busy} onClick={() => setAction(undefined)}>取消</button>
            <button className="btn btn--primary" disabled={!!busy}>确认归档</button>
          </div>
        </>}
        {actionError && <p role="alert">{actionError}</p>}
      </form>
    </Dialog>}
    {approvals.filter(a => id && a.lane_id === id && a.status === "pending").map(a =>
      <a className="warning" href={"#ops/" + a.approval_id} key={a.approval_id}>查看待确认操作 <strong>{a.summary}</strong></a>)}
    <div className="msg-stream" ref={log} tabIndex={0} role="region" aria-label="对话记录" onScroll={e => {
      const el = e.currentTarget;
      follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
    }}>
      <div className="msg-list">
        {!entries ? !readError && <p role="status">正在读取对话…</p> :
          empty && project?.goal && <p>{project.goal}</p>}
        {entries?.map(m => <article className={"msg-entry msg-entry--" + m.role} key={"message_id" in m ? m.message_id : "pending"}>
          <div className="action-row"><strong>{m.role === "user" ? "我" : m.role === "assistant" ? "Atlas" : "提示"}</strong>
            {"message_id" in m ? <time dateTime={m.created_at}>{stamp(m.created_at)}</time> : <span className="quiet">发送中…</span>}
            <CopyMessage text={m.content_md}/></div>
          <RichContent markdown={m.content_md}/>
          {m.media_ids.map(aid => {
            const a = assets.find(f => f.asset_id === aid) ?? uploaded.find(f => f.asset_id === aid);
            if (!a) return <span className="quiet" key={aid}>附件暂不可用</span>;
            return a.media_kind === "image" ? <button key={aid} className="btn" onClick={() => onOpenLightbox(a)}>{a.filename}</button>
              : a.media_kind === "video" ? <video key={aid} className="media-video" controls playsInline poster={api.mediaPosterUrl(aid)} src={api.mediaStreamUrl(aid)}/>
              : <a key={aid} href={"#media/" + aid}>{a.filename}</a>;
          })}
          {m.role === "assistant" && <div className="action-row msg-actions"><Collect api={api} projects={projects} projectId={projectId}
            kind="message" id={m.message_id} text={m.content_md} onSaved={() => void refresh()}/></div>}
        </article>)}
        {partial && <article className="msg-entry msg-entry--assistant"><strong>Atlas</strong><RichContent markdown={partial}/></article>}
      </div>
    </div>
    {readError && <p role="alert">对话读取失败。<button type="button" className="btn" onClick={() => void refresh()}>重试</button></p>}
    {error && <p role="alert">{error}</p>}
    <form className="composer" onSubmit={e => { e.preventDefault(); void send(); }}>
      {!!files.length && <div className="action-row composer-files">{files.map(f =>
        <button key={f.asset_id} type="button" className="btn" disabled={!!busy} aria-label={"移除 " + f.filename}
          onClick={() => setFiles(prev => prev.filter(a => a !== f))}>{f.filename}<X size={15}/></button>)}</div>}
      <AutoTextarea rows={1} aria-label="消息" value={text} readOnly={!!busy} placeholder="写下你的问题…"
        onChange={e => setText(e.target.value)} onKeyDown={e => {
          if (e.key === "Enter" && !e.nativeEvent.isComposing && !e.repeat && (e.ctrlKey || e.metaKey)) {
            e.preventDefault(); void send();
          }
        }}/>
      <div className="action-row">
        <input type="file" multiple hidden ref={input} onChange={e => {
          if (e.target.files?.length) void add(Array.from(e.target.files)); e.target.value = "";
        }}/>
        <button type="button" className="btn subtle" disabled={!!busy}
          onClick={() => isTauriRuntime() ? void add() : input.current?.click()}><Paperclip size={16}/>添加附件</button>
        <span className="quiet" role="status">{busy || <kbd>{/Mac|iPhone|iPad/.test(navigator.platform) ? "⌘" : "Ctrl"} + Enter</kbd>}</span>
        <button className="btn btn--primary composer-submit" aria-label="发送" title="发送" disabled={!!busy || !messages || (!text.trim() && !files.length)}><ArrowUp size={16}/></button>
      </div>
    </form>
    {!!starters.length && empty && !text && !files.length && <div className="chat-starters" aria-label="当前课题起笔">
      {starters.map(({label,value}) => <button key={label} className="btn subtle" type="button" onClick={e=>{
        setText(value);
        e.currentTarget.closest("section")?.querySelector("textarea")?.focus();
      }}>{label}</button>)}
    </div>}
  </section>;
}
