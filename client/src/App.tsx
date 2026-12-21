import { useCallback, useEffect, useMemo, useState } from "react";
import { Activity, BookOpen, FolderOpen, Inbox, MessageSquare, Settings } from "lucide-react";
import { AtlasApi, isTauriRuntime, loadServerConfig, saveServerConfig } from "./lib/api";
import type {
  ChatMessage,
  ContactProfile,
  DraftTask,
  HealthInfo,
  Lane,
  MediaAsset,
  MemoryFact,
  OpsApproval,
  OpsSnapshot,
  ServerConfig,
} from "./lib/types";
import { AtlasWsClient, type WsStatus } from "./lib/ws";
import { ChatView } from "./features/ChatView";
import { InboxView } from "./features/InboxView";
import { MemoryView } from "./features/MemoryView";
import { OpsView } from "./features/OpsView";
import { MediaView } from "./features/MediaView";

type TabKey = "chat" | "inbox" | "memory" | "ops" | "media";

export function App() {
  const [config, setConfig] = useState<ServerConfig>(() => loadServerConfig());
  const [showSettings, setShowSettings] = useState(false);
  const [editUrl, setEditUrl] = useState(config.serverUrl);
  const [editToken, setEditToken] = useState(config.token);

  const [tab, setTab] = useState<TabKey>("chat");
  const [wsStatus, setWsStatus] = useState<WsStatus>("connecting");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [lanes, setLanes] = useState<Lane[]>([]);
  const [contextSoftLimit, setContextSoftLimit] = useState(48000);
  const [activeLaneId, setActiveLaneId] = useState("chat:general");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [streamingText, setStreamingText] = useState("");
  const [drafts, setDrafts] = useState<DraftTask[]>([]);
  const [assets, setAssets] = useState<MediaAsset[]>([]);
  const [coreDocs, setCoreDocs] = useState<Record<string, string>>({});
  const [facts, setFacts] = useState<MemoryFact[]>([]);
  const [contacts, setContacts] = useState<ContactProfile[]>([]);
  const [snapshots, setSnapshots] = useState<OpsSnapshot[]>([]);
  const [approvals, setApprovals] = useState<OpsApproval[]>([]);
  const [lightboxAsset, setLightboxAsset] = useState<MediaAsset | null>(null);

  const api = useMemo(() => new AtlasApi(config), [config]);

  const mediaMap = useMemo(() => {
    const m: Record<string, MediaAsset> = {};
    for (const a of assets) m[a.asset_id] = a;
    return m;
  }, [assets]);

  const refreshMessages = useCallback(
    async (laneId: string) => {
      try {
        const res = await api.getMessages(laneId);
        setMessages(res.messages);
      } catch {
        // ignore if lane just changed
      }
    },
    [api],
  );

  const refreshAll = useCallback(async () => {
    setError(null);
    try {
      const [h, l, d, m, core, f, c, s, apr] = await Promise.all([
        api.getHealth(),
        api.listLanes(),
        api.listDrafts(),
        api.listMedia(),
        api.getCoreMemory(),
        api.listFacts(),
        api.listContacts(),
        api.listOpsSnapshots(),
        api.listApprovals(),
      ]);
      setHealth(h);
      setLanes(l.lanes);
      setContextSoftLimit(l.context_soft_limit);
      setDrafts(d.drafts);
      setAssets(m.assets);
      setCoreDocs(core.docs);
      setFacts(f.facts);
      setContacts(c.contacts);
      setSnapshots(s.snapshots);
      setApprovals(apr.approvals);

      const targetLane =
        l.lanes.find((x) => x.lane_id === activeLaneId)?.lane_id ?? l.lanes[0]?.lane_id ?? "";
      if (targetLane) {
        setActiveLaneId(targetLane);
        const msgRes = await api.getMessages(targetLane);
        setMessages(msgRes.messages);
      }
    } catch (e) {
      setError(String(e));
    } finally {
      setLoading(false);
    }
  }, [api, activeLaneId]);

  useEffect(() => {
    void refreshAll();
  }, [refreshAll]);

  useEffect(() => {
    const ws = new AtlasWsClient(
      config,
      (ev) => {
        if (ev.event_type === "turn.delta" && ev.lane_id === activeLaneId) {
          const delta = String(ev.payload.delta ?? "");
          setStreamingText((prev) => prev + delta);
        } else if (ev.event_type === "turn.completed") {
          setStreamingText("");
          void refreshAll();
        } else if (
          ev.event_type === "message.created" ||
          ev.event_type === "draft.updated" ||
          ev.event_type === "draft.sent" ||
          ev.event_type === "approval.requested" ||
          ev.event_type === "approval.resolved" ||
          ev.event_type === "media.parsed" ||
          ev.event_type === "ops.snapshot"
        ) {
          void refreshAll();
        }
      },
      setWsStatus,
    );
    ws.start();
    return () => ws.stop();
  }, [config, activeLaneId, refreshAll]);

  function handleSelectLane(laneId: string) {
    setActiveLaneId(laneId);
    setStreamingText("");
    void refreshMessages(laneId);
  }

  function handleSaveConnection() {
    const next = { serverUrl: editUrl.trim(), token: editToken.trim() };
    saveServerConfig(next);
    setConfig(next);
    setShowSettings(false);
  }

  const pendingDraftCount = drafts.filter((d) => d.state === "PENDING_REVIEW").length;
  const pendingApprovalCount = approvals.filter((a) => a.status === "pending").length;

  const navItems: { key: TabKey; label: string; icon: typeof MessageSquare; badge?: number }[] = [
    { key: "chat", label: "对话", icon: MessageSquare },
    { key: "inbox", label: "待审草稿", icon: Inbox, badge: pendingDraftCount },
    { key: "memory", label: "长期记忆", icon: BookOpen },
    { key: "ops", label: "科研运维", icon: Activity, badge: pendingApprovalCount },
    { key: "media", label: "媒体库", icon: FolderOpen },
  ];

  return (
    <div className="atlas-shell">
      <header className="topbar">
        <div className="brand-mark">
          <span className="brand-title">Atlas Assistant</span>
          <span className="chip chip--instrument">{isTauriRuntime() ? "tauri native" : "web preview"}</span>
        </div>

        <nav className="nav-tabs" aria-label="主工作区导航">
          {navItems.map(({ key, label, icon: Icon, badge }) => (
            <button
              key={key}
              type="button"
              className="nav-tab"
              aria-selected={tab === key}
              onClick={() => setTab(key)}
            >
              <Icon size={15} />
              <span>{label}</span>
              {badge ? <span className="chip chip--human">{badge}</span> : null}
            </button>
          ))}
        </nav>

        <div className="topbar-meta">
          <span className={wsStatus === "open" ? "chip chip--ok" : "chip chip--bad"}>
            ws {wsStatus}
          </span>
          <span className="measured">{health?.harness.mode ?? "offline"}</span>
          <button
            type="button"
            className="btn"
            aria-label="服务器连接设置"
            onClick={() => setShowSettings((s) => !s)}
          >
            <Settings size={15} />
            连接
          </button>
        </div>
      </header>

      {showSettings && (
        <div className="approval-bar">
          <div className="action-row">
            <input
              className="input"
              style={{ flex: "2 1 260px" }}
              value={editUrl}
              onChange={(e) => setEditUrl(e.target.value)}
              placeholder="Linux 服务端地址（如 https://assistant.your-domain.example）"
            />
            <input
              className="input"
              type="password"
              style={{ flex: "1 1 180px" }}
              value={editToken}
              onChange={(e) => setEditToken(e.target.value)}
              placeholder="Bearer / Device Token"
            />
            <button type="button" className="btn btn--primary" onClick={handleSaveConnection}>
              应用并重连
            </button>
            <button type="button" className="btn" onClick={() => setShowSettings(false)}>
              取消
            </button>
          </div>
        </div>
      )}

      <main className="workspace-main">
        {tab === "chat" && (
          <ChatView
            api={api}
            lanes={lanes}
            activeLaneId={activeLaneId}
            messages={messages}
            streamingText={streamingText}
            mediaMap={mediaMap}
            pendingApprovals={approvals.filter((a) => a.status === "pending")}
            contextSoftLimit={contextSoftLimit}
            loading={loading}
            error={error}
            onSelectLane={handleSelectLane}
            onRefreshAll={refreshAll}
            onOpenLightbox={setLightboxAsset}
          />
        )}
        {tab === "inbox" && (
          <InboxView api={api} drafts={drafts} loading={loading} error={error} onRefreshAll={refreshAll} />
        )}
        {tab === "memory" && (
          <MemoryView api={api} coreDocs={coreDocs} facts={facts} contacts={contacts} onRefreshAll={refreshAll} />
        )}
        {tab === "ops" && (
          <OpsView api={api} health={health} snapshots={snapshots} approvals={approvals} onRefreshAll={refreshAll} />
        )}
        {tab === "media" && (
          <MediaView api={api} assets={assets} onRefreshAll={refreshAll} onOpenLightbox={setLightboxAsset} />
        )}
      </main>

      <nav className="mobile-bar" aria-label="移动端导航">
        {navItems.map(({ key, label, icon: Icon }) => (
          <button
            key={key}
            type="button"
            aria-selected={tab === key}
            onClick={() => setTab(key)}
          >
            <Icon size={17} />
            <span>{label}</span>
          </button>
        ))}
      </nav>

      {lightboxAsset && (
        <div
          className="lightbox-backdrop"
          role="dialog"
          aria-label={`图片灯箱 ${lightboxAsset.filename}`}
          onClick={() => setLightboxAsset(null)}
        >
          <div className="lightbox-frame" onClick={(e) => e.stopPropagation()}>
            <div className="action-row" style={{ justifyContent: "space-between" }}>
              <strong>{lightboxAsset.filename}</strong>
              <button type="button" className="btn" onClick={() => setLightboxAsset(null)}>
                关闭
              </button>
            </div>
            <img src={api.mediaStreamUrl(lightboxAsset.asset_id, false)} alt={lightboxAsset.filename} />
          </div>
        </div>
      )}
    </div>
  );
}
