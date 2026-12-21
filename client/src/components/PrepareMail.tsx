import { useId, useState } from "react";
import { MailPlus } from "lucide-react";
import type { AtlasApi } from "../lib/api";
import type { ContactProfile } from "../lib/types";
import { problem } from "../lib/display";
import { Dialog } from "./Dialog";

type Props = {
  api: AtlasApi; contact?: Pick<ContactProfile,"display_name"|"addresses">; subject: string;
  body: string; label: string; noticeId?: string; disabled?: boolean;
};

export function PrepareMail({ api, contact, subject, body, label, noticeId, disabled }: Props) {
  const [open,setOpen] = useState(false);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  const [saved,setSaved] = useState("");
  const addressListId = "feedback-addresses-" + useId().replace(/:/g, "");
  const addresses = contact?.addresses.filter(s=>/^[^@\s,]+@[^@\s,]+$/.test(s)) ?? [];
  if (saved) return <div role="status">{error} <a href={"#inbox/"+saved}>查看已存草稿</a></div>;
  return <>
    <button type="button" className="btn btn--primary" disabled={disabled} onClick={()=>{setOpen(true);setError("");}}>
      <MailPlus size={16}/>{label}</button>
    {open && <Dialog title={label} close={()=>setOpen(false)} busy={busy}>
      <form className="project-fields mail-form" onSubmit={async e=>{
        e.preventDefault();
        if (busy) return;
        const form = new FormData(e.currentTarget);
        const value = (name:string)=>String(form.get(name) ?? "").trim();
        setBusy(true); setError("");
        try {
          const {draft}=await api.composeDraft({channel:"sandbox", recipients:[value("address")],
            subject:value("subject"), body_text:value("body")});
          setSaved(draft.draft_id);
          if (noticeId) {
            try { await api.updateAutonomy({path:"notices/"+noticeId as `notices/${string}`,body:{choice:"ack"}}); }
            catch { setError("草稿已保存，提醒状态有变化。"); return; }
          }
          window.location.hash="inbox/"+draft.draft_id;
        } catch (err) { setError(problem(err,"未能保存，请核对收件人和正文。")); }
        finally { setBusy(false); }
      }}>
        <label className="field-group">收件人{contact && " · "+contact.display_name}
          <input className="input" name="address" type="email" list={addressListId}
            defaultValue={addresses.length===1 ? addresses[0] : ""} placeholder={addresses.length>1?"选择一个邮箱":"填写邮箱"} disabled={busy} required/>
          <datalist id={addressListId}>{addresses.map(a=><option key={a} value={a}/>)}</datalist>
        </label>
        <label className="field-group">主题<input className="input" name="subject" defaultValue={subject} required disabled={busy}/></label>
        <label className="field-group">正文<textarea className="textarea" name="body" defaultValue={body} rows={6} required disabled={busy}/></label>
        {error && <p role="alert">{error}</p>}
        <div className="action-row spread"><small>仅保存模拟草稿，收件人不会收到邮件。</small>
          <button className="btn btn--primary" disabled={busy}>{busy?"正在保存…":"保存并核对"}</button></div>
      </form>
    </Dialog>}
  </>;
}
