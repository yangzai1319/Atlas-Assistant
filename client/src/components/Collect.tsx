import { useState } from "react";
import { BookmarkPlus } from "lucide-react";
import type { AtlasApi } from "../lib/api";
import type { ProjectRow, SourceType } from "../lib/projects";
import { problem } from "../lib/display";
import { Dialog } from "./Dialog";

export function Collect({ api, projects, kind, id, text, projectId, onSaved }: {
  api: AtlasApi; projects: ProjectRow[]; kind: Exclude<SourceType, "manual">; id: string;
  text: string; projectId?: string; onSaved?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [target, setTarget] = useState(projectId ?? "");
  const [summary, setSummary] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState("");
  if (saved) return <a className="quiet" href={"#projects/" + saved + "/evidence"}>已收进课题</a>;
  return <>
    <button className="btn subtle" onClick={() => {
      setSummary(text.slice(0, 2000)); setOpen(true); setError("");
    }}><BookmarkPlus size={15}/>收进课题</button>
    {open && <Dialog title="收进课题" close={() => setOpen(false)} busy={busy}>
      {projects.length ? <form className="project-fields" onSubmit={async e => {
        e.preventDefault();
        setBusy(true);
        try {
          await api.saveProjectRecord(target, "evidence", undefined, {
            source_type: kind, source_ref: id, summary: summary.trim(), confidence: "unverified",
          });
          setSaved(target); setOpen(false); onSaved?.();
        } catch (err) { setError(problem(err, "未能保存，请检查连接后重试。")); }
        finally { setBusy(false); }
      }}>
        <label className="field-group">课题<select className="select" required value={target} disabled={busy}
          onChange={e => setTarget(e.target.value)}><option value="">选择课题</option>
          {projects.map(p => <option key={p.project_id} value={p.project_id}>{p.name}</option>)}</select></label>
        <label className="field-group">摘录<textarea className="textarea" rows={6} maxLength={2000} required
          disabled={busy} value={summary} onChange={e => setSummary(e.target.value)}/></label>
        <span className="quiet">保留原始出处，标为待核对。</span>
        {error && <p role="alert">{error}</p>}
        <button className="btn btn--primary" disabled={busy || !target || !summary.trim()}>保存摘录</button>
      </form> : <p className="state-panel"><a href="#projects">先添加课题</a></p>}
    </Dialog>}
  </>;
}
