import { lazy, Suspense, useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { GraduationCap, Users, MonitorSmartphone, KeyRound, LockKeyhole, Moon, RefreshCw, Sun, TicketCheck } from "lucide-react";
import {
  desktop,
  devicesAt,
  message,
  previousServer,
  rememberDevice,
  request,
  serverAddress,
  useDemo,
  type Session,
} from "../lib/demo";
import { Dialog } from "../components/Dialog";
import "../styles/demo.css";
import "../styles/demo-accounts.css";

const Workspace = lazy(() => import("./DemoWorkspace"));

function Brand() {
  return (
    <span className="wordmark">
      <svg width="25" height="26" viewBox="0 0 26 27" aria-hidden="true" fill="none">
        <path
          d="m2 4 16-2 6 3v18l-16 2-6-3Z"
          fill="var(--color-paper-2)"
          stroke="currentColor"
          strokeLinejoin="round"
        />
        <path d="M2.5 4.5 8 7v17.5l-5.5-3Z" fill="currentColor" />
        <path d="M8 7 24 5M5 4l5 2" stroke="currentColor" />
        <path
          d="m10 21 4.4-12 2.6-.3 5 10.8-3.5.4-1.1-2.8-4.4.5-1 3.2Zm3.6-5.1 3-.4-1.6-4Z"
          fill="currentColor"
          fillRule="evenodd"
        />
      </svg>
      Atlas
    </span>
  );
}

function Theme() {
  const [dark, setDark] = useState(document.documentElement.dataset.theme === "dark");
  const title = dark ? "切换浅色" : "切换深色";
  return (
    <button
      className="btn icon"
      title={title}
      aria-label={title}
      onClick={() => {
        const theme = dark ? "light" : "dark";
        document.documentElement.dataset.theme = theme;
        setDark(!dark);
        try {
          localStorage.setItem("atlas.theme", theme);
        } catch {
          /* This visit only. */
        }
      }}
    >
      {dark ? <Sun size={17} /> : <Moon size={17} />}
    </button>
  );
}

type StudentFlow = "account" | "device" | "join" | "reset";

function Login({
  invitation,
  notice,
  enter,
}: {
  invitation: string;
  notice: string;
  enter: (session: Session) => void;
}) {
  const [address, setAddress] = useState(previousServer);
  const [student, setStudent] = useState(!!invitation || localStorageSafe() === "student");
  function localStorageSafe() {
    try { return localStorage.getItem("atlas.demo.role"); } catch { return null; }
  }
  const [code, setCode] = useState(invitation);
  const [name, setName] = useState("");
  const [username, setUsername] = useState("");
  const [joinUsername, setJoinUsername] = useState<string | null>(null);
  const [flow, setFlow] = useState<StudentFlow>(() =>
    invitation ? "join" : devicesAt(address).length ? "device" : "account",
  );
  const [choice, setChoice] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");
  const access = useRef<HTMLInputElement>(null);
  const resetCode = useRef<HTMLInputElement>(null);
  let server = "";
  try {
    server = serverAddress(address);
  } catch {
    /* Report on submit. */
  }
  const devices = devicesAt(server);
  const saved = devices.find((d) => d.name === choice) ?? devices[0];
  const mode = !student ? "teacher" : flow === "device" && !saved ? "account" : flow;
  const creating = mode === "join" || mode === "reset";
  const titles = {
    teacher: "进入教师空间", account: "进入学生空间", device: "进入学生空间",
    join: "加入课题组", reset: "重置学生密码",
  };
  const actions = {
    teacher: "进入工作台", account: "登录", device: "解锁",
    join: "使用邀请进入", reset: "重置密码",
  };
  function clearCredentials() {
    setError("");
    setSuccess("");
    if (access.current) access.current.value = "";
    if (resetCode.current) resetCode.current.value = "";
  }
  function switchFlow(next: StudentFlow) {
    clearCredentials();
    setFlow(next);
  }
  function switchRole(next: boolean) {
    if (next === student) return;
    setStudent(next);
    clearCredentials();
  }

  function paste(value: string) {
    setError("");
    if (!value.includes("://")) {
      setCode(value.trim());
      return;
    }
    try {
      const link = new URL(value.trim());
      const invite = new URLSearchParams(link.hash.slice(1)).get("invite");
      if (!invite) throw new Error("链接中缺少邀请码。");
      link.hash = "";
      const target = serverAddress(link.href);
      if (desktop && server && target !== server)
        throw new Error("邀请来自其他服务器。请先核对并修改服务器地址。");
      if (desktop && !server) {
        setAddress(target);
        if (access.current) access.current.value = "";
      }
      setCode(invite);
    } catch (e) {
      setCode("");
      setError(message(e));
    }
  }

  async function login(event: React.FormEvent) {
    event.preventDefault();
    if (busy) return;
    const key = access.current?.value.trim() || "";
    if (access.current) access.current.value = "";
    setError("");
    setSuccess("");
    setBusy(true);
    try {
      const url = serverAddress(address);
      if (!key) throw new Error("请填写登录凭据。");
      if ((mode === "account" || mode === "reset") && !username.trim()) throw new Error("请填写用户名。");
      if (mode === "join" && (!code.trim() || !name.trim())) throw new Error("请填写邀请和姓名。");
      if (mode === "reset") {
        const updated = await request<{ username: string }>(
          { server: url, token: "" }, "account/reset",
          { username: username.trim(), code: resetCode.current?.value.trim(), key },
        );
        switchFlow("account");
        setUsername(updated.username);
        setSuccess("密码已重置，所有设备已退出。请用新密码登录。");
        return;
      }
      const payload = {
        teacher: { key },
        account: { key, username: username.trim() },
        device: { key, device: saved?.device, name: saved?.name },
        join: { key, name: name.trim(), username: joinUsername?.trim() || name.trim(), invite: code.trim() },
      }[mode];
      const result = await request<{ id: string; name: string; role: string; token?: string; device?: string; username?: string }>(
        { server: url, token: "" }, "login", payload,
      );
      if (!result.id || (desktop && !result.token)) throw new Error("请刷新页面并检查服务端版本。");
      try {
        if (student || desktop) localStorage.setItem("atlas.demo.server", url);
        localStorage.setItem("atlas.demo.role", result.role);
        if (result.role === "student" && result.device) {
          // Device labels are local. Never replace an older namesake's only credential.
          let label = mode === "device" ? saved.name : result.name;
          if (devices.some(d => d.name === label && d.device !== result.device)) {
            const base = result.name + " · " + result.username;
            label = base;
            for (let i = 2; devices.some(d => d.name === label); i++) label = base + " (" + i + ")";
          }
          rememberDevice(url, { name: label, device: result.device });
        }
      } catch { /* Account login also works without local storage. */ }
      enter({ server: url, token: result.token || "", memberId: result.id });
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="demo-login">
      <header className="action-row spread">
        <Brand />
        <Theme />
      </header>
      <aside className="demo-front">
        <div className="demo-cover">
          <svg
            viewBox="0 0 450 320"
            aria-hidden="true"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
          >
            <ellipse cx="222" cy="269" rx="155" ry="17" fill="var(--demo-line)" stroke="none" />
            <path d="M77 216 206 171 357 222 227 276Z" fill="var(--color-paper-2)" />
            <path d="M77 216v14l150 53 130-53v-8M227 276v7" fill="var(--demo-tint)" />
            <path d="m88 205 112-42 146 49-119 48Z" fill="var(--color-action)" />
            <path d="M88 205v9l139 51 119-46v-7m-119 48v5" fill="var(--color-paper-2)" />
            <path
              d="M89 202q50-16 126 12 52-36 132-5L246 168q-51-20-90-5-38-17-82-3Z"
              fill="var(--color-paper-2)"
            />
            <path
              d="M79 153q43-14 94 7 37-32 88-21l88 64q-77-26-125 16-59-37-140-24Z"
              fill="var(--color-paper-2)"
            />
            <path
              d="m173 160 51 59M91 163q37-7 71 5m-70 6q37-7 75 5m-69 6q30-4 62 4m63 16q46-33 95-17m-103 10q46-33 93-17"
              strokeWidth="1.3"
            />
            <path
              d="m257 203 23-8 12 39-14-5-9 12Z"
              fill="var(--color-action)"
              stroke="var(--color-action)"
            />
            <g transform="rotate(-15 207 117)">
              <ellipse cx="207" cy="117" rx="136" ry="36" strokeDasharray="3 6" strokeWidth="1.5" />
              <circle cx="208" cy="110" r="58" fill="var(--demo-tint)" />
              <ellipse cx="208" cy="110" rx="27" ry="58" />
              <ellipse cx="208" cy="110" rx="58" ry="23" />
              <path d="M150 110h116m-58-58v116m-44-94q45 26 88 0m-88 72q45-26 88 0" strokeWidth="1.5" />
              <path d="M71 117c0 48 272 48 272 0" />
              <circle cx="312" cy="141" r="6" fill="currentColor" />
            </g>
            <path
              d="m318 23 4 16 16 4-16 4-4 16-4-16-16-4 16-4Z"
              fill="var(--color-action)"
              stroke="var(--color-action)"
            />
            <path d="M109 51v20m-10-10h20m231 80v18m-9-9h18M48 173v12m-6-6h12m77-160v10m-5-5h10" />
          </svg>
          <strong>Atlas 研究助手</strong>
          <p>和课题组一起读文献、梳理进展、讨论下一步。</p>
        </div>
      </aside>
      <main className="stack">
        <h1>{titles[mode]}</h1>
        <div className="demo-role" role="group" aria-label="选择身份">
          <button disabled={busy} aria-pressed={!student} onClick={() => switchRole(false)}>
            <Users size={17} />教师
          </button>
          <button disabled={busy} aria-pressed={student} onClick={() => switchRole(true)}>
            <GraduationCap size={18} />学生
          </button>
        </div>
        <form autoComplete="off" className="stack" onSubmit={login}>
          {(success || notice) && <p role="status">{success || notice}</p>}
          {desktop && (
            <label className="field-group">
              服务器地址（HTTPS）
              <input
                className="input"
                type="url"
                required
                disabled={busy}
                value={address}
                placeholder="https://"
                onChange={(event) => {
                  setAddress(event.target.value);
                  setChoice("");
                  setCode("");
                  setUsername("");
                  clearCredentials();
                }}
              />
            </label>
          )}
          {mode === "device" && (
            <label className="field-group">
              本机身份
              <select
                aria-label="本机身份"
                className="select"
                disabled={busy}
                value={saved?.name ?? ""}
                onChange={(event) => {
                  if (event.target.value) {
                    setChoice(event.target.value);
                    clearCredentials();
                  } else switchFlow("join");
                }}
              >
                {devices.map((d) => (
                  <option key={d.name} value={d.name}>
                    {d.name}
                  </option>
                ))}
                <option value="">使用新邀请</option>
              </select>
            </label>
          )}
          {mode === "join" && (
            <>
              {invitation && code === invitation ? (
                <div className="demo-note action-row">
                  <TicketCheck size={17} />
                  已读取一次性邀请码
                  <button type="button" className="btn subtle" disabled={busy} onClick={() => setCode("")}>
                    更换
                  </button>
                </div>
              ) : (
                <label className="field-group">
                  邀请链接或邀请码
                  <input
                    className="input"
                    type="password"
                    required
                    autoComplete="off"
                    value={code}
                    disabled={busy}
                    onChange={(event) => paste(event.target.value)}
                    placeholder="粘贴邀请链接或一次性邀请码"
                  />
                  <small>请使用教师发给你的一次性邀请。</small>
                </label>
              )}
              <label className="field-group">
                姓名
                <input
                  className="input"
                  required
                  maxLength={48}
                  value={name}
                  disabled={busy}
                  onChange={(event) => setName(event.target.value)}
                  placeholder="用于师生识别"
                />
              </label>
              <label className="field-group">
                用户名
                <input
                  className="input"
                  autoComplete="username"
                  autoCapitalize="none"
                  spellCheck={false}
                  maxLength={48}
                  value={joinUsername ?? name}
                  disabled={busy}
                  onChange={(event) => setJoinUsername(event.target.value)}
                  placeholder="默认使用姓名"
                />
                <small>换设备时用它登录。默认使用姓名，重名时可以修改。</small>
              </label>
            </>
          )}
          {(mode === "account" || mode === "reset") && (
            <label className="field-group">
              用户名
              <input
                className="input"
                autoComplete="username"
                autoCapitalize="none"
                spellCheck={false}
                required
                maxLength={48}
                disabled={busy}
                value={username}
                onChange={(event) => setUsername(event.target.value)}
                placeholder="输入用户名"
              />
              {mode === "reset" && <small>填写原用户名。旧账号还没有用户名时，在这里设置一个。</small>}
            </label>
          )}
          {mode === "reset" && (
            <label className="field-group">
              一次性重置码
              <input
                ref={resetCode}
                className="input"
                type="password"
                autoComplete="one-time-code"
                required
                maxLength={64}
                disabled={busy}
                placeholder="输入教师提供的重置码"
              />
              <small>请联系教师核对身份并领取重置码，15 分钟内有效。</small>
            </label>
          )}
          <label className="field-group">
            {!student ? "教师密钥" : mode === "reset" ? "新密码" : creating ? "设置个人密码" : "个人密码"}
            <input
              key={mode}
              ref={access}
              className="input"
              type="password"
              required
              maxLength={256}
              disabled={busy}
              minLength={student ? 8 : 1}
              autoComplete={creating ? "new-password" : "current-password"}
              placeholder={!student ? "输入教师密钥" : creating ? "至少 8 位" : "输入个人密码"}
            />
          </label>
          {error && <p role="alert">{error}</p>}
          <button type="submit" className="btn btn--primary" disabled={busy}>
            <KeyRound size={16} />
            {busy ? "正在连接…" : actions[mode]}
          </button>
          {mode === "teacher" && <small>电脑和手机共用同一把教师密钥，研究记录同步更新。</small>}
          {mode === "device" && <small>解锁后可在「登录设备」里查看或设置用户名。</small>}
          {mode === "reset" && <small>重置后所有设备会退出，原来的课题和研究记录会保留。</small>}
        </form>
        {student && (
          <nav className="demo-account-links" aria-label="学生登录方式">
            {mode !== "account" && (
              <button className="btn subtle" disabled={busy} onClick={() => switchFlow("account")}>
                {mode === "device" ? "用用户名登录" : "返回登录"}
              </button>
            )}
            {mode === "account" && devices.length > 0 && (
              <button className="btn subtle" disabled={busy} onClick={() => switchFlow("device")}>本机身份解锁</button>
            )}
            {(mode === "account" || mode === "device") && (
              <>
                <button className="btn subtle" disabled={busy} onClick={() => switchFlow("join")}>使用邀请加入</button>
                <button className="btn subtle" disabled={busy} onClick={() => switchFlow("reset")}>忘记密码</button>
              </>
            )}
          </nav>
        )}
      </main>
    </div>
  );
}

function Connected({
  session,
  lock,
  logout,
}: {
  session: Session;
  logout: () => void;
  lock: (reason: string) => void;
}) {
  const { data, error, streaming, refresh, mutate } = useDemo(session, lock);
  const role = data?.me.role;
  const [manage, setManage] = useState(false);
  const [ending, setEnding] = useState(false);
  const [outcome, setOutcome] = useState("");
  const currentUsername = (data?.me as { username?: string | null } | undefined)?.username;
  const [usernameDraft, setUsernameDraft] = useState("");
  const [savingUsername, setSavingUsername] = useState(false);
  async function endOthers() {
    setEnding(true);
    try {
      const result = await mutate("logout-others", {}) as {count: number};
      setOutcome("已退出其他 " + result.count + " 个会话。");
    } catch (e) { setOutcome(message(e)); } finally { setEnding(false); }
  }
  const loading = (
    <p className="state-panel" role="status">
      正在打开研究空间…
    </p>
  );
  return (
    <>
      <header className="demo-top action-row">
        <Brand />
        {data && (
          <span className="trail-title">
            {data.me.name !== "教师" && data.me.name + " · "}
            {{ teacher: "教师", student: "学生", pending: "待授权", revoked: "已撤销" }[data.me.role]}
          </span>
        )}
        <div className="page-tools">
          {data && <small>{data.mode === "mock" ? "演示空间" : "研究空间"}</small>}
          <button className="btn icon" title="刷新" aria-label="刷新" onClick={() => void refresh()}>
            <RefreshCw size={16} />
          </button>
          {data && <button className="btn icon" title="登录设备" aria-label="登录设备" onClick={() => {
            setOutcome(""); setUsernameDraft(currentUsername || ""); setManage(true);
          }}><MonitorSmartphone size={17}/></button>}
          <Theme />
          <button className="btn subtle" aria-label="退出" title="退出并保留本机身份" onClick={logout}>
            <LockKeyhole size={15} />
            退出
          </button>
        </div>
      </header>
      {manage && data && <Dialog title="登录设备" close={() => setManage(false)} busy={ending}>
        <div className="project-fields">
          <p>当前身份有 {data.session_count} 个有效会话。每次登录有效 12 小时。</p>
          <small>退出其他会话后，本机仍会保留登录，其他设备需要重新登录。</small>
          {outcome && <p role="status">{outcome}</p>}
          <button className="btn" disabled={ending || data.session_count < 2} onClick={endOthers}>
            退出其他会话
          </button>
          {role === "student" && (
            <>
              <label className="field-group">
                用户名
                <input
                  className="input"
                  autoComplete="username"
                  autoCapitalize="none"
                  spellCheck={false}
                  maxLength={48}
                  value={usernameDraft}
                  disabled={savingUsername || !!currentUsername}
                  placeholder="设置跨设备登录名"
                  onChange={(event) => setUsernameDraft(event.target.value)}
                />
                <small>{currentUsername ? "用于在其他设备登录当前学生身份。" : "设置后可在其他设备登录当前学生身份。"}</small>
              </label>
              {!currentUsername && <button
                className="btn"
                disabled={savingUsername || !usernameDraft.trim() || usernameDraft.trim() === currentUsername}
                onClick={async () => {
                  setSavingUsername(true);
                  setOutcome("");
                  try {
                    await mutate("account/username", { username: usernameDraft.trim() });
                    setOutcome("用户名已保存。");
                  } catch (e) {
                    setOutcome(message(e));
                  } finally {
                    setSavingUsername(false);
                  }
                }}
              >
                保存用户名
              </button>}
            </>
          )}
          <button className="btn btn--primary" disabled={ending} onClick={() => setManage(false)}>完成</button>
        </div>
      </Dialog>}
      {error && (
        <p className="warning" role="alert">
          {error} 正在重连…
        </p>
      )}
      {!data ? (
        !error && loading
      ) : role === "revoked" || role === "pending" ? (
        <main className="workspace-main">
          <h1>{role === "revoked" ? "访问权限已撤销" : "尚未分配课题"}</h1>
          <p>请联系教师调整授权。</p>
        </main>
      ) : (
        <Suspense fallback={loading}>
          <Workspace
            key={data.me.id + role}
            data={data}
            mutate={mutate}
            server={session.server}
            connection={error ? "正在重连" : streaming ? "实时更新" : "定时刷新"}
          />
        </Suspense>
      )}
    </>
  );
}

export function DemoApp({ initialInvite }: { initialInvite: string }) {
  const [session, setSession] = useState<Session>();
  const [invite, setInvite] = useState(initialInvite);
  const [notice, setNotice] = useState("");
  const [restoring, setRestoring] = useState(!desktop && !initialInvite);
  const [leaving, setLeaving] = useState(false);
  const lock = useCallback((reason: string) => {
    setSession(undefined);
    setNotice(reason);
  }, []);
  const logout = useCallback(async () => {
    if (!session) return;
    setLeaving(true);
    lock("");
    try {
      await request(session, "logout", {});
      setNotice("已退出当前设备。");
    } catch (e) {
      setNotice("本机已锁定，服务端退出未确认。" + message(e));
    } finally {
      setLeaving(false);
    }
  }, [lock, session]);
  useEffect(() => {
    if (desktop || initialInvite) return;
    const server = previousServer();
    let active = true;
    void request<{ id: string }>({ server, token: "" }, "session")
      .then(({id}) => {
        if (active) setSession({ server, token: "", memberId: id });
      })
      .catch(() => {
        /* An expired cookie leaves the login form visible. */
      }).finally(() => { if (active) setRestoring(false); });
    return () => {
      active = false;
    };
  }, [initialInvite]);
  useLayoutEffect(() => {
    function consume() {
      const value = new URLSearchParams(location.hash.slice(1)).get("invite");
      if (value === null) return;
      history.replaceState(history.state, "", location.pathname + location.search);
      setInvite(value);
      void logout();
    }
    consume();
    window.addEventListener("hashchange", consume);
    return () => window.removeEventListener("hashchange", consume);
  }, [logout]);
  return (
    <div className="demo-app">
      {restoring ? <p className="state-panel" role="status">正在打开研究空间…</p> : leaving ? (
        <p className="state-panel" role="status">
          正在退出…
        </p>
      ) : session ? (
        <Connected session={session} lock={lock} logout={logout} />
      ) : (
        <Login
          key={invite}
          invitation={invite}
          notice={notice}
          enter={(value) => {
            setInvite("");
            setSession(value);
          }}
        />
      )}
    </div>
  );
}
