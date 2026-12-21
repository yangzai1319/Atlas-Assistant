import { useRef, useState } from "react";
import { Archive, Paperclip, Plus, Send, ShieldAlert } from "lucide-react";
import type { AtlasApi } from "../lib/api";
import { isTauriRuntime } from "../lib/api";
import type { ChatMessage, Lane, MediaAsset, OpsApproval } from "../lib/types";
import { RichContent } from "../components/RichContent";

interface ChatViewProps {
  api: AtlasApi;
  lanes: Lane[];
  activeLaneId: string;
  messages: ChatMessage[];
  streamingText: string;
  mediaMap: Record<string, MediaAsset>;
  pendingApprovals: OpsApproval[];
  contextSoftLimit: number;
  loading: boolean;
  error: string | null;
  onSelectLane: (laneId: string) => void;
  onRefreshAll: () => Promise<void>;
  onOpenLightbox: (asset: MediaAsset) => void;
}

export function ChatView({
  api,
  lanes,
  activeLaneId,
  messages,
  streamingText,
  mediaMap,
  pendingApprovals,
  contextSoftLimit,
  loading,
  error,
  onSelectLane,
  onRefreshAll,
  onOpenLightbox,
}: ChatViewProps) {
  const [draftText, setDraftText] = useState("");
  const [attachedAssets, setAttachedAssets] = useState<MediaAsset[]>([]);
  const [newLaneTitle, setNewLaneTitle] = useState("");
  const [sending, setSending] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const activeLane = lanes.find((l) => l.lane_id === activeLaneId) ?? lanes[0];
  const utilPct = activeLane
    ? Math.min(100, Math.round((activeLane.est_context_tokens / Math.max(1, contextSoftLimit)) * 100))
    : 0;

  async function handleCreateLane() {
    const title = newLaneTitle.trim() || `科研话题 ${lanes.length + 1}`;
    setActionError(null);
    try {
      const { lane } = await api.createLane(title, "chat");
      setNewLaneTitle("");
      await onRefreshAll();
      onSelectLane(lane.lane_id);
    } catch (e) {
      setActionError(String(e));
    }
  }

  async function handleCompact() {
    if (!activeLane) return;
    setActionError(null);
    try {
      await api.compactLane(activeLane.lane_id);
      await onRefreshAll();
    } catch (e) {
      setActionError(String(e));
    }
  }

  async function handleAttachClick() {
    setActionError(null);
    if (isTauriRuntime()) {
      setUploading(true);
      try {
        const asset = await api.pickAndUploadNativeFile();
        if (asset) {
          setAttachedAssets((prev) => [...prev, asset]);
          await onRefreshAll();
        }
      } catch (e) {
        setActionError(String(e));
      } finally {
        setUploading(false);
      }
      return;
    }
    fileInputRef.current?.click();
  }

  async function handleBrowserFileChange(fileList: FileList | null) {
    if (!fileList || fileList.length === 0) return;
    setUploading(true);
    setActionError(null);
    try {
      for (const file of Array.from(fileList)) {
        const asset = await api.uploadBrowserFile(file);
        setAttachedAssets((prev) => [...prev, asset]);
      }
      await onRefreshAll();
    } catch (e) {
      setActionError(String(e));
    } finally {
      setUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  }

  async function handleSend() {
    if (!activeLane || (!draftText.trim() && attachedAssets.length === 0)) return;
    setSending(true);
    setActionError(null);
    try {
      await api.postMessage(
        activeLane.lane_id,
        draftText.trim() || "请解析我刚上传的附件并给出科研要点。",
        attachedAssets.map((a) => a.asset_id),
      );
      setDraftText("");
      setAttachedAssets([]);
      await onRefreshAll();
    } catch (e) {
      setActionError(String(e));
    } finally {
      setSending(false);
    }
  }

  async function handleApprovalDecision(approvalId: string, approved: boolean) {
    setActionError(null);
    try {
      await api.decideApproval(approvalId, approved, approved ? "用户在对话中批准" : "用户在对话中拒绝");
      await onRefreshAll();
    } catch (e) {
      setActionError(String(e));
    }
  }

  const laneApprovals = pendingApprovals.filter((a) => !activeLane || a.lane_id === activeLane.lane_id);

  return (
    <div className="seam-grid seam-grid--two">
      <section className="pane">
        <div className="pane-head">
          <h2>会话泳道</h2>
          <span className="measured">{lanes.length} lanes</span>
        </div>
        <div className="pane-body" style={{ flex: "0 0 auto", borderBottom: "1px solid var(--color-rule)" }}>
          <div className="action-row">
            <input
              className="input"
              value={newLaneTitle}
              onChange={(e) => setNewLaneTitle(e.target.value)}
              placeholder="新建隔离研究话题..."
              onKeyDown={(e) => {
                if (e.key === "Enter") void handleCreateLane();
              }}
            />
            <button type="button" className="btn" onClick={() => void handleCreateLane()}>
              <Plus size={15} />
              新建
            </button>
          </div>
        </div>
        <div className="pane-list">
          {lanes.length === 0 ? (
            <div className="state-panel">暂无活动泳道，输入标题新建一条隔离会话。</div>
          ) : (
            lanes.map((lane) => (
              <button
                key={lane.lane_id}
                type="button"
                className="list-row"
                aria-current={lane.lane_id === activeLane?.lane_id ? "true" : undefined}
                onClick={() => onSelectLane(lane.lane_id)}
              >
                <span className="list-row-title">{lane.title}</span>
                <div className="action-row">
                  <span className="chip chip--instrument">{lane.lane_type}</span>
                  <span className="measured">{lane.est_context_tokens} tok</span>
                </div>
              </button>
            ))
          )}
        </div>
      </section>

      <section className="pane">
        <div className="pane-head">
          <div className="field-group">
            <h2>{activeLane?.title ?? "未选择泳道"}</h2>
            {activeLane && (
              <div className="action-row">
                <span className="measured">
                  {activeLane.est_context_tokens} / {contextSoftLimit} tok ({utilPct}%)
                </span>
                <span className="measured">compactions: {activeLane.compaction_count}</span>
              </div>
            )}
          </div>
          {activeLane && (
            <button type="button" className="btn" onClick={() => void handleCompact()}>
              <Archive size={15} />
              压缩并轮换线程
            </button>
          )}
        </div>

        {activeLane && (
          <div style={{ padding: "var(--space-xs) var(--space-md)", borderBottom: "1px solid var(--color-rule)" }}>
            <div className="meter-track" aria-label="上下文占用率">
              <div
                className={utilPct >= 75 ? "meter-fill meter-fill--warn" : "meter-fill"}
                style={{ transform: `scaleX(${Math.max(0.02, utilPct / 100)})` }}
              />
            </div>
          </div>
        )}

        {laneApprovals.map((apr) => (
          <div key={apr.approval_id} className="approval-bar" role="status">
            <div className="action-row">
              <ShieldAlert size={16} />
              <strong>Codex 请求人工批准高危操作</strong>
              <span className="measured">{apr.approval_id}</span>
            </div>
            <div className="list-row-sub">{apr.summary}</div>
            <pre className="measured" style={{ margin: 0, whiteSpace: "pre-wrap" }}>
              {apr.command_or_payload}
            </pre>
            <div className="action-row">
              <button
                type="button"
                className="btn btn--primary"
                onClick={() => void handleApprovalDecision(apr.approval_id, true)}
              >
                允许执行
              </button>
              <button
                type="button"
                className="btn btn--danger"
                onClick={() => void handleApprovalDecision(apr.approval_id, false)}
              >
                拒绝
              </button>
            </div>
          </div>
        ))}

        <div className="msg-stream">
          {loading ? (
            <div className="state-panel">正在加载当前泳道消息与上下文预算…</div>
          ) : error ? (
            <div className="state-panel state-panel--error">加载失败：{error}</div>
          ) : messages.length === 0 && !streamingText ? (
            <div className="state-panel">
              当前泳道尚无消息。可输入科研问题（支持 LaTeX 公式渲染），或附带图片、视频、PDF/CSV 文件发送给服务器解析。
            </div>
          ) : (
            <>
              {messages.map((msg) => (
                <article
                  key={msg.message_id}
                  className={msg.role === "user" ? "msg-entry msg-entry--user" : "msg-entry"}
                >
                  <div className="msg-meta">
                    <span className={msg.role === "user" ? "msg-author--user" : "msg-author--assistant"}>
                      {msg.role === "user" ? "你" : "Atlas / Codex"}
                    </span>
                    <span className="measured">{msg.created_at}</span>
                  </div>
                  <RichContent markdown={msg.content_md} />
                  {msg.media_ids.length > 0 && (
                    <div className="action-row">
                      {msg.media_ids.map((aid) => {
                        const asset = mediaMap[aid];
                        if (!asset) {
                          return (
                            <span key={aid} className="chip">
                              {aid}
                            </span>
                          );
                        }
                        if (asset.media_kind === "image") {
                          return (
                            <button
                              key={aid}
                              type="button"
                              className="btn"
                              onClick={() => onOpenLightbox(asset)}
                            >
                              查看图片：{asset.filename}
                            </button>
                          );
                        }
                        if (asset.media_kind === "video") {
                          return (
                            <video
                              key={aid}
                              className="media-video"
                              controls
                              playsInline
                              poster={api.mediaPosterUrl(asset.asset_id)}
                              src={api.mediaStreamUrl(asset.asset_id, true)}
                            />
                          );
                        }
                        return (
                          <span key={aid} className="chip chip--instrument">
                            {asset.filename} ({asset.parse_status})
                          </span>
                        );
                      })}
                    </div>
                  )}
                </article>
              ))}
              {streamingText && (
                <article className="msg-entry">
                  <div className="msg-meta">
                    <span className="msg-author--assistant">Atlas / Codex（流式输出中）</span>
                  </div>
                  <RichContent markdown={streamingText} />
                </article>
              )}
            </>
          )}
        </div>

        <div className="composer">
          {actionError && <div className="state-panel state-panel--error">{actionError}</div>}
          {attachedAssets.length > 0 && (
            <div className="action-row">
              {attachedAssets.map((a) => (
                <span key={a.asset_id} className="chip chip--human">
                  {a.filename} ({a.media_kind})
                </span>
              ))}
            </div>
          )}
          <textarea
            className="textarea"
            value={draftText}
            onChange={(e) => setDraftText(e.target.value)}
            placeholder="向 24H Linux 服务端 Codex 发送指令、科研问题或分析已上传的图像/视频/CSV..."
            onKeyDown={(e) => {
              if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
                e.preventDefault();
                void handleSend();
              }
            }}
          />
          <div className="action-row" style={{ justifyContent: "space-between" }}>
            <div className="action-row">
              <input
                ref={fileInputRef}
                type="file"
                multiple
                hidden
                onChange={(e) => void handleBrowserFileChange(e.target.files)}
              />
              <button type="button" className="btn" disabled={uploading} onClick={() => void handleAttachClick()}>
                <Paperclip size={15} />
                {uploading ? "分片上传中..." : isTauriRuntime() ? "原生分片附文件" : "附带图/视频/文件"}
              </button>
              <span className="list-row-sub">Ctrl + Enter 发送</span>
            </div>
            <button
              type="button"
              className="btn btn--primary"
              disabled={sending || (!draftText.trim() && attachedAssets.length === 0)}
              onClick={() => void handleSend()}
            >
              <Send size={15} />
              {sending ? "执行中..." : "发送指令"}
            </button>
          </div>
        </div>
      </section>
    </div>
  );
}
