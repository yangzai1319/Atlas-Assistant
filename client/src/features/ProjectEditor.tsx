import { useEffect, useState, type FormEvent } from "react";
import { sourceLabel, stamp } from "../lib/display";
import { Dialog } from "../components/Dialog";
import type { AtlasApi } from "../lib/api";
import type { Action, Decision, Evidence, Milestone, Project, Source, SourceType } from "../lib/projects";
import { actionStates, confidenceNames, decisionStates, milestoneStates, projectStates, sourceNames } from "../lib/projects";

const names = { project: "课题", milestones: "节点", decisions: "决定", actions: "行动", evidence: "资料与证据" };

export type Edit =
  | { section: "project"; record?: Project }
  | { section: "milestones"; record?: Milestone }
  | { section: "decisions"; record?: Decision }
  | { section: "actions"; record?: Action }
  | { section: "evidence"; record?: never };

function Field({ name, label, value, multiline, optional }: {
  name: string; label: string; value?: string; multiline?: boolean; optional?: boolean;
}) {
  const props = { name, required: !optional, defaultValue: value, maxLength: multiline ? 2000 : 160 };
  return <label className="field-group">
    <span className="field-label">{label}{optional && <small> · 可选</small>}</span>
    {multiline ? <textarea className="textarea" {...props} /> : <input className="input" {...props} />}
  </label>;
}

function Choice({ name, label, options, value, onChange }: {
  name: string; label: string; options: Record<string, string>; value?: string; onChange?: (value: string) => void;
}) {
  return <label className="field-group">
    <span className="field-label">{label}</span>
    <select className="select" name={name} defaultValue={value} onChange={(e) => onChange?.(e.target.value)}>
      {Object.entries(options).map(([key, title]) => <option key={key} value={key}>{title}</option>)}
    </select>
  </label>;
}

function SourcePicker({ api, kind }: { api: AtlasApi; kind: Exclude<SourceType, "manual"> }) {
  const [query, setQuery] = useState("");
  const [items, setItems] = useState<Source[] | null>(null);
  const [selected, setSelected] = useState("");
  const [error, setError] = useState(false);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let active = true;
    setError(false);
    setItems(null);
    setSelected("");
    const timer = window.setTimeout(() => {
      api.projectSources(kind, query).then(({ sources }) => {
        if (active) setItems(sources);
      }).catch(() => { if (active) setError(true); });
    }, 200);
    return () => { active = false; window.clearTimeout(timer); };
  }, [api, kind, query, retry]);

  return <>
    <label className="field-group">
      <span className="field-label">搜索{sourceNames[kind]}</span>
      <input className="input" type="search" maxLength={160} value={query}
        placeholder="标题或内容" onChange={(e) => setQuery(e.target.value)} />
    </label>
    {error ? <div role="alert">未能读取来源。<button className="btn" type="button" onClick={() => setRetry(retry + 1)}>重试</button></div> :
      !items ? <p role="status">正在读取…</p> : !items.length ? <p className="quiet" role="status">没有匹配的记录。</p> :
      <fieldset className="choices"><legend>选择记录</legend>
        {items.map(item => <label key={item.id}>
          <input name="source_ref" type="radio" value={item.id} required checked={item.id === selected} onChange={() => setSelected(item.id)}/>
          <span>{sourceLabel(item.label)}{item.excerpt && <small>{item.excerpt}</small>}<time dateTime={item.source_time}>{stamp(item.source_time)}</time></span>
        </label>)}
      </fieldset>}
  </>;
}

function EvidencePicker({ items, value }: { items: Evidence[]; value?: string | null }) {
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState(value ?? "");
  const needle = query.trim().toLowerCase();
  const matches = items.filter(e => (e.summary + e.source_label).toLowerCase().includes(needle));
  const chosen = items.find(e => e.id === selected);
  if (!items.length) return <p className="project-note">
    <input type="hidden" name="evidence_id" value=""/>课题暂无可引用的证据。可在「资料与证据」中添加。
  </p>;
  return <fieldset className="choices">
    <legend>引用证据</legend>
    {items.length > 4 && <input aria-label="筛选证据" className="input" placeholder="搜索摘要或出处" value={query}
      onChange={e => setQuery(e.target.value)}/>}
    <label><input type="radio" name="evidence_id" value="" checked={!selected} onChange={() => setSelected("")}/>暂不引用</label>
    {!matches.length && <p className="quiet" role="status">没有匹配的证据。</p>}
    {(chosen && !matches.includes(chosen) ? [chosen, ...matches] : matches).map(item =>
      <label key={item.id}><input type="radio" name="evidence_id" value={item.id} checked={item.id === selected}
        onChange={() => setSelected(item.id)}/><span>{item.summary}<small>{sourceLabel(item.source_label)}</small></span></label>)}
  </fieldset>;
}

function EvidenceFields({ api }: { api: AtlasApi }) {
  const [kind, setKind] = useState<SourceType>("manual");
  return <>
    <Choice name="source_type" label="来源" options={sourceNames} onChange={(v) => setKind(v as SourceType)} />
    {kind === "manual" ? <Field name="source_ref" label="出处或定位信息" />
      : <SourcePicker key={kind} api={api} kind={kind} />}
    <Field name="summary" label="这份材料说明了什么" multiline />
    <Choice name="confidence" label="核对状态" options={confidenceNames} />
    <p className="project-note">保存后保留当前摘录。需要更正时，可新增一条证据说明变化。</p>
  </>;
}

export function ProjectEditor({ api, edit, projectId, evidence, onClose, onSaved, owners, defaultOwner }: {
  owners: string[]; defaultOwner?: string;
  api: AtlasApi; edit: Edit; projectId?: string; evidence: Evidence[];
  onClose: () => void; onSaved: (projectId: string) => void;
}) {
  const [state, setState] = useState(edit.record?.status);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const section = edit.section;
  const title = (edit.record ? "编辑" : "新增") + names[section];

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (saving) return;
    const body: Record<string, string | null> = {};
    for (const [key, value] of new FormData(event.currentTarget)) {
      const text = String(value).trim();
      body[key] = (key === "evidence_id" || key === "due_date") && !text ? null : text;
    }
    if (section === "evidence" && !body.source_ref) { setError("请选择一条来源记录。"); return; }
    setSaving(true);
    setError("");
    try {
      const result = await api.saveProjectRecord(
        edit.section === "project" ? edit.record?.project_id : projectId,
        section, edit.section === "project" ? undefined : edit.record?.id, body, edit.record?.updated_at,
      );
      onSaved("project" in result ? result.project.project_id : projectId!);
    } catch (e) {
      const msg = String(e);
      setError(msg.includes("HTTP 409") ? "记录已变化，请取消后刷新，再重新编辑。"
        : msg.includes("HTTP 422") ? "请检查必填项，内容需要包含有效文字。"
        : msg.includes("HTTP 404") ? "找不到这条记录或来源，请重新选择。"
        : "保存失败，请检查连接后重试。");
      setSaving(false);
    }
  }

  return <Dialog title={title} close={onClose} busy={saving}>
    <form className="research-form" onSubmit={submit} aria-busy={saving}>
      <fieldset className="project-fields" disabled={saving}>
        {edit.section === "project" && <>
          <Field name="name" label="课题名称" value={edit.record?.name} />
          <Field name="goal" label="目标" multiline value={edit.record?.goal} />
          <div className="research-pair">
            <label className="field-group"><span className="field-label">负责人</span>
              <input className="input" name="owner" list="project-owners" defaultValue={edit.record?.owner ?? defaultOwner ?? "我"} maxLength={160} required/>
              <datalist id="project-owners">{[...new Set(["我", ...owners])].map(name=><option key={name} value={name}/>)}</datalist>
            </label>
            <Choice name="status" label="课题状态" options={projectStates} value={state} />
          </div>
        </>}
        {edit.section === "evidence" && <EvidenceFields api={api} />}
        {edit.section === "milestones" && <>
          <Field name="title" label="节点名称" value={edit.record?.title} />
          <div className="research-pair">
            <label className="field-group"><span className="field-label">计划日期 · 可选</span>
              <input className="input" name="due_date" type="date" defaultValue={edit.record?.due_date ?? ""} />
            </label>
            <Choice name="status" label="节点状态" options={milestoneStates} value={state} />
          </div>
        </>}
        {edit.section === "decisions" && <>
          <Field name="title" label="决定事项" value={edit.record?.title} />
          <Choice name="status" label="决定状态" options={decisionStates}
            value={state} onChange={(v) => setState(v as Decision["status"])} />
          <Field name="outcome" label="结论" multiline optional={state !== "decided"} value={edit.record?.outcome} />
          <Field name="rationale" label="理由" multiline optional={state !== "decided"} value={edit.record?.rationale} />
        </>}
        {edit.section === "actions" && <>
          <Field name="title" label="行动内容" value={edit.record?.title} />
          <div className="research-pair">
            <Choice name="status" label="行动状态" options={actionStates} value={state} onChange={(v) => setState(v as Action["status"])} />
            <Choice name="approval" label="执行要求" options={{ manual: "手动处理", required: "需另行审批" }} value={edit.record?.approval} />
          </div>
          <Field name="prerequisite" label={state === "blocked" ? "受阻原因" : "前提"} multiline
            optional={state !== "blocked"} value={edit.record?.prerequisite} />
          <Field name="acceptance" label="完成标准" multiline value={edit.record?.acceptance} />
          <Field name="result" label="实际结果" multiline optional={state !== "done"} value={edit.record?.result} />
          <p className="project-note">发送邮件或执行操作时会另行确认。</p>
        </>}
        {(edit.section === "actions" || edit.section === "decisions") &&
          <EvidencePicker items={evidence} value={edit.record?.evidence_id}/>}
      </fieldset>
      {error && <p className="state-panel state-panel--error" role="alert">{error}</p>}
      <div className="project-submit">
        <button className="btn subtle" type="button" disabled={saving} onClick={onClose}>取消</button>
        <button className="btn btn--primary" type="submit" disabled={saving}>{saving ? "正在保存…" : "保存"}</button>
      </div>
    </form>
  </Dialog>;
}
