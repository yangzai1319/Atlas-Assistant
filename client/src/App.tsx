import { lazy, Suspense, useEffect, useMemo, useState } from "react";
import { Archive, BookOpen, CalendarDays, MessagesSquare, Moon, Settings2, Sun } from "lucide-react";
import { AtlasApi, loadServerConfig, saveServerConfig } from "./lib/api";
import { useWorkspace } from "./lib/useWorkspace";
import type { MediaAsset, ServerConfig } from "./lib/types";
import { Dialog } from "./components/Dialog";
import { DeskView } from "./features/DeskView";
import { InboxView } from "./features/InboxView";
import { OpsView } from "./features/OpsView";
import { ProjectsView } from "./features/ProjectsView";

const ReportsView = lazy(() => import("./features/ReportsView").then(m => ({ default: m.ReportsView })));
const MemoryView = lazy(() => import("./features/MemoryView").then(m => ({ default: m.MemoryView })));
const ChatView = lazy(() => import("./features/ChatView").then(m => ({ default: m.ChatView })));
const MediaView = lazy(() => import("./features/MediaView").then(m => ({ default: m.MediaView })));
const AutonomyView = lazy(() => import("./features/AutonomyView"));

const navigation = [
  ["desk", "今日案头", CalendarDays], ["projects", "课题与成员", BookOpen],
  ["chat", "对话", MessagesSquare], ["media", "资料与记忆", Archive],
] as const;

export function App() {
  const [config, setConfig] = useState(loadServerConfig);
  const api = useMemo(() => new AtlasApi(config), [config]);
  const [version, setVersion] = useState(0);
  return <Workspace api={api} key={version} connect={next => {
    saveServerConfig(next); setConfig(next); setVersion(v => v + 1);
  }}/>;
}

function Workspace({ api, connect }: {api: AtlasApi; connect: (next: ServerConfig) => void}) {
  const [dark, setDark] = useState(() => document.documentElement.dataset.theme === "dark");
  const [settings, setSettings] = useState(false);
  const [settingsError, setSettingsError] = useState("");
  const [photo, setPhoto] = useState<MediaAsset | null>(null);
  const [prefill, setPrefill] = useState("");
  const [route, setRoute] = useState(window.location.hash);
  useEffect(() => {
    function update() {
      setRoute(window.location.hash); setPhoto(null); setSettings(false);
      window.scrollTo(0, 0);
    }
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, []);
  const [path, section, view, item] = route.slice(1).split("/");
  const page = ["reports", "projects", "autonomy", "inbox", "chat", "memory", "media", "ops"].includes(path) ? path : "desk";
  const primary = ["reports", "inbox", "ops", "autonomy"].includes(page) ? "desk" : page === "memory" ? "media" : page;
  const data = useWorkspace(api, page);
  const { drafts, assets, snapshots, approvals, loading, issues, refresh, status, offline } = data;
  const warning = issues.find(label => label.includes("凭据")) ?? (offline ? "暂时连不上 Atlas，请检查连接设置。" :
    issues.length ? "暂时无法读取" + issues.join("、") : "");
  const openChat = (text: string, projectId?: string) => {
    setPrefill(text);
    window.location.hash = "chat/new" + (projectId ? "/" + projectId : "");
  };
  const chooseTheme = () => {
    const theme = dark ? "light" : "dark";
    document.documentElement.dataset.theme = theme;
    setDark(!dark);
    try { localStorage.setItem("atlas.theme", theme); } catch { /* preference lasts for this visit */ }
  };
  return <div className="atlas-shell">
    <header className="topbar">
      <div className="bar-content">
        <a className="brand" href="#desk" aria-label="Atlas 首页">
          <svg viewBox="0 0 32 32" fill="none" stroke="currentColor" strokeWidth="1.55" aria-hidden="true">
            <circle cx="16" cy="16" r="13.4"/>
            <g transform="rotate(28 16 16)"><ellipse cx="16" cy="16" rx="6.7" ry="13.4"/>
              <path d="M2.6 16h26.8M5 8.4q11 6 22 0M5 23.6q11-6 22 0"/></g>
          </svg>Atlas
        </a>
        <nav className="nav-tabs" aria-label="主导航">
          {navigation.map(([key, label, Icon]) => <a key={key} href={"#" + key}
            aria-current={key === primary ? "page" : undefined}><Icon size={17}/>{label}</a>)}
        </nav>
        <div className="action-row tools">
          {!warning && status === "closed" && <button className="btn subtle" onClick={() => setSettings(true)}>正在重连</button>}
          <button className="btn icon" aria-label={dark ? "切换到浅色" : "切换到深色"} title={dark ? "浅色" : "深色"}
            onClick={chooseTheme}>{dark ? <Sun size={19}/> : <Moon size={18}/>}</button>
          <button className="btn icon" title="设置" aria-label="设置" onClick={() => setSettings(true)}><Settings2 size={19}/></button>
        </div>
      </div>
    </header>
    <main className="workspace-main">
      {warning && <div className="warning action-row" role="alert">{warning}
        <button className="btn subtle" onClick={() => void refresh()}>重试</button>
        <button className="btn subtle" onClick={() => setSettings(true)}>连接设置</button></div>}
      {["reports","inbox","ops","autonomy"].includes(page) && <nav className="subnav" aria-label="案头工具">
        <a href="#desk">今日案头</a>
        <a href="#reports" aria-current={page === "reports" || undefined}>周报</a>
        <a href="#inbox" aria-current={page === "inbox" || undefined}>邮件</a>
        <a href="#autonomy" aria-current={page === "autonomy" || undefined}>提醒<span className="wide-label">与计划</span></a>
        <a href="#ops" aria-current={page === "ops" || undefined}>设备<span className="wide-label">与操作</span></a>
      </nav>}
      {primary === "media" && <nav className="subnav" aria-label="资料与记忆">
        <a href="#media" aria-current={page === "media" || undefined}>文件</a>
        <a href="#memory" aria-current={page === "memory" && !section || undefined}>笔记</a>
        <a href="#memory/profile" aria-current={section === "profile" || undefined}>个人偏好</a>
        <a href="#memory/contacts" aria-current={section === "contacts" || undefined}>联系人</a>
      </nav>}
      <Suspense fallback={<div className="state-panel" role="status">正在打开…</div>}>
        {page === "desk" ? <DeskView api={api} data={data} openChat={openChat}/> :
          loading ? <div className="state-panel" role="status">正在读取…</div> : offline ? null : <>
          {page === "reports" && <ReportsView openChat={openChat} api={api} data={data} id={section} lineId={view}/>}
          {page === "projects" && <ProjectsView api={api} projectId={section} view={view} itemId={item}
            workspace={data} openChat={openChat} onOpenLightbox={setPhoto}/>}
          {page === "autonomy" && <AutonomyView api={api} page={section} projectId={view}/>}
          {page === "chat" && !issues.includes("对话") && <ChatView api={api} data={data} topic={section} projectId={view}
            prefill={prefill} clearPrefill={() => setPrefill("")} onOpenLightbox={setPhoto}/>}
          {page === "inbox" && !issues.includes("邮件") && <InboxView api={api} drafts={drafts} draftId={section}
            facts={data.facts} reports={data.weekly?.reports} projects={data.projects} onRefreshAll={refresh}/>}
          {page === "memory" && !issues.includes(section === "contacts" ? "联系人" : section === "profile" ? "个人偏好" : "笔记") && <MemoryView api={api} coreDocs={data.docs} facts={data.facts} contacts={data.contacts}
            section={section} onRefreshAll={refresh}/>}
          {page === "ops" && <OpsView api={api} selected={section} snapshots={snapshots} approvals={approvals} onRefreshAll={refresh}/>}
          {page === "media" && !issues.includes("文件") && <MediaView api={api} assets={assets} projects={data.projects}
            assetId={section} onRefreshAll={refresh} onOpenLightbox={setPhoto}/>}
        </>}
      </Suspense>
    </main>
    {settings && <Dialog title="设置" close={() => setSettings(false)}>
      <form className="project-fields" onSubmit={e => {
        e.preventDefault();
        const form = new FormData(e.currentTarget);
        try {
          const serverUrl = new URL(String(form.get("url")).trim());
          const token = String(form.get("token")).trim();
          if (!["http:", "https:"].includes(serverUrl.protocol) || serverUrl.username || serverUrl.password ||
              serverUrl.search || serverUrl.hash || !token) throw new Error();
          connect({ serverUrl: serverUrl.href, token });
        } catch { setSettingsError("请检查服务地址、访问凭据和浏览器存储权限。"); }
      }}>
        <nav className="action-row"><a href="#ops" onClick={() => setSettings(false)}>设备<span className="wide-label">与操作</span></a>
          <a href="#autonomy/settings" onClick={() => setSettings(false)}>自动整理与提醒</a>
          <a href="#inbox" onClick={() => setSettings(false)}>收件状态</a></nav>
        <label className="field-group">服务地址<input name="url" type="url" required className="input" defaultValue={api.config.serverUrl}/></label>
        <label className="field-group">访问凭据<input name="token" className="input" type="password" required defaultValue={api.config.token}/></label>
        {settingsError && <p role="alert">{settingsError}</p>}
        <button className="btn btn--primary">保存并连接</button>
      </form>
    </Dialog>}
    {photo && <Dialog title={photo.filename} close={() => setPhoto(null)}>
      <img className="lightbox" src={api.mediaStreamUrl(photo.asset_id, false)} alt={photo.filename}/>
    </Dialog>}
  </div>;
}
