import { lazy, Suspense, useRef, useState, type FormEvent } from "react";
import { Dialog } from "../components/Dialog";
import DemoMeeting from "./DemoMeeting";
import { message, requestId, type DemoState, type Mutate, type Report, type Task } from "../lib/demo";

type Props = { data: DemoState; mutate: Mutate; projectId: string };
const RichContent = lazy(() => import("../components/RichContent").then((m) => ({ default: m.RichContent })));
type CurrentStatus = Exclude<Report["status"], "superseded">;
const reportStatuses = {
  submitted: "待教师审阅",
  revise: "待修订",
  accepted: "已确认",
  superseded: "历史版本",
};
const taskStatuses: Record<Task["status"], string> = {
  queued: "排队中",
  running: "预审中",
  done: "已完成",
  failed: "预审失败",
  cancelled: "已取消",
  review: "待教师复核",
  answered: "已回复",
};

function Feedback({ report, previous = false }: { report: Report; previous?: boolean }) {
  if (!report.feedback) return null;
  return (
    <div className="demo-reply">
      <p className="field-label">{previous ? "上次教师反馈" : "教师反馈"}</p>
      <p>{report.feedback}</p>
    </div>
  );
}

function ReportBody({ report }: { report: Report }) {
  return (
    <>
      <p>{report.progress}</p>
      {report.blockers && (
        <p className="report-detail">
          <strong>遇到的困难</strong>
          {report.blockers}
        </p>
      )}
      <p className="report-detail">
        <strong>下周计划</strong>
        {report.plan}
      </p>
      <Feedback report={report} />
    </>
  );
}

function ReportEditor({
  data,
  mutate,
  projectId,
  previous,
  close,
}: Props & {
  previous?: Report;
  close: () => void;
}) {
  const [project, setProject] = useState(previous?.project_id || projectId || data.projects[0]?.id || "");
  const [title, setTitle] = useState(previous?.title || "本周进展");
  const [progress, setProgress] = useState(previous?.progress || "");
  const [blockers, setBlockers] = useState(previous?.blockers || "");
  const [plan, setPlan] = useState(previous?.plan || "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const attempt = useRef<{ content: string; id: string } | null>(null);
  const validProject = data.projects.some((item) => item.id === project);
  const canSubmit = validProject && title.trim() && progress.trim() && plan.trim();

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !canSubmit) return;
    setBusy(true);
    setError("");
    try {
      const body = {
        project_id: project,
        title: title.trim(),
        progress: progress.trim(),
        blockers: blockers.trim(),
        plan: plan.trim(),
        ...(previous && { previous_id: previous.id }),
      };
      // A timeout may follow a committed submission. Reuse its ID until the payload changes.
      const content = JSON.stringify(body);
      if (attempt.current?.content !== content) attempt.current = { content, id: requestId() };
      await mutate("reports", { ...body, request_id: attempt.current.id });
      close();
    } catch (e) {
      setError(message(e));
      setBusy(false);
    }
  }

  return (
    <Dialog title={previous ? "修订周报" : "提交周报"} close={close} busy={busy}>
      <form className="report-form" onSubmit={submit}>
        {previous && <Feedback report={previous} previous />}
        <label className="field-group">
          所属课题
          <select
            className="select"
            value={project}
            disabled={busy || !!previous}
            onChange={(e) => setProject(e.target.value)}
          >
            {!validProject && (
              <option disabled value={project}>
                当前课题不可用
              </option>
            )}
            {data.projects.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </select>
        </label>
        <label className="field-group">
          标题
          <input
            className="input"
            required
            maxLength={200}
            value={title}
            disabled={busy}
            onChange={(e) => setTitle(e.target.value)}
          />
        </label>
        <label className="field-group">
          本周进展（必填）
          <textarea
            className="textarea"
            required
            rows={4}
            maxLength={10000}
            value={progress}
            disabled={busy}
            onChange={(e) => setProgress(e.target.value)}
            placeholder="完成了什么，有哪些证据？"
          />
        </label>
        <label className="field-group">
          遇到的困难和需要的帮助（选填）
          <textarea
            className="textarea"
            rows={3}
            maxLength={10000}
            value={blockers}
            disabled={busy}
            onChange={(e) => setBlockers(e.target.value)}
          />
        </label>
        <label className="field-group">
          下周计划（必填）
          <textarea
            className="textarea"
            required
            rows={3}
            maxLength={10000}
            value={plan}
            disabled={busy}
            onChange={(e) => setPlan(e.target.value)}
            placeholder="下一步做什么，如何验证？"
          />
        </label>
        {error && <p role="alert">{error}</p>}
        <button className="btn btn--primary" disabled={busy || !canSubmit}>
          {busy ? "正在提交…" : previous ? "提交修订" : "提交周报"}
        </button>
      </form>
    </Dialog>
  );
}

function ReportReview({ report, mutate, close }: { report: Report; mutate: Mutate; close: () => void }) {
  const [feedback, setFeedback] = useState(report.feedback || "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function review(decision: "revise" | "accepted") {
    if (busy || (decision === "revise" && !feedback.trim())) return;
    setBusy(true);
    setError("");
    try {
      await mutate("reports/" + report.id + "/review", { decision, feedback: feedback.trim() });
      close();
    } catch (e) {
      setError(message(e));
      setBusy(false);
    }
  }
  return (
    <Dialog title="审阅周报" close={close} busy={busy}>
      <div className="report-review">
        <p className="quiet">
          {report.owner_name} · v{report.version} · {report.title}
        </p>
        <ReportBody report={report} />
        <label className="field-group">
          给学生的反馈（退回时必填）
          <textarea
            className="textarea"
            rows={5}
            maxLength={10000}
            value={feedback}
            disabled={busy}
            onChange={(e) => setFeedback(e.target.value)}
            placeholder="请说明需要补充的内容或下一步建议"
          />
        </label>
        {error && <p role="alert">{error}</p>}
        <div className="action-row">
          <button className="btn" disabled={busy || !feedback.trim()} onClick={() => void review("revise")}>
            退回修订
          </button>
          <button className="btn btn--primary" disabled={busy} onClick={() => void review("accepted")}>
            确认周报
          </button>
        </div>
      </div>
    </Dialog>
  );
}

function PrecheckResult({ task, teacher }: { task: Task; teacher: boolean }) {
  return (
    <div className="demo-result report-precheck" aria-live="polite">
      <div className="demo-task-head">
        <strong className="field-label">AI 预审{teacher && "（仅自己可见）"}</strong>
        <span className={"demo-status demo-status--" + task.status}>{taskStatuses[task.status]}</span>
      </div>
      {task.progress.length > 0 && (
        <ol className="demo-progress">
          {task.progress.map((step, index) => (
            <li
              key={index}
              className={task.status === "running" && index === task.progress.length - 1 ? "is-current" : ""}
            >
              {step}
            </li>
          ))}
        </ol>
      )}
      {task.result &&
        (task.status === "done" || task.status === "answered" ? (
          <Suspense fallback={<p>{task.result}</p>}>
            <RichContent localOnly markdown={task.result} />
          </Suspense>
        ) : (
          <p role={task.status === "failed" ? "alert" : undefined}>{task.result}</p>
        ))}
    </div>
  );
}

function ReportCard({
  report,
  data,
  mutate,
  history,
  tasks,
  edit,
  review,
}: {
  report: Report;
  data: DemoState;
  mutate: Mutate;
  history: Report[];
  tasks: Map<string, Task>;
  edit: () => void;
  review: () => void;
}) {
  const teacher = data.me.role === "teacher";
  const project = data.projects.find((item) => item.id === report.project_id)?.name || "课题";
  const task = tasks.get(report.id);
  const canReview = teacher && report.status === "submitted";
  const canEdit = data.me.role === "student" && report.status === "revise";
  const [waitingFor, setWaitingFor] = useState<string>();
  const [error, setError] = useState("");
  const canStart = !task || task.status === "failed" || task.status === "cancelled";
  const waiting = waitingFor !== undefined && waitingFor === (task?.id ?? "");

  async function precheck() {
    if (!canStart || waiting) return;
    // mutate resolves before the refreshed task list reaches this row.
    setWaitingFor(task?.id ?? "");
    setError("");
    try {
      await mutate("tasks", {
        request_id: requestId(),
        project_id: report.project_id,
        domain: "weekly",
        report_id: report.id,
        prompt: "请根据这份周报列出已有证据、仍需补充之处和下一步建议。",
      });
    } catch (e) {
      setWaitingFor(undefined);
      setError(message(e));
    }
  }

  return (
    <article className="demo-report">
      <div className="demo-task-head">
        <div>
          <span className={"demo-status demo-status--" + report.status}>{reportStatuses[report.status]}</span>
          <span className="demo-meta">
            {project} · {report.owner_name} · v{report.version}
          </span>
        </div>
        <time className="demo-meta" dateTime={report.created_at}>
          {new Date(report.created_at).toLocaleDateString("zh-CN")}
        </time>
      </div>
      <h2>{report.title}</h2>
      <ReportBody report={report} />
      {task && <PrecheckResult task={task} teacher={teacher} />}
      {(canReview || canEdit || canStart) && (
        <div className="action-row">
          {canReview && (
            <button className="btn btn--primary" onClick={review}>
              审阅
            </button>
          )}
          {canEdit && (
            <button className="btn btn--primary" onClick={edit}>
              按反馈修订
            </button>
          )}
          {canStart && (
            <>
              <button className="btn" disabled={waiting} onClick={() => void precheck()}>
                {waiting ? "等待预审任务更新…" : task ? "重新预审" : "AI 预审"}
              </button>
              <span className="demo-meta">将本版周报交给模型{teacher && "，结果仅自己可见"}</span>
            </>
          )}
        </div>
      )}
      {error && canStart && <p role="alert">{error}</p>}
      {history.length > 0 && (
        <details className="report-history">
          <summary>历史版本（{history.length}）</summary>
          {history.map((version) => {
            const priorTask = tasks.get(version.id);
            return (
              <section className="demo-report" key={version.id}>
                <h3>
                  v{version.version} · {version.title}
                </h3>
                <time className="demo-meta" dateTime={version.created_at}>
                  {new Date(version.created_at).toLocaleDateString("zh-CN")}
                </time>
                <ReportBody report={version} />
                {priorTask && <PrecheckResult task={priorTask} teacher={teacher} />}
              </section>
            );
          })}
        </details>
      )}
    </article>
  );
}

function historyOf(report: Report, byId: Map<string, Report>) {
  const history: Report[] = [];
  let current = report;
  while (current.previous_id) {
    const previous = byId.get(current.previous_id);
    if (
      !previous ||
      previous.version >= current.version ||
      previous.owner_id !== report.owner_id ||
      previous.project_id !== report.project_id
    )
      break;
    history.push(previous);
    current = previous;
  }
  return history;
}

export default function DemoReports({ data, mutate, projectId }: Props) {
  const [editor, setEditor] = useState<Report | "new">();
  const [review, setReview] = useState<Report>();
  const [filter, setFilter] = useState<CurrentStatus | "all">("all");
  const teacher = data.me.role === "teacher";
  const priority = teacher ? "submitted" : "revise";
  const filters: (CurrentStatus | "all")[] = ["all", priority, teacher ? "revise" : "submitted", "accepted"];
  const reports = (data.reports || []).filter(
    (report) =>
      (!projectId || report.project_id === projectId) && (teacher || report.owner_id === data.me.id),
  );
  const byId = new Map(reports.map((report) => [report.id, report]));
  const tasks = new Map<string, Task>();
  for (const task of data.tasks) {
    if (!task.report_id || task.owner_id !== data.me.id) continue;
    const last = tasks.get(task.report_id);
    if (!last || Date.parse(task.created_at) > Date.parse(last.created_at)) tasks.set(task.report_id, task);
  }
  const current = reports.filter((report) => report.status !== "superseded");
  const visible = current
    .filter((report) => filter === "all" || report.status === filter)
    .sort(
      (a, b) =>
        Number(b.status === priority) - Number(a.status === priority) ||
        Date.parse(b.created_at) - Date.parse(a.created_at),
    );

  return (
    <>
      <div className="demo-section-head report-heading">
        <h1>周报与反馈</h1>
        {teacher && <DemoMeeting key={data.me.id} data={data} mutate={mutate} projectId={projectId} />}
        {data.me.role === "student" && (
          <button
            className="btn btn--primary"
            disabled={!data.projects.length}
            onClick={() => setEditor("new")}
          >
            提交周报
          </button>
        )}
      </div>
      <div className="demo-filters" role="group" aria-label="按周报状态筛选">
        {filters.map((id) => (
          <button key={id} aria-pressed={filter === id} onClick={() => setFilter(id)}>
            {id === "all" ? "全部" : reportStatuses[id]} ·{" "}
            {id === "all" ? current.length : current.filter((r) => r.status === id).length}
          </button>
        ))}
      </div>
      <div className="report-list">
        {visible.map((report) => (
          <ReportCard
            key={report.id}
            report={report}
            data={data}
            mutate={mutate}
            tasks={tasks}
            history={historyOf(report, byId)}
            edit={() => setEditor(report)}
            review={() => setReview(report)}
          />
        ))}
        {!visible.length && (
          <p className="state-panel">
            {!teacher && !data.projects.length
              ? "加入课题后即可提交周报。"
              : filter === "all"
                ? "还没有周报记录。"
                : "暂无符合筛选条件的周报。"}
          </p>
        )}
      </div>
      {editor && (
        <ReportEditor
          data={data}
          mutate={mutate}
          projectId={projectId}
          previous={editor === "new" ? undefined : editor}
          close={() => setEditor(undefined)}
        />
      )}
      {review && <ReportReview report={review} mutate={mutate} close={() => setReview(undefined)} />}
    </>
  );
}
