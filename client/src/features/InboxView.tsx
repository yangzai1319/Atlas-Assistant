import { useEffect, useRef, useState } from "react";
import { Check, ChevronDown, ChevronUp, Copy, MailPlus, Paperclip, PenLine, RefreshCw, Send } from "lucide-react";
import type { AtlasApi } from "../lib/api";
import { draftStates, needsReply, problem, stamp } from "../lib/display";
import type { ProjectRow } from "../lib/projects";
import type { DraftTask, MemoryFact } from "../lib/types";
import { Dialog } from "../components/Dialog";
import { Collect } from "../components/Collect";
import { AutoTextarea } from "../components/AutoTextarea";
import "../styles/mail.css";

type Props = {
  reports?: import("../lib/reports").ReportSummary[];
  api: AtlasApi; drafts: DraftTask[]; draftId?: string; facts: MemoryFact[]; projects: ProjectRow[];
  onRefreshAll: () => Promise<void>;
};

function Changes({ draft }: { draft: DraftTask }) {
  const diff = draft.revisions.at(-1)?.diff_unified;
  if (!diff) return null;
  const lines = diff.split("\n").slice(2).filter(s => /^[-+]/.test(s) && s.slice(1).trim());
  return <details className="changes" open><summary>本次修改</summary>
    {lines.map((s,i) => s[0] === "+" ? <ins key={i}>{s.slice(1)}</ins> : <del key={i}>{s.slice(1)}</del>)}
  </details>;
}

type Edit = { version: number; body: string; feedback: string };
type Mode = "compose" | "simulate";

function isOutgoing(draft: DraftTask) {
  const message = draft.external_message;
  return !message || (!message.sender_address && message.external_thread_id.startsWith("compose_"));
}

function mailStatus(draft: DraftTask) {
  if (draft.channel==="imap" && draft.state==="DISMISSED") return "已处理";
  const state = draftStates[draft.state] || "待核对";
  if (draft.channel !== "sandbox" && draft.send_receipt?.provider !== "sandbox") return state;
  if (draft.state === "SENT") return "已模拟发送";
  return "模拟邮件 · " + state;
}

function NewMail({ api, mode, close, created }: {
  api: AtlasApi; mode: Mode; close: () => void; created: (draft: DraftTask) => void;
}) {
  const compose = mode === "compose";
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [uploaded, setUploaded] = useState("");
  return <Dialog title={compose ? "写邮件" : "模拟来信"} busy={busy} close={close}>
    <form className="project-fields mail-form" onSubmit={async e => {
      e.preventDefault();
      if (busy) return;
      const f = new FormData(e.currentTarget);
      const address = String(f.get("address")).trim();
      const subject = String(f.get("subject")).trim();
      const body_text = String(f.get("body"));
      if (!address || !subject || !body_text.trim()) {
        setError("请填写邮箱、主题和正文。"); return;
      }
      setBusy(true); setError("");
      try {
        if (compose) {
          const recipients = address.split(",").map(s => s.trim());
          const { draft } = await api.composeDraft({channel: "sandbox", recipients, subject, body_text});
          created(draft);
        } else {
          const pdf = f.get("pdf");
          let assetId = uploaded;
          if (pdf instanceof File && pdf.name && !assetId) {
            if (!pdf.size || !/\.pdf$/i.test(pdf.name) || (pdf.type && pdf.type !== "application/pdf")) {
              setError("请选择一份非空的 PDF 文件。"); return;
            }
            const asset = await api.uploadBrowserFile(pdf);
            assetId = asset.asset_id;
            setUploaded(assetId);
          }
          const { draft } = await api.ingestExternal({
            channel: "sandbox", sender_name: String(f.get("name")).trim(),
            sender_address: address, subject, body_text, attachments: assetId ? [assetId] : undefined,
          });
          created(draft);
        }
      } catch (err) {
        setError(String(err).includes("INVALID_RECIPIENT") ? "请检查邮箱地址，移除重复的收件人。" :
          String(err).includes("Upload failed") ? "PDF 上传未完成，请检查文件后重试。" :
          problem(err, "未能确认草稿已保存，请检查邮件列表后再试。"));
      } finally { setBusy(false); }
    }}>
      {compose ? <small>当前使用模拟渠道。保存后可核对和改稿，收件人不会收到邮件。</small> :
        <label className="field-group">发件人<input className="input" name="name" defaultValue="林同学" disabled={busy} required/></label>}
      <label className="field-group">{compose ? "收件人" : "邮箱"}
        <input className="input" type="email" name="address" multiple={compose} disabled={busy} required
          placeholder="多个邮箱用英文逗号分隔" defaultValue={compose ? "" : "student@example.invalid"}/></label>
      <label className="field-group">主题<input className="input" name="subject" disabled={busy}
        defaultValue={compose ? "" : "本周实验结果"} required/></label>
      <label className="field-group">{compose ? "正文" : "来信"}
        <textarea className="textarea" name="body" rows={compose ? 8 : 4} disabled={busy}
          defaultValue={compose ? "" : "老师好，两次测量的曲线还有偏差。明天组会可以讨论一下原因吗？"} required/></label>
      {!compose && <label className="field-group">PDF 附件（可选）
        <input type="file" name="pdf" accept=".pdf,application/pdf" disabled={busy}
          onChange={() => { setUploaded(""); setError(""); }}/>
      </label>}
      {error && <p role="alert">{error}</p>}
      <div className="action-row spread">
        <button type="button" className="btn subtle" disabled={busy} onClick={close}>取消</button>
        <button disabled={busy} className="btn btn--primary">{busy ? "正在保存…" : compose ? "保存草稿" : "生成模拟回复"}</button>
      </div>
    </form>
  </Dialog>;
}

function Mailbox({api,refresh}:{api:AtlasApi;refresh:()=>Promise<void>}) {
  const [state,setState]=useState<Awaited<ReturnType<AtlasApi["mailboxStatus"]>>>();
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState("");
  useEffect(()=>{
    let active=true;
    const load=()=>api.mailboxStatus().then(s=>{if(active)setState(s);})
      .catch(()=>{if(active)setMessage("暂时无法读取收件状态。");});
    void load();
    const timer=window.setInterval(()=>{if(!document.hidden) void load();},60000);
    return ()=>{active=false;window.clearInterval(timer);};
  },[api]);
  async function sync() {
    setBusy(true);setMessage("");
    try {
      const result=await api.pollMailbox();
      setMessage(result.processed?"新收到 "+result.processed+" 封来信。":"没有新来信。");
      await refresh();
    } catch { setMessage("收信未完成，请稍后重试。"); }
    finally {
      try {setState(await api.mailboxStatus());} catch {setMessage("暂时无法读取收件状态。");}
      setBusy(false);
    }
  }
  return <div className="mailbox" aria-busy={busy}>
    {state?.enabled ? <div className="action-row"><small>{state.last_sync?"上次收信 "+stamp(state.last_sync):"等待首次收信"}</small>
      <button className="btn subtle" disabled={busy} onClick={()=>void sync()}><RefreshCw size={14}/>{busy?"收信中…":"收取来信"}</button></div> :
      state ? <small>尚未接入邮箱，当前可模拟来信。</small> : !message && <small role="status">正在读取收件状态…</small>}
    {state?.error?<p role="alert">{state.error}</p>:message && <p role="status">{message}</p>}
  </div>;
}

export function InboxView(props: Props) {
  const { drafts, draftId, api, onRefreshAll } = props;
  const [mode, setMode] = useState<Mode | null>(null);
  const [created, setCreated] = useState<DraftTask | null>(null);
  const [expanded, setExpanded] = useState(false);
  const index = useRef<HTMLElement>(null);
  const openReader = useRef<string | null>(null);
  const [edits, setEdits] = useState<Record<string, Edit | undefined>>({});
  const ordered = [...drafts];
  if (created && !drafts.some(d => d.draft_id === created.draft_id)) ordered.unshift(created);
  ordered.sort((a,b) => Number(needsReply(b.state)) - Number(needsReply(a.state)));
  const [initialId] = useState(ordered[0]?.draft_id);
  const selected = draftId ? ordered.find(d => d.draft_id === draftId) :
    ordered.find(d => d.draft_id === initialId) ?? ordered[0];
  const groups = [
    { label: "待审核", items: ordered.filter(d => needsReply(d.state)) },
    { label: "处理中", items: ordered.filter(d => !needsReply(d.state) && !["SENT", "DISMISSED"].includes(d.state)) },
    { label: "已处理", items: ordered.filter(d => ["SENT", "DISMISSED"].includes(d.state)) },
  ];
  useEffect(() => {
    const current = index.current?.querySelector<HTMLElement>('[aria-current="true"]');
    if (current && index.current && index.current.scrollHeight > index.current.clientHeight) {
      index.current.scrollTop = current.offsetTop - 36;
    }
    if (openReader.current === selected?.draft_id && !expanded) {
      openReader.current = null;
      const title = document.getElementById("mail-subject");
      title?.focus({preventScroll: true});
      title?.scrollIntoView({block: "nearest"});
    }
  }, [selected?.draft_id, selected?.state, expanded, draftId]);
  return <div className="mail-workspace" data-empty={!ordered.length}>
    <header className="mail-heading">
      <h1>收件箱</h1>
      <div className="action-row">
        <button className="btn subtle mail-sim" onClick={() => setMode("simulate")}><MailPlus size={16}/>模拟来信</button>
        <button className="btn btn--primary" onClick={() => setMode("compose")}><PenLine size={16}/>写邮件</button>
      </div>
      <Mailbox api={api} refresh={onRefreshAll}/>
    </header>
    {!ordered.length && !draftId && <div className="mail-empty">
      <h2>暂时没有邮件</h2><p>收到来信或保存草稿后，可以在这里核对和修改回复。</p>
    </div>}
    <div className="seam-grid seam-grid--wide mail-layout">
    {!!ordered.length && <aside className="pane pane--deep mail-sidebar">
      <nav id="mail-index" ref={index} aria-label="邮件列表" className="pane-list mail-index" data-open={expanded}>
        {groups.map(({label, items}) => !!items.length && <section key={label} className="mail-group"
          data-current={selected && items.includes(selected)}>
          <h2>{label}<span>{items.length}</span></h2>
          {items.map(d => {
            const outgoing = isOutgoing(d);
            const who = outgoing ? "发给 " + d.recipients.join("、") : d.external_message?.sender_name || d.external_message?.sender_address;
            const subject = d.external_message?.subject || d.subject || "无主题";
            const when = outgoing ? d.updated_at : d.external_message?.received_at || d.updated_at;
            return <a key={d.draft_id} className="list-row" href={"#inbox/" + d.draft_id}
              aria-label={[who, subject, mailStatus(d)].filter(Boolean).join("，")}
              onClick={event => {
                if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
                openReader.current = d.draft_id;
                setExpanded(false);
                if (draftId === d.draft_id && !expanded) {
                  openReader.current = null;
                  document.getElementById("mail-subject")?.focus();
                }
              }} aria-current={selected === d}>
              <span className="mail-origin"><span title={who}>{who}</span><time dateTime={when}>{stamp(when)}</time></span>
              <strong className="list-row-title" title={subject}>{subject}</strong>
              <span className="list-row-sub">
                {d.external_message?.media_ids?.length ? <Paperclip size={12} aria-label="有附件"/> : null}
                {edits[d.draft_id] ? "有未保存的修改" : mailStatus(d)}
              </span>
            </a>;
          })}
        </section>)}
      </nav>
      {ordered.length > 1 && <button className="btn subtle list-toggle" aria-controls="mail-index" aria-expanded={expanded}
        onClick={() => setExpanded(!expanded)}>{expanded ? <ChevronUp size={16}/> : <ChevronDown size={16}/>}
        {expanded ? "收起邮件" : "查看全部 " + ordered.length + " 封邮件"}</button>}
    </aside>}
    {mode && <NewMail api={api} mode={mode} close={() => setMode(null)} created={draft => {
      setCreated(draft); setMode(null); window.location.hash = "inbox/" + draft.draft_id; void onRefreshAll();
    }}/>}
    {selected ? <Reply key={selected.draft_id} {...props} draft={selected} edit={edits[selected.draft_id]}
      saveEdit={(edit, completed) => setEdits(prev => {
        // An earlier request can finish after the user has switched away and resumed typing.
        if (completed && prev[selected.draft_id] !== edits[selected.draft_id]) return prev;
        return { ...prev, [selected.draft_id]: edit };
      })}/> :
      draftId && <p role="alert">这封邮件暂时无法打开。 <a href="#inbox">返回收件箱</a></p>}
    </div>
  </div>;
}

function Reply({ api, draft, facts, reports, projects, onRefreshAll, edit, saveEdit }: Props & {
  draft: DraftTask; edit?: Edit; saveEdit: (edit?: Edit, completed?: boolean) => void;
}) {
  const version = draft.current_version;
  const { body, feedback } = edit ?? { body: draft.body_text, feedback: "" };
  const [rememberVersion, setRememberVersion] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [confirmVersion, setConfirmVersion] = useState<number | null>(null);
  const [seconds, setSeconds] = useState<number | null>(null);
  const incoming = isOutgoing(draft) ? null : draft.external_message;
  const readOnly = draft.channel==="imap";
  const [copied,setCopied]=useState("");
  const sandbox = draft.channel === "sandbox" || draft.send_receipt?.provider === "sandbox";
  const editable = needsReply(draft.state) || draft.state === "SNOOZED";
  const stale = !!edit && (edit.version !== version || !editable);
  const dirty = body !== draft.body_text;
  const [english, setEnglish] = useState<{ version: number; model: boolean }>();
  useEffect(() => {
    if (!editable) return;
    let live = true;
    api.englishOption(draft.draft_id).then(option => {
      if (live) setEnglish(option.enabled ? option : undefined);
    }).catch(() => { if (live) setEnglish(undefined); });
    return () => { live = false; };
  }, [api, draft.draft_id, version, editable]);
  const canTranslate = english?.version === version && (english.model || !dirty);
  const recipients = draft.recipients.join("、");
  const citations = facts.filter(f => draft.cited_memory_ids.includes(f.fact_id));
  const remember = rememberVersion === version;
  const cancel = () => { setSeconds(null); setConfirmVersion(null); };
  function change(text: string, instruction: string) {
    setError("");
    saveEdit(text === draft.body_text && !instruction ? undefined : { version, body: text, feedback: instruction });
  }
  async function run(action: () => Promise<{ draft: DraftTask }>, fallback: string, retainFeedback = false) {
    setBusy(true); setError("");
    try {
      const {draft: updated} = await action();
      saveEdit(retainFeedback && feedback ? {version: updated.current_version, body: updated.body_text, feedback} : undefined, true);
      setRememberVersion(null);
      await onRefreshAll();
    } catch (e) {
      const message = String(e);
      setError(message.includes("REVISION_UNSUPPORTED") ? "这条改法暂时不支持，可以直接改正文。" :
        message.includes("REVISION_NO_CHANGE") ? "正文没有变化，请换个说法或直接编辑。" : problem(e, fallback));
      if (message.includes("DRAFT_CONFLICT")) await onRefreshAll();
    } finally { setBusy(false); cancel(); }
  }
  function revise(instruction?: string, shortcut = false) {
    if (busy || stale || !editable || confirmVersion !== null || !body.trim()) return;
    void run(() => api.reviseDraft(draft.draft_id, instruction, { edited_body: body, expected_version: version }),
      "未能保存修改，输入已保留。", shortcut || instruction === undefined);
  }
  useEffect(() => {
    if (readOnly || confirmVersion === null) return;
    if (!editable || confirmVersion !== version || stale) { cancel(); return; }
    if (seconds === null) return;
    const timer = window.setTimeout(() => {
      if (seconds > 1) { setSeconds(seconds - 1); return; }
      setSeconds(null);
      void run(() => api.approveSendDraft(draft.draft_id, {
        idempotency_key: "ui_" + draft.draft_id + "_" + version,
        expected_version: version, edited_body: body, commit_preference: remember,
      }), "尚未确认发送结果，请刷新后查看。");
    }, 1000);
    return () => window.clearTimeout(timer);
  }, [seconds, readOnly, editable, api, draft.draft_id, version, confirmVersion, stale, body, remember]);
  return <section className="stack mail" aria-labelledby="mail-subject">
    <header className="mail-info">
      <h2 id="mail-subject" tabIndex={-1}>{incoming?.subject || draft.subject || "无主题"}</h2>
      <div className="action-row"><span className="mail-status" data-pending={editable}>{mailStatus(draft)}</span>
        <span className="quiet">第 {version} 版</span></div>
    </header>
    {incoming && <article className="entry mail-incoming">
      <div className="action-row mail-from"><strong>{incoming.sender_name || incoming.sender_address}</strong>
        {incoming.sender_address !== incoming.sender_name && incoming.sender_name && <small>{incoming.sender_address}</small>}
        <time dateTime={incoming.received_at}>{stamp(incoming.received_at)}</time></div>
      {incoming.body_text ? <p>{incoming.body_text}</p> : <small>来信没有正文。</small>}
      {incoming.media_ids?.map((aid,i)=>{
        const report = reports?.find(r=>r.asset_id===aid);
        return <div className="action-row mail-attachment" key={aid}>
          <a href={"#media/"+aid}><Paperclip size={15}/>{report?.filename || "来信附件 "+(i+1)}</a>
          {report && <a className="btn subtle" href={"#reports/"+report.id}>{report.state==="pending" ? "核对周报" : "查看周报"}</a>}
        </div>;
      })}
    </article>}
    <div className="action-row spread mail-reply-head"><h3>{incoming ? "回复" : "邮件正文"}</h3>
      {!dirty && <Collect api={api} projects={projects} kind="draft" id={draft.draft_id} text={draft.body_text} onSaved={() => void onRefreshAll()}/>}</div>
    {stale && <div className="mail-conflict">
      <strong role="alert">邮件已更新。下方编辑框保留了你的输入。</strong>
      <p className="prose">{draft.body_text}</p>
      <div className="action-row">
        <button className="btn" disabled={busy} onClick={() => change(draft.body_text, "")}>采用最新正文</button>
        {editable && dirty && <button className="btn" disabled={busy}
          onClick={() => change(body, feedback)}>保留我的正文继续编辑</button>}
      </div>
    </div>}
    <label className="field-group mail-body" data-final={!editable && !stale}><span className="field-label">收件人　{recipients || "待确认"}</span>
      <AutoTextarea aria-label={incoming ? "回复正文" : "邮件正文"} rows={4} className="textarea" value={body}
        onChange={e => change(e.target.value, feedback)} readOnly={!editable || stale || busy}/></label>
    {editable && !stale && dirty && <div className="action-row spread">
      <small>正文尚未保存</small>
      <div className="action-row">
        <button className="btn subtle" disabled={busy} onClick={() => change(draft.body_text, feedback)}>还原正文</button>
        <button className="btn" disabled={busy || !body.trim()} onClick={() => revise()}>保存修改</button>
      </div>
    </div>}
    {error && <p role="alert">{error}</p>}
    {editable && !stale && <>
      <div className="action-row mail-shortcuts" role="group" aria-label="快捷改稿">
        {["简短一点", "去掉落款", ...(canTranslate ? ["改成英文"] : [])].map(rule =>
          <button key={rule} type="button" className="btn subtle" disabled={busy || !body.trim() || confirmVersion !== null}
            onClick={() => revise(rule, true)}>{rule === "去掉落款" ? "去落款" : rule === "改成英文" ? "转英文" : rule}</button>)}
      </div>
      <form className="action-row mail-request" onSubmit={e => {
        e.preventDefault();
        if (feedback.trim()) revise(feedback.trim());
      }}>
        <input aria-label="修改要求" className="input" placeholder="输入其他修改要求…" value={feedback}
          onChange={e => change(body, e.target.value)} disabled={busy}/>
        <button className="btn" disabled={busy || !body.trim() || !feedback.trim()}>修改草稿</button>
      </form>
      {!readOnly && draft.proposed_pref_update && <label><input type="checkbox" checked={remember} disabled={busy}
        onChange={e => setRememberVersion(e.target.checked ? version : null)}/>
        记住偏好「{draft.proposed_pref_update.replace(/^回复偏好（由改稿反馈提炼）：/, "")}」</label>}
      <div className="action-row spread mail-decisions">
        {readOnly ? <>
          <small role="status">{copied===body && copied?"已复制，请在邮箱中发送。":"只读收件。请在邮箱中回复，再标记处理结果。"}</small>
          <div className="action-row">
            <button className="btn" disabled={busy || !body.trim()} onClick={async ()=>{
              try {await navigator.clipboard.writeText(body);setCopied(body);setError("");}
              catch {setError("请选中正文手动复制。");}
            }}><Copy size={15}/>复制回复</button>
            <button className="btn btn--primary" disabled={busy || dirty || !!feedback.trim() || draft.state !== "PENDING_REVIEW"} onClick={()=>
              void run(()=>api.markHandled(draft.draft_id,version),"状态未更新，请刷新后重试。")}><Check size={16}/>标记已处理</button>
          </div>
        </> : <>
        <button className="btn subtle" disabled={busy || dirty} onClick={() =>
          void run(() => api.dismissDraft(draft.draft_id, version), "未能忽略，请重试。")}>忽略</button>
        <button className="btn btn--primary" disabled={busy || !recipients || !body.trim()} onClick={() => setConfirmVersion(version)}>
          <Send size={15}/>{sandbox ? "核对并模拟发送" : "核对并发送"}</button></> }
      </div>
      {!readOnly && confirmVersion === version && <Dialog title={sandbox ? "确认模拟发送" : "确认发送"} close={cancel} busy={busy}>
        <div className="project-fields mail-form">
          <strong>收件人 {recipients}</strong><span>{draft.subject}</span><p className="prose">{body}</p>
          {draft.attachments.length > 0 && <p>附件 {draft.attachments.length} 个</p>}
          {sandbox && <small>只记录模拟结果，收件人不会收到邮件。</small>}
          {busy ? <p role="status">正在提交…</p> : seconds === null ? <div className="action-row spread">
            <button className="btn" onClick={cancel}>返回修改</button>
            <button className="btn btn--primary" onClick={() => setSeconds(5)}>{sandbox ? "确认模拟发送" : "确认发送"}</button>
          </div> : <div className="action-row spread"><span role="status">{seconds} 秒后提交</span>
            <button className="btn" onClick={cancel}>撤销发送</button></div>}
        </div>
      </Dialog>}
    </>}
    {draft.sent_at && <span className="quiet">{stamp(draft.sent_at)}{sandbox ? " 完成模拟发送，收件人未收到邮件。" : " 已发送"}</span>}
    {!!citations.length && <details><summary>相关笔记</summary>{citations.map(f => <p key={f.fact_id}>{f.title}</p>)}</details>}
    {!dirty && <Changes draft={draft}/>}
    {draft.revisions.length > 1 && <details><summary>历史版本</summary>
      {draft.revisions.slice(0, -1).reverse().map(r => <article className="entry" key={r.revision_id}>
        <div className="action-row spread"><small>第 {r.version} 版 · {stamp(r.created_at)}</small>
          {editable && !stale && !dirty && <button className="btn subtle" disabled={busy}
            onClick={() => change(r.body_text, "")}>用这版编辑</button>}</div>
        <p className="prose">{r.body_text}</p>
      </article>)}
    </details>}
  </section>;
}
