import { lazy, Suspense, useEffect, useMemo, useState } from "react";
import { Navigation } from "./components/Navigation";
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

const DemoApp = lazy(async () => {
  const invite = new URLSearchParams(location.hash.slice(1)).get("invite");
  if (invite !== null) history.replaceState(history.state, "", location.pathname + location.search);
  const { DemoApp } = await import("./features/DemoApp");
  return { default: () => <DemoApp initialInvite={invite ?? ""}/> };
});

export function App() {
  return import.meta.env.VITE_ATLAS_DEMO === '1'
    ? <Suspense fallback={<div className="state-panel" role="status">正在打开…</div>}><DemoApp /></Suspense>
    : <AtlasApp />;
}

function AtlasApp() {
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
  const data = useWorkspace(api, page);
  const { drafts, assets, snapshots, approvals, loading, issues, refresh, offline } = data;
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
    <a className="skip-nav" href="#content" onClick={e=>{e.preventDefault();document.getElementById("content")?.focus();}}>跳到正文</a>
    <Navigation api={api} data={data} path={page===path ? route.slice(1) : "desk"}
      dark={dark} theme={chooseTheme} settings={()=>setSettings(true)}/>
    <main className="workspace-main" data-page={page} id="content" tabIndex={-1}>
      {warning && <div className="warning action-row" role="alert">{warning}
        <button className="btn subtle" onClick={() => void refresh()}>重试</button>
        <button className="btn subtle" onClick={() => setSettings(true)}>连接设置</button></div>}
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
        <nav className="action-row"><a href="#memory/profile" onClick={() => setSettings(false)}>个人偏好</a>
          <a href="#ops" onClick={() => setSettings(false)}>设备与操作</a>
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
