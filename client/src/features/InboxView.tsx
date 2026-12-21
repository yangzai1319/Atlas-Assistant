import { useEffect, useState } from "react";
import { Check, Inbox, RefreshCw, Send, X } from "lucide-react";
import type { AtlasApi } from "../lib/api";
import type { DraftTask } from "../lib/types";

interface InboxViewProps {
  api: AtlasApi;
  drafts: DraftTask[];
  loading: boolean;
  error: string | null;
  onRefreshAll: () => Promise<void>;
}

function renderDiffLines(diffText: string) {
  if (!diffText.trim()) return null;
  return (
    <div className="diff-box" aria-label="草稿版本差异">
      {diffText.split("\n").map((line, idx) => {
        let cls = "diff-line";
        if (line.startsWith("+") && !line.startsWith("+++")) cls += " diff-line--plus";
        else if (line.startsWith("-") && !line.startsWith("---")) cls += " diff-line--minus";
        else if (line.startsWith("@@")) cls += " diff-line--hunk";
        return (
          <div key={idx} className={cls}>
            {line}
          </div>
        );
      })}
    </div>
  );
}

export function InboxView({ api, drafts, loading, error, onRefreshAll }: InboxViewProps) {
  const [selectedId, setSelectedId] = useState<string>("");
  const [feedback, setFeedback] = useState("");
  const [editedBody, setEditedBody] = useState("");
  const [commitPref, setCommitPref] = useState(true);
  const [busy, setBusy] = useState(false);
  const [actionErr, setActionErr] = useState<string | null>(null);

  // Sandbox channel test form (ready before real email/IM channels are enabled)
  const [showSimulator, setShowSimulator] = useState(false);
  const [simSender, setSimSender] = useState("prof.advisor@univ.example");
  const [simName, setSimName] = useState("导师");
  const [simSubject, setSimSubject] = useState("本周仿真进度与图表确认");
  const [simBody, setSimBody] = useState("请问这周的仿真批次收敛了吗？方便的话回复一下当前进度和预计提交时间。");

  const selected = drafts.find((d) => d.draft_id === selectedId) ?? drafts[0] ?? null;

  useEffect(() => {
    if (selected) {
      setSelectedId(selected.draft_id);
      setEditedBody(selected.body_text);
    }
  }, [selected?.draft_id, selected?.current_version]);

  async function handleSimulateIngest() {
    setBusy(true);
    setActionErr(null);
    try {
      const { draft } = await api.ingestExternal({
        channel: "sandbox",
        sender_address: simSender,
        sender_name: simName,
        subject: simSubject,
        body_text: simBody,
      });
      setShowSimulator(false);
      await onRefreshAll();
      setSelectedId(draft.draft_id);
    } catch (e) {
      setActionErr(String(e));
    } finally {
      setBusy(false);
    }
  }

  async function handleRevise() {
    if (!selected || !feedback.trim()) return;
    setBusy(true);
    setActionErr(null);
    try {
      await api.reviseDraft(selected.draft_id, feedback.trim());
      setFeedback("");
      await onRefreshAll();
    } catch (e) {
      setActionErr(String(e));
    } finally {
      setBusy(false);
    }
  }

  async function handleApproveSend() {
    if (!selected) return;
    setBusy(true);
    setActionErr(null);
    try {
      const idemKey = `ui_${selected.draft_id}_v${selected.current_version}_${Date.now()}`;
      await api.approveSendDraft(selected.draft_id, {
        idempotency_key: idemKey,
        edited_body: editedBody,
        commit_preference: commitPref,
      });
      await onRefreshAll();
    } catch (e) {
      setActionErr(String(e));
    } finally {
      setBusy(false);
    }
  }

  async function handleDismiss() {
    if (!selected) return;
    setBusy(true);
    setActionErr(null);
    try {
      await api.dismissDraft(selected.draft_id);
      await onRefreshAll();
    } catch (e) {
      setActionErr(String(e));
    } finally {
      setBusy(false);
    }
  }

  const latestRevision = selected?.revisions[selected.revisions.length - 1];

  return (
    <div className="seam-grid seam-grid--wide">
      <section className="pane">
        <div className="pane-head">
          <h2>待审回复队列</h2>
          <button type="button" className="btn" onClick={() => setShowSimulator((s) => !s)}>
            <Inbox size={15} />
            模拟来信
          </button>
        </div>

        {showSimulator && (
          <div className="pane-body" style={{ flex: "0 0 auto", borderBottom: "1px solid var(--color-rule)" }}>
            <div className="field-group">
              <label className="field-label">发件人称呼</label>
              <input className="input" value={simName} onChange={(e) => setSimName(e.target.value)} />
            </div>
            <div className="field-group">
              <label className="field-label">外部地址（匹配联系人偏好）</label>
              <input className="input" value={simSender} onChange={(e) => setSimSender(e.target.value)} />
            </div>
            <div className="field-group">
              <label className="field-label">主题</label>
              <input className="input" value={simSubject} onChange={(e) => setSimSubject(e.target.value)} />
            </div>
            <div className="field-group">
              <label className="field-label">来信内容</label>
              <textarea className="textarea" value={simBody} onChange={(e) => setSimBody(e.target.value)} />
            </div>
            <button type="button" className="btn btn--primary" disabled={busy} onClick={() => void handleSimulateIngest()}>
              投入沙箱渠道并自动拟稿
            </button>
          </div>
        )}

        <div className="pane-list">
          {loading ? (
            <div className="state-panel">正在读取待审草稿队列…</div>
          ) : error ? (
            <div className="state-panel state-panel--error">加载失败：{error}</div>
          ) : drafts.length === 0 ? (
            <div className="state-panel">
              当前无待审草稿。邮箱/IM 渠道可按需插拔；现在可以点击上方「模拟来信」完整体验检索记忆、拟稿、自然语言改稿 Diff 与确认外发闭环。
            </div>
          ) : (
            drafts.map((d) => (
              <button
                key={d.draft_id}
                type="button"
                className="list-row"
                aria-current={d.draft_id === selected?.draft_id ? "true" : undefined}
                onClick={() => setSelectedId(d.draft_id)}
              >
                <span className="list-row-title">{d.subject}</span>
                <span className="list-row-sub">
                  {d.external_message?.sender_name || d.recipients.join(", ")}
                </span>
                <div className="action-row">
                  <span
                    className={
                      d.state === "PENDING_REVIEW"
                        ? "chip chip--human"
                        : d.state === "SENT"
                          ? "chip chip--ok"
                          : "chip"
                    }
                  >
                    {d.state}
                  </span>
                  <span className="measured">v{d.current_version}</span>
                  <span className="chip chip--instrument">{d.channel}</span>
                </div>
              </button>
            ))
          )}
        </div>
      </section>

      <section className="pane">
        <div className="pane-head">
          <h2>{selected ? `草稿审阅：${selected.subject}` : "审核详情"}</h2>
          {selected && <span className="measured">{selected.draft_id}</span>}
        </div>
        <div className="pane-body">
          {actionErr && <div className="state-panel state-panel--error">{actionErr}</div>}
          {!selected ? (
            <div className="state-panel">从左侧选择一条待审草稿，或先点击「模拟来信」生成一条测试草稿。</div>
          ) : (
            <>
              <div className="field-group">
                <span className="field-label">对方原消息</span>
                <div className="pane pane--deep" style={{ padding: "var(--space-sm)", borderRadius: "var(--radius-pill)", border: "1px solid var(--color-rule)" }}>
                  <div className="action-row" style={{ justifyContent: "space-between", marginBottom: "var(--space-xs)" }}>
                    <strong>{selected.external_message?.sender_name}</strong>
                    <span className="measured">{selected.external_message?.sender_address}</span>
                  </div>
                  <p style={{ color: "var(--color-ink-2)", fontSize: "var(--text-sm)" }}>
                    {selected.external_message?.body_text}
                  </p>
                </div>
              </div>

              <div className="action-row">
                <span className="field-label">命中记忆依据：</span>
                {selected.cited_memory_ids.length === 0 ? (
                  <span className="list-row-sub">本次未命中额外 L1 记忆，仅应用 L0 偏好</span>
                ) : (
                  selected.cited_memory_ids.map((id) => (
                    <span key={id} className="chip chip--instrument">
                      {id}
                    </span>
                  ))
                )}
              </div>

              <div className="field-group">
                <label className="field-label">
                  当前拟定回复（第 v{selected.current_version} 版 · 可直接微调，也可在下方用自然语言让助手重写）
                </label>
                <textarea
                  className="textarea"
                  style={{ minHeight: "150px" }}
                  value={editedBody}
                  disabled={selected.state === "SENT" || selected.state === "DISMISSED"}
                  onChange={(e) => setEditedBody(e.target.value)}
                />
              </div>

              {latestRevision?.diff_unified && (
                <div className="field-group">
                  <span className="field-label">
                    本轮改稿 Diff（基于反馈：{latestRevision.user_feedback}）
                  </span>
                  {renderDiffLines(latestRevision.diff_unified)}
                </div>
              )}

              {selected.proposed_pref_update && selected.state !== "SENT" && (
                <label className="action-row" style={{ cursor: "pointer" }}>
                  <input
                    type="checkbox"
                    checked={commitPref}
                    onChange={(e) => setCommitPref(e.target.checked)}
                  />
                  <span className="chip chip--human">沉淀为长期偏好记忆</span>
                  <span className="list-row-sub">{selected.proposed_pref_update}</span>
                </label>
              )}

              {selected.state !== "SENT" && selected.state !== "DISMISSED" ? (
                <>
                  <div className="field-group">
                    <label className="field-label">不满意？用自然语言告诉助手哪里需要修改</label>
                    <div className="action-row">
                      <input
                        className="input"
                        value={feedback}
                        onChange={(e) => setFeedback(e.target.value)}
                        placeholder="例如：语气太客气了，直接点，补充明天上午发完整仿真曲线"
                        onKeyDown={(e) => {
                          if (e.key === "Enter") void handleRevise();
                        }}
                      />
                      <button
                        type="button"
                        className="btn"
                        disabled={busy || !feedback.trim()}
                        onClick={() => void handleRevise()}
                      >
                        <RefreshCw size={15} />
                        重新拟稿
                      </button>
                    </div>
                  </div>

                  <div className="action-row" style={{ justifyContent: "space-between", paddingTop: "var(--space-xs)" }}>
                    <button type="button" className="btn btn--danger" disabled={busy} onClick={() => void handleDismiss()}>
                      <X size={15} />
                      忽略不发
                    </button>
                    <button type="button" className="btn btn--primary" disabled={busy} onClick={() => void handleApproveSend()}>
                      <Send size={15} />
                      审核通过并正式发送
                    </button>
                  </div>
                </>
              ) : (
                <div className="action-row">
                  <span className="chip chip--ok">
                    <Check size={14} />
                    状态：{selected.state}
                  </span>
                  {selected.sent_at && <span className="measured">sent at {selected.sent_at}</span>}
                </div>
              )}
            </>
          )}
        </div>
      </section>
    </div>
  );
}
