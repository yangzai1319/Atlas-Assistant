import { useState } from "react";
import { Activity, ShieldCheck } from "lucide-react";
import type { AtlasApi } from "../lib/api";
import type { HealthInfo, OpsApproval, OpsSnapshot } from "../lib/types";

interface OpsViewProps {
  api: AtlasApi;
  health: HealthInfo | null;
  snapshots: OpsSnapshot[];
  approvals: OpsApproval[];
  onRefreshAll: () => Promise<void>;
}

export function OpsView({ api, health, snapshots, approvals, onRefreshAll }: OpsViewProps) {
  const [probing, setProbing] = useState(false);

  async function handleProbe() {
    setProbing(true);
    try {
      await api.triggerOpsProbe();
      await onRefreshAll();
    } finally {
      setProbing(false);
    }
  }

  const latest = snapshots[0];
  const metrics = (latest?.metrics ?? {}) as Record<string, unknown>;

  return (
    <div className="seam-grid seam-grid--two">
      <section className="pane">
        <div className="pane-head">
          <h2>科研服务器状态</h2>
          <button type="button" className="btn btn--primary" disabled={probing} onClick={() => void handleProbe()}>
            <Activity size={15} />
            {probing ? "采样中..." : "只读采样"}
          </button>
        </div>
        <div className="pane-body">
          {!latest ? (
            <div className="state-panel">暂无主机快照，点击「只读采样」获取实时指标。</div>
          ) : (
            <>
              <div className="field-group">
                <span className="field-label">磁盘剩余空间</span>
                <div className="reading-large">{String(metrics.disk_free_gb ?? "--")} GB</div>
                <span className="measured">
                  used {String(metrics.disk_used_pct ?? "--")}% · {String(metrics.cpu_count ?? "--")} cores
                </span>
              </div>
              <div className="action-row">
                <span className={latest.status === "healthy" ? "chip chip--ok" : "chip chip--bad"}>
                  {latest.status}
                </span>
                <span className="chip chip--instrument">harness: {health?.harness.mode ?? "unknown"}</span>
                <span className="chip chip--instrument">
                  codex bin: {metrics.codex_binary ? "ready" : "missing"}
                </span>
                <span className="chip chip--instrument">
                  ffmpeg: {metrics.ffmpeg_binary ? "ready" : "optional"}
                </span>
              </div>
              <p className="list-row-sub">{latest.summary}</p>
              <div className="measured">sampled at {latest.created_at}</div>
            </>
          )}
        </div>
      </section>

      <section className="pane">
        <div className="pane-head">
          <h2>Tier-2 高危执行审批台账</h2>
          <span className="measured">{approvals.length} records</span>
        </div>
        <div className="pane-body">
          {approvals.length === 0 ? (
            <div className="state-panel">
              暂无高危执行拦截记录。当 Codex 请求执行破坏性命令或仿真调度变更时，会在此与对话流实时弹出审批卡。
            </div>
          ) : (
            <table className="data-table">
              <thead>
                <tr>
                  <th>状态 / 编号</th>
                  <th>摘要与载荷</th>
                  <th>处置</th>
                </tr>
              </thead>
              <tbody>
                {approvals.map((apr) => (
                  <tr key={apr.approval_id}>
                    <td>
                      <span
                        className={
                          apr.status === "pending"
                            ? "chip chip--human"
                            : apr.status === "approved"
                              ? "chip chip--ok"
                              : "chip chip--bad"
                        }
                      >
                        {apr.status}
                      </span>
                      <div className="measured">{apr.approval_id}</div>
                    </td>
                    <td>
                      <div className="list-row-title">{apr.summary}</div>
                      <div className="measured">{apr.command_or_payload.slice(0, 140)}</div>
                    </td>
                    <td>
                      {apr.status === "pending" ? (
                        <div className="action-row">
                          <button
                            type="button"
                            className="btn btn--primary"
                            onClick={async () => {
                              await api.decideApproval(apr.approval_id, true, "运维面板批准");
                              await onRefreshAll();
                            }}
                          >
                            <ShieldCheck size={14} />
                            批准
                          </button>
                          <button
                            type="button"
                            className="btn btn--danger"
                            onClick={async () => {
                              await api.decideApproval(apr.approval_id, false, "运维面板拒绝");
                              await onRefreshAll();
                            }}
                          >
                            拒绝
                          </button>
                        </div>
                      ) : (
                        <span className="list-row-sub">{apr.decision_note || "已归档"}</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </section>
    </div>
  );
}
