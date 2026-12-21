import { useState } from "react";
import { RefreshCw } from "lucide-react";
import type { AtlasApi } from "../lib/api";
import { stamp } from "../lib/display";
import type { OpsApproval, OpsSnapshot } from "../lib/types";

interface Props {
  api: AtlasApi; snapshots: OpsSnapshot[]; approvals: OpsApproval[]; selected?: string; onRefreshAll: () => Promise<void>;
}
const labels = { pending:"待确认", approved:"已允许", denied:"已拒绝", expired:"已过期" };
const states = { healthy:"正常", warning:"空间偏低", critical:"空间不足", unknown:"状态待核对" };

export function OpsView({ api, snapshots, approvals, selected, onRefreshAll }: Props) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const latest = snapshots[0];
  const ordered = [...approvals].sort((a,b) => Number(b.approval_id === selected) - Number(a.approval_id === selected)
    || Number(b.status === "pending") - Number(a.status === "pending"));
  async function run(task: () => Promise<unknown>) {
    setBusy(true); setError("");
    try { await task(); await onRefreshAll(); }
    catch { setError("操作未完成，请刷新后核对状态。"); }
    finally { setBusy(false); }
  }
  return <section className="reading stack">
    <div className="action-row spread"><h1>设备与操作</h1><button className="btn" disabled={busy}
      onClick={() => void run(() => api.triggerOpsProbe())}><RefreshCw size={15}/>检查设备</button></div>
    {error && <p role="alert">{error}</p>}
    {latest ? <div className="entry">
      <div className="action-row"><strong>磁盘{states[latest.status]}</strong>
        <span>剩余 {String(latest.metrics.disk_free_gb ?? "未知")} GB</span>
        <span>已用 {String(latest.metrics.disk_used_pct ?? "未知")}%</span>
        <time dateTime={latest.created_at}>{stamp(latest.created_at)}</time></div>
    </div> : <p className="quiet">还没有设备记录。</p>}
    <h2>操作请求</h2>
    {selected && !approvals.some(a => a.approval_id === selected) && <p role="alert">找不到这项请求。</p>}
    {!approvals.length && <p className="quiet">暂无操作请求。</p>}
    {ordered.map(a => <article className="entry" key={a.approval_id}>
      <div className="action-row"><h3>{a.summary}</h3><small>{labels[a.status]}</small>
        <time dateTime={a.created_at}>{stamp(a.created_at)}</time></div>
      {a.status === "pending" ? <>
        <pre>{a.command_or_payload}</pre>
        <div className="action-row">
          <button className="btn" disabled={busy} onClick={() => void run(() => api.decideApproval(a.approval_id,false,"用户拒绝"))}>拒绝</button>
          <button className="btn btn--primary" disabled={busy || (!!selected && a.approval_id !== selected)}
            onClick={() => void run(() => api.decideApproval(a.approval_id,true,"用户确认"))}>允许执行</button>
        </div>
      </> : <details><summary>查看操作内容</summary><pre>{a.command_or_payload}</pre><p>{a.decision_note}</p></details>}
    </article>)}
  </section>;
}
