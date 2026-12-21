import { useEffect, useState } from "react";
import { RichContent } from "../components/RichContent";
import { Pencil, Plus, Search, Trash2 } from "lucide-react";
import type { AtlasApi } from "../lib/api";
import { problem, stamp } from "../lib/display";
import type { ContactProfile, MemoryFact } from "../lib/types";

interface Props {
  api: AtlasApi; coreDocs: Record<string, string>; facts: MemoryFact[]; contacts: ContactProfile[];
  section?: string; onRefreshAll: () => Promise<void>;
}

const names: Record<string,string> = { PROFILE: "关于我", PREFERENCES: "工作偏好", ACTIVE_STATE: "最近在做" };
const roles: Record<string,string> = { student: "学生", collaborator: "合作者", editor: "编辑", advisor: "导师", staff: "教务" };

export function MemoryView(props: Props) {
  return <Library key={props.section || "notes"} {...props}/>;
}

function Library({ api, coreDocs, facts, contacts, section, onRefreshAll }: Props) {
  const [doc, setDoc] = useState("PROFILE");
  const [edits, setEdits] = useState<Record<string,string>>({});
  const [results, setResults] = useState<MemoryFact[] | null>(null);
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [adding, setAdding] = useState(false);
  const [contact, setContact] = useState<ContactProfile>();
  const [removing, setRemoving] = useState("");
  useEffect(() => { setResults(null); }, [query]);

  async function run(task: () => Promise<unknown>, success = "") {
    setError(""); setBusy(true); setStatus("");
    try {
      await task();
      if (success) {
        await onRefreshAll();
        setAdding(false); setContact(undefined); setStatus(success);
      }
    } catch (err) { setError(problem(err, "操作未完成，请重试。")); }
    finally { setBusy(false); }
  }
  function discardEdit() {
    setEdits(previous => {
      const next = {...previous};
      delete next[doc];
      return next;
    });
  }
  const people = section === "contacts";
  const visible = results ?? facts;
  const term=query.trim().toLowerCase();
  const matches=contacts.filter(c=>[c.display_name,...c.addresses,roles[c.relationship]].some(v=>v?.toLowerCase().includes(term)));
  return <section className="stack reading library">
    {error && <p role="alert">{error}</p>}
    {status && <p role="status">{status}</p>}
    {section === "profile" ? <>
      <h1>个人偏好</h1>
      <div className="action-row profile-choices">{Object.entries(names).map(([key,label]) =>
        <button key={key} className="btn subtle" aria-pressed={doc === key}
          disabled={busy} onClick={() => { setDoc(key); setStatus(""); }}>{label}</button>)}</div>
      {!(doc in coreDocs) ? <p>个人偏好暂时无法读取。</p> : edits[doc] === undefined ? <>
        <article className="profile-doc">
          <RichContent localOnly markdown={coreDocs[doc].trim() || "还没有内容。"}/>
        </article>
        <div><button className="btn" onClick={() => { setEdits({...edits,[doc]:coreDocs[doc]}); setStatus(""); }}>
          <Pencil size={15}/>编辑</button></div>
      </> : <>
        <textarea aria-label={names[doc]} className="textarea" rows={12} value={edits[doc]} disabled={busy}
          onChange={e => setEdits({...edits,[doc]:e.target.value})}/>
        <div className="action-row">
          <button className="btn btn--primary" disabled={busy || edits[doc] === coreDocs[doc]}
            onClick={() => void run(async () => {
              await api.updateCoreMemory(doc, edits[doc]);
              discardEdit();
            }, "已保存")}>保存</button>
          <button className="btn" disabled={busy} onClick={discardEdit}>取消</button>
        </div>
      </>}
    </> : <>
      <header className="action-row spread"><h1>{people ? "联系人" : "笔记"}</h1>
        <button className="btn" onClick={() => { setAdding(!adding); setContact(undefined); setRemoving(""); }}>{adding ? "取消" : <><Plus size={16}/>{people ? "添加联系人" : "写笔记"}</>}</button></header>
      {adding && <form key={contact?.contact_id || "new"} className="stack" onSubmit={e => {
        e.preventDefault();
        const form = new FormData(e.currentTarget);
        const get = (key: string) => String(form.get(key)).trim();
        void run(async () => {
          if (people) await api.upsertContact({
            contact_id:contact?.contact_id, display_name:get("name"), relationship:get("role"),
            addresses:get("addr").split(/[,，、;；\n]+/).map(x=>x.trim()).filter(Boolean),
            style_rules_md:get("style"), language_pref:get("language"), notes_md:get("notes")
          });
          else {
            await api.createFact({ title:get("name"), content:get("content"), scope:get("scope"), tags:[get("scope")] });
            setQuery(""); setResults(null);
          }
        }, "已保存");
      }}>
        <label className="field-group">{people ? "姓名" : "标题"}<input className="input" name="name" defaultValue={contact?.display_name} required/></label>
        {people ? <>
          <label className="field-group">身份<select className="select" name="role" defaultValue={contact?.relationship}>
            {contact && !roles[contact.relationship] && <option value={contact.relationship}>其他</option>}{Object.entries(roles).map(([key,v]) =>
            <option value={key} key={key}>{v}</option>)}</select></label>
          <label className="field-group">邮箱或账号<input className="input" name="addr" placeholder="多个地址用逗号分隔"
            defaultValue={contact?.addresses.join("，")} required/></label>
          <label className="field-group">回复语言<select name="language" className="select" defaultValue={contact?.language_pref}>
            <option value="zh-CN">简体中文</option><option value="en">英文</option>
            {contact && !["zh-CN","en"].includes(contact.language_pref) && <option value={contact.language_pref}>沿用原语言</option>}
          </select></label>
          <label className="field-group">沟通偏好<textarea className="textarea" name="style" defaultValue={contact?.style_rules_md}/></label>
          <label className="field-group">备注<textarea className="textarea" name="notes" defaultValue={contact?.notes_md}/></label>
        </> : <>
          <label className="field-group">内容<textarea className="textarea" name="content" required/></label>
          <select className="select" aria-label="适用范围" name="scope"><option value="research">科研</option><option value="global">通用</option></select>
        </>}
        <div><button disabled={busy} className="btn btn--primary">保存</button></div>
      </form>}
      {people ? <>
        <div className="library-search"><label><Search size={16}/><input className="input" type="search"
          placeholder="姓名、邮箱或身份" aria-label="查找联系人" value={query} onChange={e=>setQuery(e.target.value)}/></label>
          <small>{matches.length} 人</small></div>
        {!matches.length && <p className="quiet">{term?"没有匹配的联系人。":"还没有联系人。"}</p>}
        {matches.map(c => <article className="entry contact-item" key={c.contact_id}>
          <div className="action-row"><h3><a href={"#projects/members/" + c.contact_id} title="查看成员近况">{c.display_name}</a>
            <small>{roles[c.relationship] || "联系人"}</small></h3>
            <button className="btn subtle" disabled={busy} aria-label={"编辑 "+c.display_name} onClick={()=>{
              setAdding(true); setContact(c); setRemoving(""); setStatus(""); window.scrollTo(0,0);
            }}><Pencil size={15}/>编辑</button>
            <button className="btn icon" disabled={busy} aria-label={"删除 "+c.display_name} onClick={()=>setRemoving(c.contact_id)}>
              <Trash2 size={15}/></button></div>
          {removing===c.contact_id && <div className="action-row">
            <span>移除联系人，保留历史邮件和周报。</span>
            <button className="btn" disabled={busy} onClick={()=>setRemoving("")}>取消</button>
            <button className="btn btn--danger" disabled={busy} onClick={()=>void run(async()=>{
              await api.deleteContact(c.contact_id); setRemoving("");
            },"已删除联系人")}>确认删除</button>
          </div>}
          <p className="address">{c.addresses.join("、")}</p>{c.style_rules_md && <p className="contact-note">{c.style_rules_md}</p>}
        </article>)}
      </> : <>
        <form className="action-row" onSubmit={e => {
          e.preventDefault();
          void run(async () => setResults(query.trim() ? (await api.searchMemory(query.trim())).items : null));
        }}>
          <input type="search" className="input" disabled={busy} aria-label="搜索笔记" value={query} onChange={e => setQuery(e.target.value)} placeholder="查找笔记…"/>
          <button className="btn" disabled={busy}><Search size={15}/>搜索</button>
        </form>
        {!visible.length && <p className="quiet">{results ? "没有匹配的笔记。" : "还没有笔记。"}</p>}
        {visible.map(f => <article className="entry note-entry" key={f.fact_id}>
          <div className="action-row spread"><h3>{f.title}</h3>
            {removing === f.fact_id ? <div className="action-row">
              <button className="btn" onClick={() => setRemoving("")}>取消</button>
              <button disabled={busy} className="btn btn--danger" onClick={() => void run(async () => {
                await api.deleteFact(f.fact_id); setRemoving(""); setResults(null); setQuery("");
              },"已删除")}>确认删除</button>
            </div> : <button className="btn icon" aria-label={"删除 " + f.title} onClick={() => setRemoving(f.fact_id)}><Trash2 size={15}/></button>}
          </div>
          {f.content !== f.title && <p>{f.content}</p>}
          <div className="action-row"><small>{f.scope === "research" ? "科研" : "通用"}</small><time dateTime={f.valid_from}>{stamp(f.valid_from)}</time></div>
        </article>)}
      </>}
    </>}
  </section>;
}
