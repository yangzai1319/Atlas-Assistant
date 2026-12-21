import { lazy, Suspense, useCallback, useLayoutEffect, useRef, useState } from "react";
import { KeyRound, LockKeyhole, Moon, RefreshCw, Sun, TicketCheck } from "lucide-react";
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
import "../styles/demo.css";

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
  const [code, setCode] = useState(invitation);
  const [name, setName] = useState("");
  const [choice, setChoice] = useState<string | null>(invitation ? "" : null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const access = useRef<HTMLInputElement>(null);
  let server = "";
  try {
    server = serverAddress(address);
  } catch {
    /* Report on submit. */
  }
  const devices = devicesAt(server);
  const saved = choice === null ? devices[0] : devices.find((d) => d.name === choice);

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
      setChoice("");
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
    setBusy(true);
    try {
      const url = serverAddress(address);
      const identity = saved?.name || name.trim();
      if (!saved && !code.trim()) throw new Error("首次绑定需要一次性邀请。");
      if (!key || !identity) throw new Error("请填写姓名和访问密钥。");
      if (!saved && devices.some((d) => d.name === identity))
        throw new Error("本机已有同名身份。请从列表中选择，或换用不同的姓名。");
      // Verify local storage before consuming a single-use invitation.
      localStorage.setItem("atlas.demo.server", url);
      const result = await request<{ token: string; device: string }>({ server: url, token: "" }, "login", {
        key,
        name: identity,
        ...(saved ? { device: saved.device } : { invite: code.trim() }),
      });
      const { token, device } = result;
      if (typeof token !== "string" || !token || typeof device !== "string" || !device || token === device)
        throw new Error("登录响应缺少独立的设备凭据，请核对服务端版本。");
      rememberDevice(url, { name: identity, device });
      enter({ server: url, token });
    } catch (e) {
      setError(e instanceof DOMException ? "请允许本地存储以保留设备身份。" : message(e));
      setBusy(false);
    }
  }
  return (
    <div className="demo-login">
      <header className="action-row spread">
        <Brand />
        <Theme />
      </header>
      <main className="stack">
        <h1>{saved ? "解锁研究助手" : "加入研究空间"}</h1>
        <form autoComplete="off" className="stack" onSubmit={login}>
          {notice && <p role="status">{notice}</p>}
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
                  setChoice(null);
                  setCode("");
                  setError("");
                  if (access.current) access.current.value = "";
                }}
              />
            </label>
          )}
          {devices.length > 0 && (
            <label className="field-group">
              本机身份
              <select
                aria-label="本机身份"
                className="select"
                disabled={busy}
                value={saved?.name ?? ""}
                onChange={(event) => {
                  setChoice(event.target.value);
                  setError("");
                  setCode("");
                  setName("");
                  if (access.current) access.current.value = "";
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
          {!saved && (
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
                    placeholder="首次绑定请粘贴一次性邀请"
                  />
                  <small>教师首次使用部署时提供的链接，学生使用教师的邀请。</small>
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
            </>
          )}
          <label className="field-group">
            Demo 访问密钥
            <input
              ref={access}
              className="input"
              type="password"
              required
              maxLength={256}
              disabled={busy}
              autoComplete="new-password"
              placeholder="每次解锁时输入"
            />
          </label>
          {error && <p role="alert">{error}</p>}
          <button type="submit" className="btn btn--primary" disabled={busy}>
            <KeyRound size={16} />
            {busy ? "正在连接…" : saved ? "解锁" : "使用邀请进入"}
          </button>
          <small>本机保留设备身份。退出后需要重新输入密钥。</small>
        </form>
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
            {data.me.name} ·{" "}
            {{ teacher: "教师", student: "学生", pending: "待授权", revoked: "已撤销" }[data.me.role]}
          </span>
        )}
        <div className="page-tools">
          {data && <small>{data.mode === "mock" ? "模拟运行" : "Codex"}</small>}
          <button className="btn icon" title="刷新" aria-label="刷新" onClick={() => void refresh()}>
            <RefreshCw size={16} />
          </button>
          <Theme />
          <button className="btn subtle" title="退出并保留本机身份" onClick={logout}>
            <LockKeyhole size={15} />
            退出
          </button>
        </div>
      </header>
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
      setNotice("已退出，本机身份已保留。");
    } catch (e) {
      setNotice("本机已锁定，服务端退出未确认。" + message(e));
    } finally {
      setLeaving(false);
    }
  }, [lock, session]);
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
      {leaving ? (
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
