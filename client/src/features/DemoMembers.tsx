import { useRef, useState } from "react";
import { Check, Clipboard, FilePlus2, Link2, Clock3, KeyRound, Plus, UserPlus } from "lucide-react";
import { Dialog } from "../components/Dialog";
import { message, type DemoState, type Member, type Mutate } from "../lib/demo";

type Panel = { data: DemoState; mutate: Mutate };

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

function MemberRow({ member, data, mutate }: Panel & { member: Member }) {
  const username = (member as Member & { username?: string | null }).username;
  const [ids, setIds] = useState(member.project_ids);
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [reset, setReset] = useState<{ code: string; expires: number }>();
  const [resetCopied, setResetCopied] = useState(false);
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
      <strong>
        {member.name}
        {username && <small className="demo-member-username">@{username}</small>}
      </strong>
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
            <button
              className="btn"
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                setError("");
                setResetCopied(false);
                try {
                  const result = await mutate("members/" + member.id + "/reset-code", {}) as {
                    code: string; expires: number;
                  };
                  setReset(result);
                } catch (e) {
                  setError(message(e));
                } finally {
                  setBusy(false);
                }
              }}
            >
              <KeyRound size={15} />
              生成重置码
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
          {reset && (
            <Dialog title="学生密码重置码" busy={busy} close={() => setReset(undefined)}>
              <div className="project-fields demo-reset-code">
                <p>请先核对学生身份，再把下面的重置码通过安全渠道交给本人。</p>
                <output aria-label="学生重置码">{reset.code}</output>
                <small>
                  仅本次显示，{new Date(reset.expires * 1000).toLocaleTimeString("zh-CN", {
                    hour: "2-digit", minute: "2-digit",
                  })} 前有效。生成新码会让旧码立即失效。
                </small>
                {error && <p role="alert">{error}</p>}
                <div className="action-row">
                  <button
                    className="btn"
                    onClick={async () => {
                      try {
                        await navigator.clipboard.writeText(reset.code);
                        setResetCopied(true);
                      } catch {
                        setError("复制失败，请手动选择重置码。");
                      }
                    }}
                  >
                    {resetCopied ? <Check size={16} /> : <Clipboard size={16} />}
                    {resetCopied ? "已复制" : "复制重置码"}
                  </button>
                  <button className="btn btn--primary" onClick={() => setReset(undefined)}>完成</button>
                </div>
              </div>
            </Dialog>
          )}
        </>
      ) : (
        <small>{member.role === "revoked" ? "已撤销" : member.role === "teacher" ? "教师" : "未授权"}</small>
      )}
    </div>
  );
}

export default function InvitePanel({
  data,
  mutate,
  server,
  projectId,
}: Panel & { server: string; projectId: string }) {
  const [ids, setIds] = useState(projectId ? [projectId] : data.projects.slice(0, 1).map((p) => p.id));
  const [issued, setIssued] = useState<{ id: number; url: string }>();
  const [revoke, setRevoke] = useState<number>();
  const [add, setAdd] = useState(false);
  const open = (data.invitations || []).filter((i) => i.expires > Date.now() / 1000);
  const link = issued && open.some((i) => i.id === issued.id) ? issued.url : "";
  const active = data.members.filter((m) => m.role === "student");
  const revoked = data.members.filter((m) => m.role === "revoked");
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState(false);
  const [project, setProject] = useState("");
  const [error, setError] = useState("");
  const linkField = useRef<HTMLInputElement>(null);
  async function create() {
    setBusy(true);
    setError("");
    setCopied(false);
    setIssued(undefined);
    try {
      const result = (await mutate("invites", { project_ids: ids })) as { invite: string; id: number };
      if (!result.invite) throw new Error("服务器未返回邀请码。");
      setIssued({ id: result.id, url: server + "/#invite=" + encodeURIComponent(result.invite) });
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
      const added = (await mutate("projects", { name: project.trim() })) as { id: string };
      setIds([added.id]);
      setAdd(false);
      setIssued(undefined);
      setProject("");
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  async function withdraw(id: number) {
    setBusy(true);
    setError("");
    try {
      await mutate("invites/" + id, null);
      if (issued?.id === id) setIssued(undefined);
      setRevoke(undefined);
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <header className="demo-heading">
        <h1>成员与邀请</h1>
        <button
          className="btn"
          onClick={() => {
            setError("");
            setAdd(true);
          }}
        >
          <Plus size={16} />
          新建课题
        </button>
      </header>
      <div className="demo-invite-grid">
        <section className="demo-invite">
          <h2>
            <UserPlus size={19} />
            邀请学生
          </h2>
          <p>选择学生可以访问的课题</p>
          <ProjectChecks
            projects={data.projects}
            ids={ids}
            disabled={busy}
            setIds={(next) => {
              setIds(next);
              setIssued(undefined);
              setError("");
            }}
          />
          <div className="action-row">
            <button className="btn btn--primary" onClick={create} disabled={busy || !ids.length}>
              <Link2 size={16} />
              生成邀请链接
            </button>
            <small>24 小时有效，限用一次</small>
          </div>
          {link && (
            <div className="action-row demo-issued">
              <input
                className="input"
                readOnly
                aria-label="学生邀请链接"
                value={link}
                ref={linkField}
                onFocus={(e) => e.target.select()}
              />
              <button className="btn" onClick={copy}>
                {copied ? <Check size={16} /> : <Clipboard size={16} />}
                {copied ? "已复制" : "复制链接"}
              </button>
              <small>请将链接单独发给学生，加入时由学生设置个人密码。</small>
            </div>
          )}
        </section>
        <section className="demo-open">
          <h2>
            <Clock3 size={18} />
            待使用的邀请 <small>{open.length}</small>
          </h2>
          {open.length ? (
            open.map((item) => (
              <div className="demo-invite-item" key={item.id}>
                <div>
                  <strong>
                    {data.projects
                      .filter((p) => item.project_ids.includes(p.id))
                      .map((p) => p.name)
                      .join("、")}
                  </strong>
                  <small>
                    #{item.id}　
                    {new Date(item.expires * 1000).toLocaleString("zh-CN", {
                      month: "numeric",
                      day: "numeric",
                      hour: "2-digit",
                      minute: "2-digit",
                    })}{" "}
                    到期
                  </small>
                </div>
                <button
                  className="btn subtle"
                  disabled={busy}
                  onClick={() => {
                    setRevoke(item.id);
                    setError("");
                  }}
                >
                  撤销邀请
                </button>
              </div>
            ))
          ) : (
            <div className="demo-side-empty">
              <p>暂无待使用的链接</p>
              <small>学生加入后，你可以在下方调整课题权限。</small>
            </div>
          )}
        </section>
      </div>
      {error && !add && !revoke && <p role="alert">{error}</p>}
      <section className="demo-panel">
        <h2>
          成员权限 <small>{active.length} 名学生</small>
        </h2>
        <div className="demo-member-title">
          <span>姓名</span>
          <span>可访问的课题</span>
          <span>身份与操作</span>
        </div>
        <div className="demo-self">
          <strong>
            <span className="demo-avatar">{[...data.me.name][0]}</span>
            {data.me.name}（你）
          </strong>
          <span>全部 {data.projects.length} 个课题</span>
          <span className="demo-status demo-status--running">教师</span>
        </div>
        {active.map((member) => (
          <MemberRow key={member.id + JSON.stringify(member.project_ids)} {...{ member, data, mutate }} />
        ))}
        {revoked.length > 0 && (
          <details>
            <summary>已撤销授权（{revoked.length}）</summary>
            {revoked.map((member) => (
              <MemberRow key={member.id} {...{ member, data, mutate }} />
            ))}
          </details>
        )}
      </section>
      {add && (
        <Dialog
          title="新建课题"
          close={() => {
            setAdd(false);
            setError("");
          }}
          busy={busy}
        >
          <form className="project-fields" onSubmit={addProject}>
            <label className="field-group">
              课题名称
              <input
                className="input"
                required
                value={project}
                maxLength={80}
                placeholder="输入课题名称"
                disabled={busy}
                onChange={(e) => setProject(e.target.value)}
              />
            </label>
            {error && <p role="alert">{error}</p>}
            <button className="btn btn--primary" disabled={busy || !project.trim()}>
              <FilePlus2 size={16} />
              添加课题
            </button>
          </form>
        </Dialog>
      )}
      {revoke !== undefined && (
        <Dialog
          title="撤销邀请"
          close={() => {
            setRevoke(undefined);
            setError("");
          }}
          busy={busy}
        >
          <div className="project-fields">
            <p>邀请 #{revoke} 会立即失效，已加入的成员保留原权限。</p>
            {error && <p role="alert">{error}</p>}
            <button className="btn btn--danger" onClick={() => withdraw(revoke)} disabled={busy}>
              确认撤销
            </button>
          </div>
        </Dialog>
      )}
    </>
  );
}
