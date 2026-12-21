import { useEffect, useRef, useState } from "react";
import { ChevronDown, ChevronRight, Download, File, FileMusic, FileSpreadsheet, FileText, FileVideo, Image, Search, Trash2, Upload } from "lucide-react";
import { AtlasHttpError, isTauriRuntime, type AtlasApi } from "../lib/api";
import { fileKinds, parseStates, problem, stamp } from "../lib/display";
import type { MediaAsset } from "../lib/types";
import type { ProjectRow } from "../lib/projects";
import { RichContent } from "../components/RichContent";
import { Collect } from "../components/Collect";
import { Dialog } from "../components/Dialog";

const fileIcons = {image:Image, video:FileVideo, audio:FileMusic, data:FileSpreadsheet, document:FileText, other:File};
function FileIcon({kind}:{kind:MediaAsset["media_kind"]}) {
  const Icon=fileIcons[kind] ?? File;
  return <Icon size={18}/>;
}

interface Props {
  api: AtlasApi; assets: MediaAsset[]; projects: ProjectRow[]; assetId?: string;
  onRefreshAll: () => Promise<void>; onOpenLightbox: (asset: MediaAsset) => void;
}

export function MediaView({ api, assets, projects, assetId, onRefreshAll, onOpenLightbox }: Props) {
  const [filter, setFilter] = useState("all");
  const [query, setQuery] = useState("");
  const [trash, setTrash] = useState(false);
  const [offset, setOffset] = useState(0);
  const [results, setResults] = useState<{ assets: MediaAsset[]; more: boolean }>();
  const [searchError, setSearchError] = useState("");
  const [removing, setRemoving] = useState<MediaAsset>();
  const [notice, setNotice] = useState("");
  const [parsed, setParsed] = useState<{ id: string; text: string }>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const ref = useRef<HTMLInputElement>(null);
  const [older, setOlder] = useState<MediaAsset>();
  const missing = assetId && !assets.some(a=>a.asset_id===assetId) ? assetId : undefined;
  useEffect(() => {
    setError("");
    if (!missing) return;
    let mounted=true;
    api.getMedia(missing).then(({asset})=>{ if (mounted) setOlder(asset); })
      .catch(()=>{ if (mounted) setError("找不到这份文件。"); });
    return ()=>{ mounted=false; };
  }, [api, missing]);
  const inTrash = trash && !assetId;
  // The workspace holds at most 100 recent files. Search the full vault, including older files.
  const remote = !assetId && (inTrash || !!query.trim() || filter !== "all" || assets.length >= 100);
  useEffect(() => {
    setSearchError("");
    if (!remote) return;
    let live = true;
    const timer = window.setTimeout(() => {
      api.searchMedia(query.trim(), filter, inTrash, offset).then(page => {
        if (!live) return;
        if (!page.assets.length && offset) setOffset(0);
        else setResults(page);
      }).catch(e => { if (live) setSearchError(problem(e, "读取文件列表失败，请重试。")); });
    }, query.trim() ? 200 : 0);
    return () => { live = false; window.clearTimeout(timer); };
  }, [api, assets, remote, query, filter, inTrash, offset]);
  const visible = missing ? (older?.asset_id===missing ? [older] : []) :
    assetId ? assets.filter(a => a.asset_id === assetId) : remote ? results?.assets ?? [] : assets;

  function resetPage(next = 0) {
    setResults(undefined); setOffset(next); setError(""); setNotice("");
  }

  async function run(action: () => Promise<unknown>) {
    setBusy(true); setError("");
    try { await action(); }
    catch (e) {
      if (e instanceof AtlasHttpError && e.status === 409) {
        try {
          const { detail } = JSON.parse(e.response);
          if (typeof detail === "string") { setError(detail); return; }
        } catch { /* Fall back to the standard error for non-JSON responses. */ }
      }
      setError(problem(e, "文件操作未完成，请检查连接和文件后重试。"));
    }
    finally { setBusy(false); }
  }
  async function upload(files?: File[]) {
    await run(async () => {
      if (files) for (const file of files) await api.uploadBrowserFile(file);
      else await api.pickAndUploadNativeFile();
    });
    await onRefreshAll();
    resetPage(); setQuery(""); setFilter("all");
  }
  function move(asset: MediaAsset, restore: boolean) {
    void run(async () => {
      if (restore) await api.restoreMedia(asset.asset_id);
      else await api.deleteMedia(asset.asset_id);
      setRemoving(undefined); setOlder(undefined); setParsed(undefined);
      if (assetId) window.location.hash = "media";
      resetPage(offset);
      setNotice("「" + asset.filename + "」" + (restore ? "已恢复到文件列表。" : "已移入回收站。"));
      await onRefreshAll();
    });
  }
  return <section className="reading stack library">
    <header className="action-row spread"><h1>{inTrash ? "回收站" : "文件"}</h1>
      {assetId ? <a href="#media">全部文件</a> : <div className="action-row">
        <button className="btn subtle" disabled={busy} onClick={() => {
          setTrash(!trash); setQuery(""); setFilter("all"); resetPage();
        }}>{inTrash ? "返回文件" : "回收站"}</button>
        <input type="file" multiple hidden ref={ref} onChange={e => {
          if (e.target.files?.length) void upload(Array.from(e.target.files)); e.target.value = "";
        }}/>
        {!inTrash && <button className="btn btn--primary" disabled={busy} onClick={() => isTauriRuntime() ? void upload() : ref.current?.click()}>
          <Upload size={16}/>添加文件</button>}
      </div>}
    </header>
    {!assetId && <div className="library-search">
      <label><Search size={16}/><input type="search" className="input" aria-label="搜索文件名或摘要" placeholder="搜索文件名或摘要" value={query}
        maxLength={200} onChange={e => { setQuery(e.target.value); resetPage(); }}/></label>
      <select className="select" value={filter} onChange={e => { setFilter(e.target.value); resetPage(); }} aria-label="文件类型">
        <option value="all">全部类型</option>
        {Object.entries(fileKinds).map(([key,label]) => <option key={key} value={key}>{label}</option>)}
      </select>
    </div>}
    {removing && <Dialog title="删除文件？" busy={busy} close={() => { setRemoving(undefined); setError(""); }}>
      <div className="project-fields">
        <p>「{removing.filename}」将移入回收站。原件会保留，可随时恢复。</p>
        {error && <p role="alert">{error}</p>}
        <div className="action-row spread">
          <button className="btn" disabled={busy} onClick={() => { setRemoving(undefined); setError(""); }}>取消</button>
          <button className="btn btn--danger" disabled={busy} onClick={() => move(removing, false)}>确认删除</button>
        </div>
      </div>
    </Dialog>}
    {busy && <p role="status">正在处理文件…</p>}
    {notice && <p role="status">{notice}</p>}
    {error && !removing && <p role="alert">{error}</p>}
    {searchError && <p role="alert">{searchError}<button className="btn" onClick={() => void onRefreshAll()}>重试</button></p>}
    {!visible.length && !error && !searchError && <p className="quiet" role="status">{assetId ? "正在打开文件…" :
      remote && !results ? "正在读取文件…" : query.trim() || filter !== "all" ? "没有匹配的文件。" :
      inTrash ? "回收站是空的。" : "还没有文件。"}</p>}
    <div className="file-list">
    {visible.map(a => inTrash ? <article key={a.asset_id} className="entry">
      <h3>{a.filename}</h3>
      <div className="action-row"><small>{fileKinds[a.media_kind]}</small>
        <small>{Math.max(1,Math.round(a.size_bytes / 1024))} KB</small>
        <button className="btn" disabled={busy} onClick={() => move(a, true)}>恢复文件</button></div>
    </article> : <details key={(assetId?"detail-":"row-")+a.asset_id} className="file-record" open={!!assetId}>
      <summary>
        <FileIcon kind={a.media_kind}/>
        <span className="file-identity"><strong>{a.filename}</strong>
          <small>{fileKinds[a.media_kind]} · {Math.max(1,Math.round(a.size_bytes / 1024))} KB · {parseStates[a.parse_status]}</small>
        </span>
        <time dateTime={a.created_at}>{stamp(a.created_at)}</time>
        <ChevronRight className="file-closed" size={15}/><ChevronDown className="file-open" size={15}/>
      </summary>
      <div className="file-detail">
      {a.media_kind === "image" && <button className="image-open" onClick={() => onOpenLightbox(a)}>
        <img loading="lazy" src={api.mediaStreamUrl(a.asset_id,false)} alt={a.filename}/></button>}
      {a.media_kind === "video" && <video className="media-video" controls playsInline poster={api.mediaPosterUrl(a.asset_id)} src={api.mediaStreamUrl(a.asset_id)}/>}
      {a.media_kind === "audio" && <audio controls src={api.mediaStreamUrl(a.asset_id,false)}/>}
      {parsed?.id === a.asset_id ? <RichContent localOnly markdown={parsed.text || "暂无可读内容。"}/> :
        a.l1_summary && <p>{a.l1_summary}</p>}
      <div className="action-row">
        {parsed?.id === a.asset_id ? <button className="btn" onClick={() => setParsed(undefined)}>收起</button> :
          <button className="btn" disabled={busy || a.parse_status !== "ready"} onClick={() => void run(async () => {
            const r = await api.getMediaParsed(a.asset_id); setParsed({id:a.asset_id,text:r.markdown || r.l1_summary});
          })}>查看内容</button>}
        <button className="btn subtle" disabled={busy} onClick={() => void run(() => api.downloadAssetToDisk(a))}><Download size={15}/>下载</button>
        {/\.pdf$/i.test(a.filename) && <button className="btn subtle" disabled={busy}
          onClick={() => void run(async () => {
            const {id} = await api.importReport(a.asset_id);
            window.location.hash = "reports/" + id;
          })}>核对周报</button>}
        <Collect api={api} projects={projects} kind="media" id={a.asset_id} text={a.l1_summary || a.filename} onSaved={() => void onRefreshAll()}/>
        <button className="btn subtle btn--danger" disabled={busy} onClick={() => { setRemoving(a); setError(""); setNotice(""); }}>
          <Trash2 size={15}/>删除</button>
      </div>
    </div></details>)}
    </div>
    {remote && results && (offset > 0 || results.more) && <div className="action-row spread">
      <button className="btn" disabled={busy || !offset} onClick={() => resetPage(offset - 50)}>上一页</button>
      <span className="quiet">第 {offset / 50 + 1} 页</span>
      <button className="btn" disabled={busy || !results.more} onClick={() => resetPage(offset + 50)}>下一页</button>
    </div>}
  </section>;
}
