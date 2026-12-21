import { useEffect, useRef, useState, type FormEvent } from "react";
import { X } from "lucide-react";
import type { AtlasApi } from "../lib/api";
import type { Action, Decision, Evidence, Milestone, Project, Source, SourceType } from "../lib/projects";
import { actionStates, confidenceNames, decisionStates, milestoneStates, projectStates, sourceNames } from "../lib/projects";

const names = { project: "项目", milestones: "里程碑", decisions: "决策", actions: "行动", evidence: "证据" };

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
    <span className="field-label">{label}{optional && "（可选）"}</span>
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

  const source = items?.find((item) => item.id === selected);
  return <>
    <label className="field-group">
      <span className="field-label">搜索{sourceNames[kind]}，最多显示 50 条</span>
      <input className="input" type="search" maxLength={160} value={query}
        placeholder="标题、内容或记录编号" onChange={(e) => setQuery(e.target.value)} />
    </label>
    {error && <div role="alert">来源加载失败。<button className="btn" type="button" onClick={() => setRetry(retry + 1)}>重试</button></div>}
    <label className="field-group">
      <span className="field-label">关联记录</span>
      <select className="select" name="source_ref" value={selected} required onChange={(e) => setSelected(e.target.value)}>
        <option value="">{error ? "请重试" : !items ? "正在加载…" : items.length ? "请选择记录" : "没有匹配项，请更换关键词或来源"}</option>
        {items?.map((item) => <option key={item.id} value={item.id}>
          {item.label}　{item.excerpt.slice(0, 36)}　{new Date(item.source_time).toLocaleString()}
        </option>)}
      </select>
    </label>
    {source && <p className="project-note">{source.excerpt || source.label}</p>}
  </>;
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

export function ProjectEditor({ api, edit, projectId, evidence, onClose, onSaved }: {
  api: AtlasApi; edit: Edit; projectId?: string; evidence: Evidence[];
  onClose: () => void; onSaved: (projectId: string) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [state, setState] = useState(edit.record?.status);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const section = edit.section;
  const title = (edit.record ? "编辑" : "新增") + names[section];

  useEffect(() => {
    const el = dialog.current!;
    el.showModal();
    el.querySelector<HTMLElement>("input, select, textarea")?.focus();
    return () => el.close();
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (saving) return;
    const body: Record<string, string | null> = {};
    for (const [key, value] of new FormData(event.currentTarget)) {
      const text = String(value).trim();
      body[key] = (key === "evidence_id" || key === "due_date") && !text ? null : text;
    }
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

  return <dialog className="project-editor" ref={dialog} aria-labelledby="editor-title"
    onCancel={(e) => { e.preventDefault(); if (!saving) onClose(); }}>
    <form onSubmit={submit}>
      <div className="pane-head">
        <h2 id="editor-title">{title}</h2>
        <button type="button" className="btn" aria-label="关闭表单" disabled={saving} onClick={onClose}><X size={16} /></button>
      </div>
      <fieldset className="project-fields" disabled={saving}>
        {edit.section === "project" && <>
          <Field name="name" label="项目名称" value={edit.record?.name} />
          <Field name="goal" label="目标" multiline value={edit.record?.goal} />
          <Field name="owner" label="负责人" value={edit.record?.owner ?? "我"} />
          <Choice name="status" label="项目状态" options={projectStates} value={state} />
        </>}
        {edit.section === "evidence" && <EvidenceFields api={api} />}
        {edit.section === "milestones" && <>
          <Field name="title" label="里程碑名称" value={edit.record?.title} />
          <label className="field-group"><span className="field-label">计划日期（可选）</span>
            <input className="input" name="due_date" type="date" defaultValue={edit.record?.due_date ?? ""} />
          </label>
          <Choice name="status" label="里程碑状态" options={milestoneStates} value={state} />
        </>}
        {edit.section === "decisions" && <>
          <Field name="title" label="待决定事项" value={edit.record?.title} />
          <Choice name="status" label="决策状态" options={decisionStates}
            value={state} onChange={(v) => setState(v as Decision["status"])} />
          <Field name="outcome" label="结论" multiline optional={state !== "decided"} value={edit.record?.outcome} />
          <Field name="rationale" label="理由" multiline optional={state !== "decided"} value={edit.record?.rationale} />
        </>}
        {edit.section === "actions" && <>
          <Field name="title" label="行动内容" value={edit.record?.title} />
          <Choice name="status" label="行动状态" options={actionStates} value={state} onChange={(v) => setState(v as Action["status"])} />
          <Field name="prerequisite" label={state === "blocked" ? "阻塞原因" : "前置条件"} multiline
            optional={state !== "blocked"} value={edit.record?.prerequisite} />
          <Field name="acceptance" label="验收条件" multiline value={edit.record?.acceptance} />
          <Choice name="approval" label="执行要求" options={{ manual: "手动处理", required: "需另行审批" }} value={edit.record?.approval} />
          <Field name="result" label="验收结果" multiline optional={state !== "done"} value={edit.record?.result} />
          <p className="project-note">这里只记录进展。实际发送和运维操作仍需在原入口审批。</p>
        </>}
        {(edit.section === "actions" || edit.section === "decisions") &&
          <Choice name="evidence_id" label="引用证据" value={edit.record?.evidence_id ?? ""}
            options={{ "": "暂不引用", ...Object.fromEntries(evidence.map((e) => [e.id, e.summary])) }} />}
      </fieldset>
      {error && <p className="state-panel state-panel--error" role="alert">{error}</p>}
      <div className="project-submit">
        <button className="btn" type="button" disabled={saving} onClick={onClose}>取消</button>
        <button className="btn btn--primary" type="submit" disabled={saving}>{saving ? "正在保存…" : "保存"}</button>
      </div>
    </form>
  </dialog>;
}
