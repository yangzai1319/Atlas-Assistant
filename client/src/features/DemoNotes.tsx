import { useRef, useState, type FormEvent } from "react";
import { Archive, LockKeyhole, Pencil, Plus, Search } from "lucide-react";
import { Dialog } from "../components/Dialog";
import { message, requestId, type DemoState, type Mutate, type Note, type Task } from "../lib/demo";
import DemoImport from "./DemoImport";
import "../styles/demo-notes.css";

type Panel = { data: DemoState; mutate: Mutate; projectId: string };
type EditorProps = Panel & { source?: Task; close: () => void };
type NotesProps = Panel & { onUse: (note: Note) => void };

const TITLE_LIMIT = 120;
const BODY_LIMIT = 8000;

function clip(text: string, limit: number) {
  return text.slice(0, limit).replace(/[\uD800-\uDBFF]$/, "");
}

function mutationError(error: unknown) {
  const reason = message(error);
  return /409|版本|已更新|已修改|冲突|conflict/i.test(reason)
    ? "笔记版本已变化。请等待同步或刷新页面，核对最新内容后再操作。"
    : reason;
}

function canReadSource(data: DemoState, task: Task, project: string | null) {
  return !task.unavailable && task.project_id === project &&
    (task.owner_id === data.me.id || (data.me.role === "teacher" && project !== null));
}

function Unavailable({ close }: { close: () => void }) {
  return (
    <Dialog title="笔记不可用" close={close}>
      <div className="project-fields">
        <p role="alert">笔记、关联课题或来源任务已不可用。</p>
        <button type="button" className="btn" onClick={close}>关闭</button>
      </div>
    </Dialog>
  );
}

export function NoteEditor({ data, mutate, projectId, source, close }: EditorProps) {
  if (data.me.role !== "student" && data.me.role !== "teacher") return <Unavailable close={close} />;
  const task = source && data.tasks.find((item) => item.id === source.id);
  if (source && (
    source.unavailable || !task || !canReadSource(data, task, source.project_id) ||
    !task.result.trim() || !["done", "answered"].includes(task.status)
  )) return <Unavailable close={close} />;
  return (
    <NoteForm key={data.me.id + ":" + (task?.id ?? projectId)}
      data={data} mutate={mutate} projectId={projectId} source={task} close={close} />
  );
}

function NoteForm({ data, mutate, projectId, source, close, note }: EditorProps & { note?: Note }) {
  const [project, setProject] = useState(note ? note.project_id : source ? source.project_id : projectId || null);
  const [title, setTitle] = useState(() => note?.title ?? clip(source?.prompt.trim() || "", TITLE_LIMIT));
  const [body, setBody] = useState(() => note?.body ?? clip(source?.result.trim() || "", BODY_LIMIT));
  const [version, setVersion] = useState(note?.version);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const attempt = useRef<{ payload: string; id: string } | null>(null);
  const conflict = note && note.version !== version;
  const separator = body ? "\n\n" : "";
  const remaining = Math.max(0, BODY_LIMIT - body.length - separator.length);
  const canSave = !busy && !conflict && title.trim() && body.trim() &&
    title.length <= TITLE_LIMIT && body.length <= BODY_LIMIT;

  if (project !== null && !data.projects.some((item) => item.id === project)) {
    return <Unavailable close={close} />;
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canSave) return;
    setBusy(true);
    setError("");
    const content = { title: title.trim(), body: body.trim() };
    try {
      if (note) {
        await mutate("notes/" + note.id + "/edit", { ...content, version });
      } else {
        const fields = { ...content, project_id: project, source_id: source?.id ?? null };
        const payload = JSON.stringify(fields);
        if (attempt.current?.payload !== payload) attempt.current = { payload, id: requestId() };
        await mutate("notes", { ...fields, request_id: attempt.current.id });
      }
      close();
    } catch (e) {
      setError(mutationError(e));
      setBusy(false);
    }
  }

  return (
    <Dialog title={note ? "编辑笔记" : source ? "保存任务结果" : "新建笔记"} close={close} busy={busy}>
      <form className="project-fields notes-editor" onSubmit={save}>
        <label className="field-group">标题
          <input className="input" required maxLength={TITLE_LIMIT} value={title} disabled={busy}
            placeholder="用一句话概括内容" onChange={(event) => setTitle(event.target.value)} />
        </label>
        <label className="field-group">关联课题
          <select className="select" value={project ?? ""} disabled={busy || !!note || !!source || !!projectId}
            onChange={(event) => setProject(event.target.value || null)}>
            <option value="">不关联课题</option>
            {data.projects.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select>
        </label>
        <div className="notes-editor-body">
          <label className="field-group">正文
            <textarea className="textarea" rows={9} required maxLength={BODY_LIMIT} value={body}
              spellCheck={false} placeholder="写下笔记，或从本地资料插入选段" disabled={busy}
              onChange={(event) => setBody(event.target.value)} />
          </label>
          <div className="demo-section-head">
            <DemoImport maxChars={remaining} disabled={busy || !remaining}
              onInsert={(text) => setBody(body + separator + text)} />
            <small>{body.length} / {BODY_LIMIT}</small>
          </div>
        </div>
        {source && (source.result.trim().length > BODY_LIMIT || source.prompt.trim().length > TITLE_LIMIT) && (
          <p className="notes-warning">任务内容超过长度限制，已截取开头。请核对标题和正文后保存。</p>
        )}
        <p className="quiet">仅自己可见{(source || note?.source_id) && " · 来源任务撤回后，这条笔记会同步隐藏。"}</p>
        {conflict && (
          <div className="notes-warning">
            <p role="alert">笔记已更新，当前草稿已保留。请先核对新版内容。</p>
            <details>
              <summary>查看最新版本</summary>
              <strong>{note.title}</strong>
              <p className="notes-body">{note.body}</p>
              <button type="button" className="btn" disabled={busy} onClick={() => {
                setTitle(note.title);
                setBody(note.body);
                setVersion(note.version);
                setError("");
              }}>放弃草稿并载入新版</button>
            </details>
          </div>
        )}
        {error && !conflict && <p role="alert">{error}</p>}
        <div className="action-row notes-footer">
          <button type="button" className="btn" disabled={busy} onClick={close}>取消</button>
          <button type="submit" className="btn btn--primary" disabled={!canSave}>
            {busy ? "正在保存…" : note ? "保存修改" : "保存笔记"}
          </button>
        </div>
      </form>
    </Dialog>
  );
}

function ArchiveNote({ note, mutate, close }: { note: Note; mutate: Mutate; close: () => void }) {
  const [version] = useState(note.version);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const conflict = version !== note.version;

  async function archive() {
    if (busy || conflict) return;
    setBusy(true);
    setError("");
    try {
      await mutate("notes/" + note.id + "/archive", { confirm: true, version });
      close();
    } catch (e) {
      setError(mutationError(e));
      setBusy(false);
    }
  }

  return (
    <Dialog title="归档笔记" close={close} busy={busy}>
      <div className="project-fields notes-editor">
        <p>归档后，《{note.title}》将从个人资料库和搜索结果中移除。</p>
        {conflict ? <p role="alert">笔记已更新，请关闭窗口，核对内容后重新归档。</p> :
          error && <p role="alert">{error}</p>}
        <div className="action-row notes-footer">
          <button type="button" className="btn" disabled={busy} onClick={close}>取消</button>
          <button type="button" className="btn btn--danger" disabled={busy || conflict} onClick={archive}>
            {busy ? "正在归档…" : "确认归档"}
          </button>
        </div>
      </div>
    </Dialog>
  );
}

type Action = { kind: "new" } | { kind: "edit" | "archive"; id: string };

function NoteRow({ note, project, query, onUse, open }: {
  note: Note;
  project: string;
  query: string;
  onUse: NotesProps["onUse"];
  open: (action: Action) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const match = note.body.toLowerCase().indexOf(query);
  const start = Math.max(0, match - 45);
  const fragment = clip(note.body.slice(start), Math.max(160, query.length + 60));
  const preview = (start ? "…" : "") + fragment + (start + fragment.length < note.body.length ? "…" : "");
  const canExpand = preview !== note.body;
  return (
    <article className="notes-row">
      <div className="notes-meta">
        <span>{project}</span>
        {note.source_id && <span>来自任务</span>}
        <time dateTime={note.updated_at}>
          {new Date(note.updated_at).toLocaleString("zh-CN", { dateStyle: "medium", timeStyle: "short" })}
        </time>
      </div>
      <h2>{note.title}</h2>
      <p className="notes-body">{expanded ? note.body : preview}</p>
      <div className="action-row notes-actions">
        {canExpand && (
          <button className="btn subtle" type="button" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
            {expanded ? "收起" : "展开全文"}
          </button>
        )}
        <button className="btn subtle" type="button" onClick={() => open({ kind: "edit", id: note.id })}>
          <Pencil size={15} />编辑
        </button>
        <button className="btn subtle" type="button" onClick={() => open({ kind: "archive", id: note.id })}>
          <Archive size={15} />归档
        </button>
        <button className="btn" type="button" title="将笔记填入任务，核对后再发送" onClick={() => onUse(note)}>
          带入任务
        </button>
      </div>
    </article>
  );
}

function Library({ data, mutate, projectId, onUse }: NotesProps) {
  const [search, setSearch] = useState("");
  const [action, setAction] = useState<Action>();
  const close = () => setAction(undefined);
  const projects = new Map(data.projects.map((item) => [item.id, item.name]));
  const tasks = new Map(data.tasks.map((item) => [item.id, item]));
  const query = search.trim().toLowerCase();
  const projectName = (note: Note) => note.project_id ? projects.get(note.project_id) ?? "" : "个人";

  // The server scopes notes to the signed-in owner. Its recent task list may omit older sources.
  const notes = data.notes.filter((note) => {
    if (projectId && note.project_id !== projectId) return false;
    if (note.project_id && !projects.has(note.project_id)) return false;
    const task = note.source_id && tasks.get(note.source_id);
    return !task || canReadSource(data, task, note.project_id);
  });
  const selected = action && action.kind !== "new" && notes.find((item) => item.id === action.id);
  const visible = notes.filter((note) => !query || [note.title, note.body, projectName(note)].some(
    (text) => text.toLowerCase().includes(query),
  )).sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at));

  return (
    <section className="demo-notes">
      <div className="demo-heading">
        <h1>个人资料库</h1>
        <button className="btn btn--primary" type="button" onClick={() => setAction({ kind: "new" })}>
          <Plus size={16} />新建笔记
        </button>
      </div>
      <div className="demo-section-head notes-toolbar">
        <label className="demo-search">
          <Search size={16} />
          <input type="search" aria-label="搜索笔记" placeholder="查找标题、正文或课题" value={search}
            onChange={(event) => setSearch(event.target.value)} />
        </label>
        <span className="notes-meta" role="status">
          <LockKeyhole size={14} />仅自己可见 · {visible.length} 条
        </span>
      </div>
      {visible.map((note) => (
        <NoteRow key={note.id} note={note} project={projectName(note)} query={query} onUse={onUse} open={setAction} />
      ))}
      {!visible.length && (
        <div className="state-panel">
          {query ? (
            <>没有匹配的笔记。<button type="button" className="btn subtle" onClick={() => setSearch("")}>清空搜索</button></>
          ) : projectId ? "当前课题还没有笔记。" : "新建笔记可导入本地资料，也可以从任务中保存结果。"}
        </div>
      )}
      {action && (action.kind === "new" ? (
        <NoteEditor data={data} mutate={mutate} projectId={projectId} close={close} />
      ) : !selected ? (
        <Unavailable close={close} />
      ) : action.kind === "edit" ? (
        <NoteForm data={data} mutate={mutate} projectId={projectId} note={selected} close={close} />
      ) : (
        <ArchiveNote note={selected} mutate={mutate} close={close} />
      ))}
    </section>
  );
}

export default function DemoNotes(props: NotesProps) {
  if (props.data.me.role !== "teacher" && props.data.me.role !== "student") return null;
  return <Library key={props.data.me.id + ":" + props.projectId} {...props} />;
}
