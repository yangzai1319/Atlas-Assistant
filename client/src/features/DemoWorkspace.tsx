import { lazy, Suspense, useRef, useState } from "react";
import {
  Check,
  FileText,
  Clipboard,
  BookOpen,
  Folder,
  LayoutGrid,
  Search,
  ArrowUp,
  FlaskConical,
  PenLine,
  CalendarDays,
  FileSearch,
  CircleStop,
  ArrowRight,
  ChevronRight,
  CornerDownRight,
  ListChecks,
  NotebookPen,
  Layers,
  Inbox,
  MessageSquare,
  RotateCcw,
  Presentation,
  Share2,
  ShieldCheck,
  Users,
  X,
  type LucideIcon,
} from "lucide-react";
import { AutoTextarea } from "../components/AutoTextarea";
import { Dialog } from "../components/Dialog";
import { message, requestId, type DemoState, type Mutate, type Task, type Note } from "../lib/demo";

import DemoMembers from "./DemoMembers";
import DemoPlans, { PlanEditor } from "./DemoPlans";
import DemoReports from "./DemoReports";
import DemoImport from "./DemoImport";
import DemoNotes, { NoteEditor } from "./DemoNotes";
import DemoPreferences from "./DemoPreferences";
import { desktop } from "../lib/demo";
const RichContent = lazy(() => import("../components/RichContent").then((m) => ({ default: m.RichContent })));

type Panel = { data: DemoState; mutate: Mutate };
type Props = Panel & { server: string; connection: string };
const domains = {
  auto: "智能分派",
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
  cancelled: "已停止",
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

type TaskProps = Panel & { task: Task; ask: (task: Task, retry?: boolean) => void };
const domainIcons: Record<string, LucideIcon> = {
  paper: PenLine,
  literature: FileSearch,
  knowledge: BookOpen,
  presentation: Presentation,
  project: FlaskConical,
  admin: CalendarDays,
  weekly: FileText,
  auto: Layers,
};
function TaskCard({ task, data, mutate, ask }: TaskProps) {
  const [action, setAction] = useState<Action>();
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [plan, setPlan] = useState(false);
  const [note, setNote] = useState(false);
  const project = projectName(data, task.project_id);
  const own = task.owner_id === data.me.id;
  const running = task.status === "queued" || task.status === "running";
  const canManage =
    data.me.role === "teacher" &&
    !!task.project_id &&
    !running &&
    !task.unavailable &&
    task.status !== "cancelled";
  const date = new Date(task.created_at);
  const Icon = domainIcons[task.domain] || BookOpen;
  const previous = data.tasks.find((t) => t.id === task.parent_id);
  async function stop() {
    setBusy(true);
    setError("");
    try {
      await mutate("tasks/" + task.id + "/cancel", {});
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  async function copy() {
    try {
      await navigator.clipboard.writeText(task.result);
      setNotice("结果已复制");
    } catch {
      setError("请选中结果文字后手动复制。");
    }
  }
  return (
    <article className="demo-task">
      <div className="demo-task-head">
        <div>
          <span className={"demo-status demo-status--" + task.status}>
            {task.unavailable ? "资料已撤回" : statuses[task.status]}
          </span>
          <span className="demo-meta">
            <Icon size={14} />
            {domains[task.domain as keyof typeof domains] || task.domain}　{project}　{task.owner_name}
          </span>
        </div>
        <time dateTime={task.created_at}>
          {date.toLocaleString("zh-CN", {
            month: "numeric",
            day: "numeric",
            hour: "2-digit",
            minute: "2-digit",
          })}
        </time>
      </div>
      {previous && (
        <div className="demo-origin">
          <CornerDownRight size={14} />
          {previous.prompt.slice(0, 94)}
        </div>
      )}
      {task.prompt.length > 320 ? (
        <details className="demo-full-prompt">
          <summary>{task.prompt.slice(0, 120)}… <span>查看完整提问</span></summary>
          <p>{task.prompt}</p>
        </details>
      ) : <h3>{task.prompt}</h3>}
      {!!task.meeting_reports?.length && (
        <details className="demo-ref">
          <summary>组会周报来源（{task.meeting_reports.length}）</summary>
          {task.meeting_reports.map((rid,i) => {
            const report = data.reports.find(r => r.id === rid);
            return <p key={rid}>[周报{i+1}] {report ? report.owner_name + " · " + report.title + " v" + report.version : "请到周报页核对历史记录"}</p>;
          })}
        </details>
      )}
      {task.progress.length > 0 && (
        <details className="demo-steps" key={String(running)} open={running}>
          <summary>
            {running ? task.progress.at(-1) : "执行记录"} <small>{task.progress.length} 步</small>
          </summary>
          <ol className="demo-progress">
            {task.progress.map((step, index) => (
              <li key={index}>{step}</li>
            ))}
          </ol>
        </details>
      )}
      {task.result && (
        <div className="demo-result">
          {task.status === "failed" ||
          task.status === "cancelled" ||
          task.unavailable ||
          task.status === "review" ? (
            <p>{task.result}</p>
          ) : (
            <Suspense fallback={<p>{task.result}</p>}>
              <RichContent localOnly markdown={task.result} />
            </Suspense>
          )}
          {!task.unavailable && (!!task.sources?.length || !!task.rule_version) && (
            <details className="demo-ref">
              <summary>
                本次参考资料 {task.sources.length > 0 && "（" + task.sources.length + "）"}{" "}
                {task.rule_version && " 课题规则 v" + task.rule_version}
              </summary>
              {task.sources.map((s, i) => (
                <p key={s.id}>
                  [共享{i + 1}] {s.text}
                  {s.text.length === 120 ? "…" : ""}
                </p>
              ))}
            </details>
          )}
        </div>
      )}
      {task.reply && (
        <div className="demo-reply">
          <strong>教师回复</strong>
          <p>{task.reply}</p>
        </div>
      )}
      {!task.unavailable && (
        <div className="action-row task-actions">
          {own && (running || task.status === "review") && (
            <button className="btn" disabled={busy} onClick={stop}>
              <CircleStop size={15} />
              {running ? "停止任务" : "撤回申请"}
            </button>
          )}
          {own && ["done", "answered"].includes(task.status) && (
            <button className="btn" onClick={() => ask(task)}>
              <CornerDownRight size={15} />
              继续追问
            </button>
          )}
          {own && !!task.meeting_reports?.length && ["failed", "cancelled"].includes(task.status) && (
            <small>请到周报页重新选择组会材料。</small>
          )}
          {own && !task.meeting_reports?.length && ["failed", "cancelled"].includes(task.status) && (
            <button className="btn" onClick={() => ask(task, true)}>
              <RotateCcw size={15} />
              编辑后重试
            </button>
          )}
          {canManage && (
            <>
              <button
                className={task.status === "review" ? "btn btn--primary" : "btn subtle"}
                onClick={() => setAction("reply")}
              >
                <MessageSquare size={15} />
                {task.reply ? "修改回复" : "复核回复"}
              </button>
              <button className="btn subtle" onClick={() => setAction("share")}>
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
            </>
          )}
          {task.result && ["answered", "done"].includes(task.status) && (
            <button className="btn subtle" onClick={copy}>
              <Clipboard size={15} />
              复制结果
            </button>
          )}
          {task.result && ["answered", "done"].includes(task.status) && (
            <button className="btn subtle" onClick={() => setNote(true)}>
              <NotebookPen size={15} />存为笔记
            </button>
          )}
          {["answered", "done"].includes(task.status) && (
            <button className="btn subtle" onClick={() => setPlan(true)}>
              <ListChecks size={15} />
              加入计划
            </button>
          )}
          {notice && <small role="status">{notice}</small>}
          {error && <p role="alert">{error}</p>}
        </div>
      )}
      {note && !task.unavailable && (
        <NoteEditor data={data} mutate={mutate} projectId={task.project_id || ""} source={task} close={() => setNote(false)} />
      )}
      {plan && !task.unavailable && (
        <PlanEditor
          data={data}
          mutate={mutate}
          projectId={task.project_id || ""}
          source={task}
          close={() => setPlan(false)}
        />
      )}
    </article>
  );
}
const presets = [
  ["weekly", "整理周报", "整理以下进展、遇到的问题与下周计划，标记缺少证据的部分。\n"],
  ["literature", "比较文献", "比较以下文献的研究问题、方法、主要证据和局限。只使用给出的材料。\n"],
  ["presentation", "准备组会", "根据以下材料拟一份 5 分钟组会汇报提纲，标出需要补充的图表。\n"],
  ["project", "拆解计划", "把以下研究目标拆成按依赖排序的任务，每项给出验收条件。\n"],
];
type ScopeProps = Panel & { projectId: string; navigate: (tab: string) => void; initialNote?: Note };
function Home({ data, mutate, projectId, navigate, initialNote }: ScopeProps) {
  const teacher = data.me.role === "teacher";
  const [project, setProject] = useState(initialNote ? initialNote.project_id || "" : projectId || data.projects[0]?.id || "");
  const [domain, setDomain] = useState(project ? "auto" : "paper");
  const [prompt, setPrompt] = useState(initialNote ? "请根据这份笔记梳理重点和下一步。\n\n【" + initialNote.title + "】\n" + initialNote.body : "");
  const [parent, setParent] = useState<Task>();
  const [report, setReport] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [filter, setFilter] = useState("all");
  const [search, setSearch] = useState("");
  const [limit, setLimit] = useState(12);
  const input = useRef<HTMLTextAreaElement>(null);
  const attempt = useRef<{ payload: string; id: string } | null>(null);
  const missing = !!project && !data.projects.some((p) => p.id === project);
  const options = project ? Object.keys(domains) : personal;
  const tasks = data.tasks.filter((task) => !projectId || task.project_id === projectId);
  const active = tasks.filter((t) => ["running", "queued"].includes(t.status)).length;
  const review = tasks.filter((t) => t.status === "review").length;
  const reports = data.reports.filter(
    (r) => (!projectId || r.project_id === projectId) && r.status === (teacher ? "submitted" : "revise"),
  ).length;
  const query = search.trim().toLowerCase();
  const visible = tasks.filter(
    (t) =>
      (filter === "all" ||
        t.status === filter ||
        (filter === "active" && ["running", "queued"].includes(t.status)) ||
        (filter === "mine" && t.owner_id === data.me.id)) &&
      (!query ||
        [t.prompt, t.owner_name, t.result, t.reply, projectName(data, t.project_id)].some((v) =>
          v.toLowerCase().includes(query),
        )),
  );
  function focus() {
    requestAnimationFrame(() => {
      input.current?.focus();
      input.current?.scrollIntoView({ block: "center" });
    });
  }
  function ask(task: Task, retry = false) {
    setError("");
    setParent(retry ? undefined : task);
    setProject(task.project_id || "");
    setDomain(task.domain);
    setReport(task.report_id);
    setPrompt(retry ? task.prompt : "");
    focus();
  }
  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (busy || missing || !options.includes(domain) || !prompt.trim()) return;
    setBusy(true);
    setError("");
    try {
      const body = {
        project_id: project || null,
        domain,
        prompt: prompt.trim(),
        parent_id: parent?.id || null,
        report_id: report,
      };
      const payload = JSON.stringify(body);
      if (attempt.current?.payload !== payload) attempt.current = { payload, id: requestId() };
      await mutate("tasks", { ...body, request_id: attempt.current.id });
      attempt.current = null;
      setPrompt("");
      setParent(undefined);
      setReport(null);
      setFilter("all");
      setSearch("");
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <header className="demo-heading">
        <h1>{projectId ? projectName(data, projectId) : teacher ? "研究工作台" : "我的研究"}</h1>
        <DemoPreferences data={data} mutate={mutate} />
      </header>
      <div className="demo-desk">
        <div className="demo-work">
          <form className="demo-composer" onSubmit={submit}>
            {(parent || report) && (
              <div className="demo-origin">
                <CornerDownRight size={15} />
                <span>{parent ? "追问　" + parent.prompt.slice(0, 80) : "重新预审周报"}</span>
                <button
                  type="button"
                  className="btn icon"
                  aria-label="结束追问"
                  onClick={() => {
                    setParent(undefined);
                    setReport(null);
                  }}
                >
                  <X size={16} />
                </button>
              </div>
            )}
            <AutoTextarea
              ref={input}
              className="textarea"
              aria-label="任务内容"
              placeholder={parent ? "接着上次的回答提问…" : "向 Atlas 提问，或粘贴材料开始分析…"}
              rows={3}
              required
              value={prompt}
              maxLength={10000}
              disabled={busy}
              onChange={(e) => setPrompt(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && !e.nativeEvent.isComposing) {
                  e.preventDefault();
                  e.currentTarget.form?.requestSubmit();
                }
              }}
            />
            <div className="demo-compose-bar">
              <DemoImport
                maxChars={Math.max(0, 10000 - prompt.length - (prompt ? 2 : 0))}
                disabled={busy}
                onInsert={(text) => setPrompt((current) => (current ? current + "\n\n" + text : text).slice(0, 10000))}
              />
              <select
                aria-label="任务范围"
                className="select"
                value={project}
                disabled={busy || !!parent || !!report || !!projectId}
                onChange={(e) => {
                  setProject(e.target.value);
                  if (!e.target.value && !personal.includes(domain)) setDomain("paper");
                }}
              >
                {missing && (
                  <option disabled value={project}>
                    请重选课题
                  </option>
                )}
                {data.projects.map((p) => (
                  <option value={p.id} key={p.id}>
                    {p.name}
                  </option>
                ))}
                <option value="">个人任务</option>
              </select>
              <select
                aria-label="任务类型"
                className="select"
                value={domain}
                disabled={busy || !!parent || !!report}
                onChange={(e) => setDomain(e.target.value)}
              >
                {options.map((id) => (
                  <option key={id} value={id}>
                    {domains[id as keyof typeof domains]}
                  </option>
                ))}
              </select>
              <button
                title="Ctrl + Enter"
                className="btn btn--primary"
                disabled={busy || missing || !prompt.trim()}
              >
                <ArrowUp size={17} />
                {busy ? "提交中…" : parent ? "追问" : "开始任务"}
              </button>
            </div>
            {error && <p role="alert">{error}</p>}
          </form>
          <div className="demo-presets">
            {parent && !prompt ? (
              <>
                {["按原文核对数字和引用，标出仍缺证据的地方。", "精简为三条要点，保留关键条件。", "整理成下一步行动和完成条件。"].map((text,i) => (
                  <button key={text} type="button" className="btn subtle" onClick={() => {setPrompt(text);focus();}}>
                    {["复核证据","精简回答","拆解下一步"][i]}
                  </button>
                ))}
              </>
            ) : prompt || report ? (
              <small>
                {project
                  ? teacher
                    ? "课题内的任务可选择片段共享"
                    : "本课题教师可以查看任务"
                  : "个人任务仅自己可见"}
                　{prompt.length} / 10000
              </small>
            ) : (
              presets
                .filter(([id]) => options.includes(id))
                .map(([id, label, value]) => {
                  const Icon = domainIcons[id];
                  return (
                    <button
                      className="btn subtle"
                      key={id}
                      onClick={() => {
                        setDomain(id);
                        setPrompt(value);
                        focus();
                      }}
                    >
                      <Icon size={15} />
                      {label}
                    </button>
                  );
                })
            )}
          </div>
          <div className="demo-section-head">
            <h2>
              任务记录 <small>{visible.length}</small>
            </h2>
            <label className="demo-search">
              <Search size={15} />
              <input
                type="search"
                aria-label="搜索任务"
                placeholder="搜索任务或成员"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
            </label>
          </div>
          <div className="demo-filters" role="group" aria-label="按任务状态筛选">
            {Object.entries({
              all: "全部",
              mine: "我的",
              active: "进行中",
              review: "待复核",
              ...Object.fromEntries(
                ["done", "answered", "failed", "cancelled"].map((k) => [k, statuses[k as Task["status"]]]),
              ),
            }).map(([key, label]) => (
              <button
                key={key}
                aria-pressed={filter === key}
                onClick={() => {
                  setFilter(key);
                  setLimit(12);
                }}
              >
                {label}
              </button>
            ))}
          </div>
          {visible.slice(0, limit).map((task) => (
            <TaskCard key={task.id} {...{ task, data, mutate, ask }} />
          ))}
          {visible.length > limit && (
            <button className="btn" onClick={() => setLimit(limit + 12)}>
              显示更多
            </button>
          )}
          {!visible.length && (
            <div className="demo-blank">
              <Inbox size={27} />
              <strong>{query || filter !== "all" ? "没有匹配的任务" : "还没有研究任务"}</strong>
              {query || filter !== "all" ? (
                <button
                  className="btn subtle"
                  onClick={() => {
                    setFilter("all");
                    setSearch("");
                  }}
                >
                  清除筛选
                </button>
              ) : (
                <span>在上方输入问题，或选择一个研究模板。</span>
              )}
            </div>
          )}
        </div>
        <aside className="demo-today">
          <h2>{teacher ? "待处理" : "我的进度"}</h2>
          <button
            onClick={() => {
              setSearch("");
              setFilter("review");
            }}
          >
            <ListChecks size={17} />
            待教师复核 <b>{review}</b>
            <ChevronRight size={15} />
          </button>
          <button onClick={() => navigate("reports")}>
            <FileText size={17} />
            {teacher ? "待审周报" : "待修订周报"} <b>{reports}</b>
            <ChevronRight size={15} />
          </button>
          <button
            onClick={() => {
              setSearch("");
              setFilter("active");
            }}
          >
            <Layers size={17} />
            进行中 <b>{active}</b>
            <ChevronRight size={15} />
          </button>
          <h2>个人空间</h2>
          <button onClick={() => navigate("plans")}>
            <CalendarDays size={17} />个人待办
            <b>{data.plans.filter(p => !p.done && (!projectId || p.project_id === projectId)).length}</b>
            <ChevronRight size={15} />
          </button>
          <button onClick={() => navigate("notes")}>
            <NotebookPen size={17} />个人资料
            <b>{data.notes.filter(n => !projectId || n.project_id === projectId).length}</b>
            <ChevronRight size={15} />
          </button>
          <h2>课题空间</h2>
          <button onClick={() => navigate("shared")}>
            <Share2 size={17} />
            共享资料<b>{data.shares.filter((s) => !projectId || s.project_id === projectId).length}</b>
            <ChevronRight size={15} />
          </button>
          {teacher ? (
            <button onClick={() => navigate("members")}>
              <Users size={17} />
              管理成员
              <b>
                {
                  data.members.filter(
                    (m) => m.role === "student" && (!projectId || m.project_ids.includes(projectId)),
                  ).length
                }
              </b>
              <ChevronRight size={15} />
            </button>
          ) : (
            <button onClick={() => navigate("reports")}>
              <PenLine size={17} />
              写周报
              <ArrowRight size={16} />
            </button>
          )}
        </aside>
      </div>
    </>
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
      <header className="demo-heading">
        <h1>课题规则</h1>
      </header>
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
      <header className="demo-heading">
        <h1>课题共享</h1>
      </header>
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
        <p className="state-panel">教师选择共享的资料会出现在这里。</p>
      )}
    </>
  );
}

export default function DemoWorkspace({ data, mutate, server, connection }: Props) {
  const [tab, setTab] = useState("home");
  const [noteId, setNoteId] = useState("");
  const [selection, setSelection] = useState("");
  const projectId = data.projects.some((p) => p.id === selection) ? selection : "";
  const teacher = data.me.role === "teacher";
  const projects = data.projects.filter((p) => !projectId || p.id === projectId);
  const filtered = {
    ...data,
    projects,
    shares: data.shares.filter((s) => !projectId || s.project_id === projectId),
    rules: data.rules.filter((r) => !projectId || r.project_id === projectId),
  };
  const reports = data.reports.filter(
    (r) => (!projectId || r.project_id === projectId) && r.status === (teacher ? "submitted" : "revise"),
  ).length;
  const items: [string, string, string, LucideIcon, number?][] = [
    ["home", "工作台", "首页", LayoutGrid],
    ["notes", "个人资料库", "资料", NotebookPen],
    ["reports", "周报与反馈", "周报", FileText, reports],
    ["shared", "课题共享", "共享", Share2],
    ["plans", "个人计划", "计划", ListChecks,
      data.plans.filter((p) => !p.done && (!projectId || p.project_id === projectId)).length],
  ];
  if (teacher)
    items.push(
      ["members", "成员与邀请", "成员", Users],
      ["rules", "课题规则", "规则", ShieldCheck, data.rules.filter((r) => r.status === "pending").length],
    );
  function navigate(id: string) {
    setNoteId("");
    setTab(id);
    window.scrollTo(0, 0);
  }
  return (
    <div className="demo-shell">
      <aside className="demo-rail">
        <div className="demo-rail-head">{teacher ? "教师空间" : "学生空间"}</div>
        <nav aria-label="研究空间">
          {items.map(([id, label, short, Icon, count]) => (
            <button
              key={id}
              className="rail-row"
              aria-label={label}
              aria-current={tab === id ? "page" : undefined}
              onClick={() => navigate(id)}
            >
              <Icon size={18} />
              <span>{label}</span>
              <span className="demo-compact">{short}</span>
              {!!count && <small>{count}</small>}
            </button>
          ))}
        </nav>
        <div className="demo-rail-projects">
          <div className="demo-rail-head">我的课题</div>
          <button className="rail-row" aria-pressed={!projectId} onClick={() => setSelection("")}>
            <Layers size={16} />
            全部课题
          </button>
          {data.projects.map((p) => (
            <button
              key={p.id}
              className="rail-row"
              aria-pressed={projectId === p.id}
              onClick={() => {
                setSelection(p.id);
                if (tab === "members") navigate("home");
              }}
            >
              <Folder size={16} />
              <span>{p.name}</span>
            </button>
          ))}
        </div>
        <div className="demo-rail-foot">
          {teacher && !desktop && (
            <a href="/magpie/" target="_blank" rel="noreferrer" className="rail-row">
              <Layers size={16} />
              模型管理
              <ArrowRight size={14} />
            </a>
          )}
          <div className="demo-account">
            <span className="demo-avatar">{[...data.me.name][0]}</span>
            <div>
              <strong>{data.me.name}</strong>
              <small>{connection}</small>
            </div>
          </div>
        </div>
      </aside>
      <main className="workspace-main demo-main" key={projectId}>
        {tab !== "members" && (
          <select
            className="select demo-mobile-scope"
            aria-label="切换课题"
            value={projectId}
            onChange={(e) => setSelection(e.target.value)}
          >
            <option value="">全部课题</option>
            {data.projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        )}
        {tab === "home" && <Home {...{ data, mutate, projectId, navigate }}
          initialNote={data.notes.find(n => n.id === noteId && (!projectId || n.project_id === projectId))} />}
        {tab === "notes" && <DemoNotes {...{data, mutate, projectId}} onUse={(note) => {
          navigate("home");
          setNoteId(note.id);
        }} />}
        {tab === "reports" && <DemoReports {...{ data, mutate, projectId }} />}
        {tab === "shared" && <Shared data={filtered} mutate={mutate} />}
        {tab === "plans" && <DemoPlans {...{ data, mutate, projectId }} />}
        {teacher && tab === "members" && <DemoMembers {...{ data, mutate, projectId, server }} />}
        {teacher && tab === "rules" && <Rules data={filtered} mutate={mutate} />}
      </main>
    </div>
  );
}
