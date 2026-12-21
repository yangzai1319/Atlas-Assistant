import { useRef, useState } from "react";
import {
  Check,
  Clipboard,
  FilePlus2,
  Link2,
  MessageSquare,
  RotateCcw,
  Send,
  Share2,
  ShieldCheck,
  Users,
  X,
  type LucideIcon,
} from "lucide-react";
import { AutoTextarea } from "../components/AutoTextarea";
import { Dialog } from "../components/Dialog";
import { message, requestId, type DemoState, type Member, type Mutate, type Task } from "../lib/demo";

type Panel = { data: DemoState; mutate: Mutate };
type Props = Panel & { server: string; connection: string };
const domains = {
  auto: "自动",
  weekly: "周报",
  paper: "论文",
  literature: "文献与方案",
  presentation: "汇报",
  project: "课题",
  knowledge: "知识管理",
  admin: "行政办公",
};
const personal = ["paper", "literature", "knowledge", "admin"];
const statuses = {
  queued: "排队中",
  running: "处理中",
  done: "已完成",
  failed: "执行失败",
  review: "待教师复核",
  answered: "已回复",
};
const actions = { reply: "复核回复", share: "选择性共享", rule: "提议规则" };
type Action = keyof typeof actions;
function projectName(data: DemoState, id: string | null) {
  return id ? data.projects.find((project) => project.id === id)?.name || "课题" : "个人";
}

function TaskAction({
  task,
  action,
  project,
  mutate,
  close,
}: {
  task: Task;
  action: Action;
  project: string;
  mutate: Mutate;
  close: (notice?: string) => void;
}) {
  const [text, setText] = useState(action === "reply" ? task.reply : "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const sharing = action === "share";
  const source = task.reply || task.result;
  return (
    <Dialog title={actions[action]} close={() => close()} busy={busy}>
      <form
        className="project-fields"
        onSubmit={async (event) => {
          event.preventDefault();
          if (!text.trim() || busy) return;
          setBusy(true);
          setError("");
          try {
            await mutate("tasks/" + task.id + "/" + action, { text: text.trim() });
            close({ reply: "已提交回复", share: "片段已共享", rule: "规则已提交，请到规则页确认" }[action]);
          } catch (e) {
            setError(message(e));
            setBusy(false);
          }
        }}
      >
        {sharing && (
          <>
            <p>「{project}」的成员都能看到下方片段。请先删去姓名和私人信息。</p>
            {source && (
              <button
                type="button"
                className="btn"
                disabled={busy || !!text}
                onClick={() => setText(source.slice(0, 4000))}
              >
                填入{task.reply ? "回复" : "结果"}后编辑{source.length > 4000 && "（前 4000 字）"}
              </button>
            )}
          </>
        )}
        <label className="field-group">
          {sharing ? "共享片段" : action === "reply" ? "教师回复" : "规则内容"}
          <textarea
            className="textarea"
            required
            rows={6}
            value={text}
            maxLength={4000}
            disabled={busy}
            onChange={(e) => setText(e.target.value)}
          />
        </label>
        {error && <p role="alert">{error}</p>}
        <button className="btn btn--primary" disabled={busy || !text.trim()}>
          {busy ? "正在提交…" : sharing ? "确认共享" : action === "reply" ? "提交回复" : "提交规则"}
        </button>
      </form>
    </Dialog>
  );
}

function TaskCard({ task, data, mutate }: Panel & { task: Task }) {
  const [action, setAction] = useState<Action>();
  const [notice, setNotice] = useState("");
  const project = projectName(data, task.project_id);
  const canManage =
    data.me.role === "teacher" && !!task.project_id && !["queued", "running"].includes(task.status);
  const date = new Date(task.created_at);
  return (
    <article className="demo-task">
      <div className="demo-task-head">
        <div>
          <span className={"demo-status demo-status--" + task.status}>{statuses[task.status]}</span>
          <span className="demo-meta">
            {project} · {task.owner_name} ·{" "}
            <time dateTime={task.created_at}>
              {date.toLocaleString("zh-CN", {
                month: "numeric",
                day: "numeric",
                hour: "2-digit",
                minute: "2-digit",
              })}
            </time>
          </span>
        </div>
        <span className="demo-meta">{domains[task.domain as keyof typeof domains] || task.domain}</span>
      </div>
      <h3>{task.prompt}</h3>
      {task.progress.length > 0 && (
        <ol className="demo-progress">
          {task.progress.map((step, index) => (
            <li
              key={index}
              className={index === task.progress.length - 1 && task.status === "running" ? "is-current" : ""}
            >
              {step}
            </li>
          ))}
        </ol>
      )}
      {task.result && (
        <div className="demo-result">
          <p className="field-label">{task.status === "failed" ? "失败原因" : "任务结果"}</p>
          <p>{task.result}</p>
        </div>
      )}
      {task.reply && (
        <div className="demo-reply">
          <p className="field-label">教师回复</p>
          <p>{task.reply}</p>
        </div>
      )}
      {canManage && (
        <div className="action-row">
          <button className="btn" onClick={() => setAction("reply")}>
            <MessageSquare size={15} />
            {task.reply ? "修改回复" : "复核回复"}
          </button>
          <button className="btn" onClick={() => setAction("share")}>
            <Share2 size={15} />
            选择性共享
          </button>
          <button className="btn subtle" onClick={() => setAction("rule")}>
            <ShieldCheck size={15} />
            提议规则
          </button>
          {action && (
            <TaskAction
              {...{ task, action, project, mutate }}
              close={(value) => {
                setAction(undefined);
                setNotice(value || "");
              }}
            />
          )}
          {notice && <small role="status">{notice}</small>}
        </div>
      )}
    </article>
  );
}

function Composer({ data, mutate }: Panel) {
  const [prompt, setPrompt] = useState("");
  const [project, setProject] = useState(data.projects[0]?.id || "");
  const [domain, setDomain] = useState(project ? "auto" : "paper");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const attempt = useRef<{ payload: string; id: string } | null>(null);
  const missing = !!project && !data.projects.some((p) => p.id === project);
  const options = project ? Object.keys(domains) : personal;
  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (busy || !prompt.trim() || missing || !options.includes(domain)) return;
    setBusy(true);
    setError("");
    try {
      const body = { project_id: project || null, domain, prompt: prompt.trim() };
      const payload = JSON.stringify(body);
      if (attempt.current?.payload !== payload) attempt.current = { payload, id: requestId() };
      await mutate("tasks", { ...body, request_id: attempt.current.id });
      attempt.current = null;
      setPrompt("");
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <form className="demo-composer" onSubmit={submit}>
      <div className="action-row spread">
        <h2>新建任务</h2>
        <small>{project ? "所属课题的教师可查看" : "仅自己可见"}</small>
      </div>
      <AutoTextarea
        className="textarea"
        rows={3}
        required
        maxLength={10000}
        disabled={busy}
        aria-label="任务内容"
        value={prompt}
        onChange={(e) => setPrompt(e.target.value)}
        placeholder="写下问题，或描述要完成的研究任务"
      />
      <div className="action-row">
        <select
          aria-label="任务范围"
          className="select"
          disabled={busy}
          value={project}
          onChange={(e) => {
            setProject(e.target.value);
            if (!e.target.value && !personal.includes(domain)) setDomain("paper");
          }}
        >
          {missing && (
            <option disabled value={project}>
              请重新选择课题
            </option>
          )}
          {data.projects.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
          <option value="">个人任务</option>
        </select>
        <select
          aria-label="任务类型"
          className="select"
          value={domain}
          disabled={busy}
          onChange={(e) => setDomain(e.target.value)}
        >
          {options.map((id) => (
            <option key={id} value={id}>
              {domains[id as keyof typeof domains]}
            </option>
          ))}
        </select>
        <button className="btn btn--primary" disabled={busy || missing || !prompt.trim()}>
          <Send size={15} />
          {busy ? "提交中…" : "开始任务"}
        </button>
      </div>
      {error && <p role="alert">{error}</p>}
    </form>
  );
}
function Home({ data, mutate }: Panel) {
  const [filter, setFilter] = useState("all");
  const teacher = data.me.role === "teacher";
  const visible = data.tasks.filter(
    (task) =>
      (task.owner_id === data.me.id || (teacher && !!task.project_id)) &&
      (filter === "all" || task.status === filter),
  );
  return (
    <>
      <h1>{teacher ? "课题与复核" : "我的研究任务"}</h1>
      <Composer {...{ data, mutate }} />
      <div className="demo-section-head">
        <h2>任务进度 · {visible.length}</h2>
        <div className="demo-filters">
          {Object.entries({ all: "全部", ...statuses }).map(([id, label]) => (
            <button key={id} aria-pressed={filter === id} onClick={() => setFilter(id)}>
              {label}
            </button>
          ))}
        </div>
      </div>
      {visible.length ? (
        visible.map((task) => <TaskCard key={task.id} {...{ task, data, mutate }} />)
      ) : (
        <div className="state-panel">
          暂无{filter === "all" ? "" : statuses[filter as Task["status"]]}任务
        </div>
      )}
    </>
  );
}

function ProjectChecks({
  projects,
  ids,
  setIds,
  disabled,
}: {
  projects: DemoState["projects"];
  ids: string[];
  setIds: (ids: string[]) => void;
  disabled: boolean;
}) {
  return (
    <div className="demo-checks">
      {projects.map((p) => (
        <label key={p.id}>
          <input
            type="checkbox"
            checked={ids.includes(p.id)}
            disabled={disabled || (!ids.includes(p.id) && ids.length >= 50)}
            onChange={(e) => setIds(e.target.checked ? [...ids, p.id] : ids.filter((id) => id !== p.id))}
          />
          {p.name}
        </label>
      ))}
    </div>
  );
}

function InvitePanel({ data, mutate, server }: Panel & { server: string }) {
  const [ids, setIds] = useState(data.projects.slice(0, 1).map((p) => p.id));
  const [link, setLink] = useState("");
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState(false);
  const [project, setProject] = useState("");
  const [error, setError] = useState("");
  const linkField = useRef<HTMLInputElement>(null);
  async function create() {
    setBusy(true);
    setError("");
    setCopied(false);
    setLink("");
    try {
      const result = (await mutate("invites", { project_ids: ids })) as { invite: string };
      if (!result.invite) throw new Error("服务器未返回邀请码。");
      setLink(server + "/#invite=" + encodeURIComponent(result.invite));
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  async function copy() {
    setError("");
    try {
      await navigator.clipboard.writeText(link);
      setCopied(true);
    } catch {
      linkField.current?.select();
      setError("链接已选中，请手动复制。");
    }
  }
  async function addProject(event: React.FormEvent) {
    event.preventDefault();
    if (!project.trim() || busy) return;
    setBusy(true);
    setError("");
    try {
      await mutate("projects", { name: project.trim() });
      setProject("");
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="demo-panel">
      <div className="demo-section-head">
        <h2>邀请学生</h2>
        <small>链接 24 小时内有效，仅可使用一次</small>
      </div>
      <p>选择允许学生访问的课题</p>
      <ProjectChecks
        projects={data.projects}
        ids={ids}
        disabled={busy}
        setIds={(next) => {
          setIds(next);
          setLink("");
          setError("");
        }}
      />
      <div className="action-row">
        <button className="btn btn--primary" disabled={busy || !ids.length} onClick={create}>
          <Link2 size={15} />
          生成邀请链接
        </button>
        {link && (
          <button className="btn" onClick={copy}>
            <Clipboard size={15} />
            {copied ? "已复制" : "复制链接"}
          </button>
        )}
      </div>
      {link && (
        <input
          ref={linkField}
          className="input"
          readOnly
          aria-label="学生邀请链接"
          value={link}
          onFocus={(e) => e.target.select()}
        />
      )}
      <form className="demo-project-create" onSubmit={addProject}>
        <label className="field-group">
          新建课题
          <input
            className="input"
            value={project}
            disabled={busy}
            maxLength={80}
            onChange={(e) => setProject(e.target.value)}
            placeholder="课题名称"
          />
        </label>
        <button className="btn" disabled={busy || !project.trim()}>
          <FilePlus2 size={15} />
          添加课题
        </button>
      </form>
      {error && <p role="alert">{error}</p>}
    </section>
  );
}

function MemberRow({ member, data, mutate }: Panel & { member: Member }) {
  const [ids, setIds] = useState(member.project_ids);
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const dirty =
    ids.length !== member.project_ids.length || ids.some((id) => !member.project_ids.includes(id));
  async function save(next: string[]) {
    setBusy(true);
    setError("");
    try {
      await mutate("members/" + member.id, { project_ids: next });
      setConfirm(false);
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="demo-member">
      <strong>{member.name}</strong>
      {member.role === "student" ? (
        <>
          <ProjectChecks projects={data.projects} {...{ ids, setIds, disabled: busy }} />
          <div className="action-row">
            {ids.length > 0 && (
              <button className="btn" disabled={busy || !dirty} onClick={() => save(ids)}>
                保存调整
              </button>
            )}
            <button
              className="btn btn--danger"
              disabled={busy}
              onClick={() => {
                setError("");
                setConfirm(true);
              }}
            >
              撤销授权
            </button>
          </div>
          {confirm && (
            <Dialog title="撤销授权" busy={busy} close={() => setConfirm(false)}>
              <div className="project-fields">
                <p>「{member.name}」将失去全部访问权限，进行中的任务会停止。再次加入需要新的邀请。</p>
                {error && <p role="alert">{error}</p>}
                <div className="action-row">
                  <button className="btn" disabled={busy} onClick={() => setConfirm(false)}>
                    取消
                  </button>
                  <button className="btn btn--danger" disabled={busy} onClick={() => save([])}>
                    确认撤销
                  </button>
                </div>
              </div>
            </Dialog>
          )}
          {!confirm && error && <p role="alert">{error}</p>}
        </>
      ) : (
        <small>{member.role === "revoked" ? "已撤销" : member.role === "teacher" ? "教师" : "未授权"}</small>
      )}
    </div>
  );
}

function Rules({ data, mutate }: Panel) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function activate(id: string) {
    setBusy(true);
    setError("");
    try {
      await mutate("rules/" + id + "/activate", {});
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <h1>课题规则</h1>
      {error && <p role="alert">{error}</p>}
      {data.rules.length ? (
        data.rules.map((rule) => (
          <div key={rule.id} className="demo-rule">
            <div>
              <div className="action-row">
                <span className={"demo-status demo-status--" + rule.status}>
                  {{ active: "生效中", retired: "历史版本", pending: "待确认" }[rule.status]}
                </span>
                <small>
                  {projectName(data, rule.project_id)} · v{rule.version}
                </small>
              </div>
              <p>{rule.text}</p>
            </div>
            {rule.status !== "active" && (
              <button className="btn" disabled={busy} onClick={() => activate(rule.id)}>
                {rule.status === "retired" ? (
                  <>
                    <RotateCcw size={15} />
                    恢复此版
                  </>
                ) : (
                  <>
                    <Check size={15} />
                    确认生效
                  </>
                )}
              </button>
            )}
          </div>
        ))
      ) : (
        <p className="state-panel">可从课题任务中提议规则。</p>
      )}
    </>
  );
}
function Shared({ data, mutate }: Panel) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function remove(id: string) {
    setBusy(true);
    setError("");
    try {
      await mutate("shares/" + id, null);
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <h1>课题共享</h1>
      {error && <p role="alert">{error}</p>}
      {data.shares.length ? (
        data.shares.map((share) => (
          <div className="demo-share" key={share.id}>
            <p>{share.text}</p>
            <div className="action-row">
              <small>{projectName(data, share.project_id)}</small>
              {data.me.role === "teacher" && (
                <button className="btn subtle" disabled={busy} onClick={() => remove(share.id)}>
                  <X size={15} />
                  撤回
                </button>
              )}
            </div>
          </div>
        ))
      ) : (
        <p className="state-panel">暂无共享片段</p>
      )}
    </>
  );
}

export default function DemoWorkspace({ data, mutate, server, connection }: Props) {
  const [tab, setTab] = useState("home");
  const teacher = data.me.role === "teacher";
  const items: [string, string, LucideIcon][] = [
    ["home", "工作台", MessageSquare],
    ["shared", "课题共享", Share2],
  ];
  if (teacher) items.push(["members", "成员与邀请", Users], ["rules", "规则", ShieldCheck]);
  return (
    <div className="demo-shell">
      <aside className="demo-rail">
        <div className="demo-rail-head">
          <span className="field-label">{teacher ? "教师工作台" : "学生工作台"}</span>
        </div>
        <nav aria-label="研究空间">
          {items.map(([id, label, Icon]) => (
            <button
              className="rail-row"
              key={id}
              aria-current={tab === id ? "page" : undefined}
              onClick={() => {
                setTab(id);
                window.scrollTo(0, 0);
              }}
            >
              <Icon size={16} />
              {label}
            </button>
          ))}
        </nav>
        <div className="demo-rail-foot">
          <small>{connection}</small>
        </div>
      </aside>
      <main className="workspace-main demo-main">
        {tab === "home" && <Home {...{ data, mutate }} />}
        {tab === "shared" && <Shared {...{ data, mutate }} />}
        {teacher && tab === "members" && (
          <>
            <h1>成员与邀请</h1>
            <InvitePanel {...{ data, mutate, server }} />
            <section className="demo-panel">
              <h2>课题授权</h2>
              {data.members.length ? (
                data.members.map((member) => (
                  <MemberRow
                    key={JSON.stringify([member.id, member.role, member.project_ids])}
                    {...{ member, data, mutate }}
                  />
                ))
              ) : (
                <p className="quiet">学生使用邀请后会显示在这里。</p>
              )}
            </section>
          </>
        )}
        {teacher && tab === "rules" && <Rules {...{ data, mutate }} />}
      </main>
    </div>
  );
}
