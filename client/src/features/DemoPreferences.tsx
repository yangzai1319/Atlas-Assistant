import { useState, type FormEvent } from "react";
import { Settings2 } from "lucide-react";
import { Dialog } from "../components/Dialog";
import { message, type DemoState, type Mutate } from "../lib/demo";

const styles = {
  adaptive: "根据问题选择",
  brief: "先给结论和简要依据",
  explain: "分步讲解并举例",
  actions: "列出行动和完成条件",
};

function Editor({ data, mutate, close }: {
  data: DemoState; mutate: Mutate; close: (saved?: boolean) => void;
}) {
  const [draft, setDraft] = useState(data.preferences);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const changed = draft.version !== data.preferences.version;
  async function save(event: FormEvent) {
    event.preventDefault();
    if (busy || changed) return;
    setBusy(true);
    setError("");
    try {
      await mutate("preferences", draft);
      close(true);
    } catch (e) {
      setError(message(e));
      setBusy(false);
    }
  }
  return (
    <Dialog title="助手偏好" busy={busy} close={() => close()}>
      <form className="project-fields" onSubmit={save}>
        <label className="field-group">回答方式
          <select className="select" value={draft.style} disabled={busy}
            onChange={event => setDraft({...draft, style: event.target.value as typeof draft.style})}>
            {Object.entries(styles).map(([key,label]) => <option key={key} value={key}>{label}</option>)}
          </select>
        </label>
        <label className="demo-pref-check">
          <input type="checkbox" checked={draft.review} disabled={busy}
            onChange={event => setDraft({...draft, review: event.target.checked})} />
          <span>交付前复核证据
            <small>要求助手在本次任务里核对数字、单位和引用，标明仍需验证的内容。</small>
          </span>
        </label>
        <small>偏好随账号同步，适用于接下来开始执行的任务。本次提问中的具体要求优先。</small>
        {changed && <div role="alert">其他设备更新了偏好。
          <button className="btn subtle" type="button" onClick={() => setDraft(data.preferences)}>载入新版</button>
        </div>}
        {error && <p role="alert">{error}</p>}
        <div className="action-row spread">
          <button className="btn subtle" type="button" disabled={busy}
            onClick={() => setDraft({...draft, style:"adaptive", review:false})}>恢复默认</button>
          <button className="btn btn--primary" disabled={busy || changed}>{busy ? "保存中…" : "保存偏好"}</button>
        </div>
      </form>
    </Dialog>
  );
}

export default function DemoPreferences({ data, mutate }: {data: DemoState; mutate: Mutate}) {
  const [open, setOpen] = useState(false);
  const [saved, setSaved] = useState(false);
  return (
    <div className="demo-pref">
      {saved && <small role="status">已保存</small>}
      <button className="btn subtle" aria-label="助手偏好" onClick={() => {setSaved(false); setOpen(true);}}>
        <Settings2 size={16} />{data.preferences.style === "adaptive" ? "助手偏好" : styles[data.preferences.style]}
        {data.preferences.review && <span className="demo-pref-on">复核</span>}
      </button>
      {open && <Editor data={data} mutate={mutate} close={ok => {setOpen(false); setSaved(!!ok);}} />}
    </div>
  );
}
