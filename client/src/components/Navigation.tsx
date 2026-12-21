import { useEffect, useRef, useState } from "react";
import { Archive, Bell, BookOpen, CalendarDays, ChevronRight, ClipboardCheck,
  ContactRound, FileText, GripVertical, Inbox, Menu, MessagesSquare, Monitor, Moon, NotebookPen, PanelLeft,
  Search, Settings2, Sun, Users, UsersRound, X, type LucideIcon } from "lucide-react";
import type { AtlasApi } from "../lib/api";
import type { WorkspaceData } from "../lib/useWorkspace";
import { Dialog } from "./Dialog";

type Link = { id:string; name:string; icon:LucideIcon; detail?:string };
const group = (title:string, rows:[string,string,LucideIcon][]) => ({
  title, links:rows.map(([id,name,icon])=>({id,name,icon})),
});
const groups = [
  group("工作台", [
    ["desk","今日案头",CalendarDays], ["inbox","邮件",Inbox], ["reports","周报",FileText],
    ["chat","对话",MessagesSquare], ["autonomy","提醒与计划",Bell],
  ]),
  group("研究", [
    ["projects","课题",BookOpen], ["projects/members","成员",Users],
    ["projects/members/meeting","本周组会",UsersRound], ["autonomy/commitments","承诺",ClipboardCheck],
  ]),
  group("资料库", [
    ["media","文件",Archive], ["memory","笔记",NotebookPen], ["memory/contacts","联系人",ContactRound],
  ]),
];
const pages:Link[] = [...groups.flatMap(g=>g.links),
  {id:"ops",name:"设备与操作",icon:Monitor}, {id:"memory/profile",name:"个人偏好",icon:Settings2},
  {id:"autonomy/settings",name:"自动整理与提醒",icon:Bell}, {id:"chat/new",name:"新对话",icon:MessagesSquare}];
const shortcut = /Mac|iPhone|iPad/.test(navigator.platform) ? "⌘ K" : "Ctrl K";
const orderKey = "atlas.navigation.order";
function remember(key:string,value:string){
  try {localStorage.setItem(key,value);} catch { /* Use in-memory preferences if storage is disabled. */ }
}
function initialOrder() {
  try {
    const saved:unknown=JSON.parse(localStorage.getItem(orderKey) || "[]");
    if(Array.isArray(saved) && saved.every(s=>typeof s==="string")) return saved as string[];
  } catch { /* Ignore stale preferences. */ }
  return [] as string[];
}

function JumpTo({api,close}:{api:AtlasApi;close:()=>void}) {
  const [query,setQuery]=useState("");
  const [items,setItems]=useState<Link[]>([]);
  const [selected,setSelected]=useState(0);
  const [hint,setHint]=useState("正在读取课题和成员…");
  const results=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    let active=true;
    Promise.allSettled([api.listProjects(),api.listContacts()]).then(([projects,contacts])=>{
      if(!active) return;
      const extra:Link[]=[];
      if(projects.status==="fulfilled") for(const p of projects.value.projects) {
        extra.push({id:"projects/"+p.project_id,name:p.name,icon:BookOpen,detail:"课题 · "+p.owner});
      }
      if(contacts.status==="fulfilled") for(const c of contacts.value.contacts) {
        extra.push({id:"projects/members/"+c.contact_id,name:c.display_name,icon:ContactRound,detail:c.addresses[0] || "成员"});
      }
      setItems(extra);
      setHint(projects.status==="rejected" || contacts.status==="rejected" ? "部分课题或成员暂时无法读取。" : "");
    });
    return ()=>{active=false;};
  },[api]);
  const term=query.trim().toLowerCase();
  const hits=[...pages,...items].filter(item=>(item.name+" "+(item.detail || "")).toLowerCase().includes(term));
  useEffect(()=>{results.current?.children[selected]?.scrollIntoView({block:"nearest"});},[selected,query]);
  return <Dialog title="快速查找" close={close}>
    <div className="jump-input"><Search size={18}/>
      <input aria-label="查找页面、课题或成员" role="combobox" aria-controls="jump-results" aria-expanded="true"
        aria-activedescendant={hits[selected] ? "jump-"+selected : undefined}
        value={query} placeholder="输入页面、课题、姓名或邮箱" onChange={e=>{setQuery(e.target.value);setSelected(0);}}
        onKeyDown={e=>{
          if(e.nativeEvent.isComposing || !hits.length) return;
          if(e.key==="ArrowDown" || e.key==="ArrowUp"){
            e.preventDefault();setSelected((selected+hits.length+(e.key==="ArrowDown"?1:-1))%hits.length);
          }
          if(e.key==="Enter" && hits[selected]) {e.preventDefault();window.location.hash=hits[selected].id;close();}
        }}/>
    </div>
    <div id="jump-results" role="listbox" aria-label="查找结果" className="jump-list" ref={results}>
      {hits.map(({id,name,icon:Icon,detail},i)=><a href={"#"+id} key={id} id={"jump-"+i} role="option" tabIndex={-1}
        aria-selected={selected===i} className="rail-row" onClick={close}>
        <Icon size={16}/><span>{name}</span>{detail && <small>{detail}</small>}
      </a>)}
    </div>
    <div className="jump-foot" role="status">{hint || (hits.length ? <><kbd>↑</kbd><kbd>↓</kbd> 选择 <kbd>Enter</kbd> 打开 <kbd>Esc</kbd> 关闭</> : "没有匹配的页面、课题或成员。")}</div>
  </Dialog>;
}

type Props={api:AtlasApi; data:WorkspaceData; path:string; dark:boolean; theme:()=>void; settings:()=>void};
export function Navigation({api,data,path,dark,theme,settings}:Props) {
  const [collapsed,setCollapsed]=useState(()=>{try{return localStorage.getItem("atlas.rail")==="closed";}catch{return false;}});
  const [drawer,setDrawer]=useState(false);
  const [search,setSearch]=useState(false);
  const [order,setOrder]=useState(initialOrder);
  const [target,setTarget]=useState("");
  const [status,setStatus]=useState("");
  const panel=useRef<HTMLDialogElement>(null);
  const drag=useRef("");
  const [page,section,view]=path.split("/");
  const current=pages.filter(p=>path===p.id || path.startsWith(p.id+"/")).sort((a,b)=>b.id.length-a.id.length)[0] || pages[0];
  const parent=groups.find(g=>g.links.some(p=>p.id===current.id))?.title;
  const subtitle=page==="projects" ? (section==="members"?data.contacts.find(c=>c.contact_id===view)?.display_name:
    data.projects.find(p=>p.project_id===section)?.name) :
    page==="chat"?data.lanes.find(l=>l.lane_id===section)?.title:
    page==="inbox"?data.drafts.find(d=>d.draft_id===section)?.subject:
    page==="media"?data.assets.find(a=>a.asset_id===section)?.filename:
    page==="reports"?data.weekly?.reports.find(r=>r.id===section)?.filename:undefined;
  useEffect(()=>{
    const onKey=(e:KeyboardEvent)=>{
      if(e.isComposing || !(e.metaKey || e.ctrlKey) || e.key.toLowerCase()!=="k") return;
      if(document.querySelector("dialog[open]") && !search && !drawer) return;
      e.preventDefault();setDrawer(false);setSearch(!search);
    };
    window.addEventListener("keydown",onKey);
    return ()=>window.removeEventListener("keydown",onKey);
  },[search,drawer]);
  useEffect(()=>{setDrawer(false);setSearch(false);},[path]);
  useEffect(()=>{
    if(!drawer) return;
    const el=panel.current!;
    el.showModal();
    const desktop=matchMedia("(min-width: 1025px)");
    const onResize=()=>{if(desktop.matches)setDrawer(false);};
    desktop.addEventListener("change",onResize);
    return ()=>{el.close();desktop.removeEventListener("change",onResize);};
  },[drawer]);
  function collapse(){
    remember("atlas.rail",collapsed?"open":"closed");setCollapsed(!collapsed);
  }
  function move(ids:string[],from:string,to:string){
    const a=ids.indexOf(from),b=ids.indexOf(to);
    if(a<0 || b<0 || a===b) return;
    const next=ids.slice();
    next.splice(a,1);next.splice(b,0,from);
    const saved=[...order.filter(id=>!ids.includes(id)),...next];
    setOrder(saved);remember(orderKey,JSON.stringify(saved));
    setStatus(pages.find(p=>p.id===from)?.name+" 已移至本组第 "+(b+1)+" 位");
  }
  function sidebar(mobile:boolean){
    return <>
      <div className="rail-head">
        <a className="wordmark" href="#desk" onClick={()=>setDrawer(false)} aria-label="Atlas 首页">
          <svg width="25" height="26" viewBox="0 0 26 27" aria-hidden="true" fill="none">
            <path d="m2 4 16-2 6 3v18l-16 2-6-3Z" fill="var(--color-paper-2)" stroke="currentColor" strokeLinejoin="round"/>
            <path d="M2.5 4.5 8 7v17.5l-5.5-3Z" fill="currentColor"/>
            <path d="M8 7 24 5M5 4l5 2" stroke="currentColor"/>
            <path d="m10 21 4.4-12 2.6-.3 5 10.8-3.5.4-1.1-2.8-4.4.5-1 3.2Zm3.6-5.1 3-.4-1.6-4Z" fill="currentColor" fillRule="evenodd"/>
          </svg>Atlas
        </a>
        <button className="btn icon" aria-label={mobile?"关闭目录":"收起侧栏"} title={mobile?"关闭目录":"收起侧栏"}
          onClick={mobile?()=>setDrawer(false):collapse}>{mobile?<X size={18}/>:<PanelLeft size={17}/>}</button>
      </div>
      <button className="rail-row rail-search" onClick={()=>{setDrawer(false);setSearch(true);}}>
        <Search size={17}/><span>搜索</span><kbd>{shortcut}</kbd>
      </button>
      <nav className="rail-index" aria-label="主导航">
        {groups.map(g=>{
          const links=[...g.links].sort((a,b)=>(order.indexOf(a.id)+1 || 999)-(order.indexOf(b.id)+1 || 999));
          const ids=links.map(p=>p.id);
          return <section key={g.title}><h2>{g.title}</h2>
            {links.map(({id,name,icon:Icon},i)=><div key={id} className="rail-place" data-target={target===id || undefined}
              onDragOver={e=>{if(ids.includes(drag.current)){e.preventDefault();setTarget(id);}}}
              onDrop={e=>{e.preventDefault();move(ids,drag.current,id);setTarget("");}}>
              {!mobile && <span className="rail-grip" draggable aria-hidden="true" title="拖动调整顺序"
                onDragStart={e=>{drag.current=id;e.dataTransfer.effectAllowed="move";e.dataTransfer.setData("text/plain",name);}}
                onDragEnd={()=>{drag.current="";setTarget("");}}><GripVertical size={14}/></span>}
              <a className="rail-row" href={"#"+id} aria-current={current.id===id?"page":undefined}
                aria-keyshortcuts="Alt+ArrowUp Alt+ArrowDown" onClick={()=>setDrawer(false)}
                onKeyDown={e=>{if(e.altKey && ["ArrowUp","ArrowDown"].includes(e.key)){
                  e.preventDefault();move(ids,id,ids[i+(e.key==="ArrowUp"?-1:1)]);
                }}}><Icon size={17}/><span>{name}</span></a>
            </div>)}
          </section>;
        })}
      </nav>
      <div className="rail-foot">
        <a className="rail-row" aria-current={page==="ops"?"page":undefined} href="#ops" onClick={()=>setDrawer(false)}><Monitor size={17}/>设备与操作</a>
        <button className="rail-row" onClick={()=>{setDrawer(false);settings();}}><Settings2 size={17}/>设置</button>
      </div>
    </>;
  }
  return <>
    {!collapsed && <aside className="rail desktop-rail">{sidebar(false)}</aside>}
    {drawer && <dialog className="rail mobile-rail" ref={panel} aria-label="目录" onCancel={()=>setDrawer(false)}
      onClick={e=>{if(e.target===e.currentTarget && e.clientX>=e.currentTarget.getBoundingClientRect().right)setDrawer(false);}}>
      {sidebar(true)}
    </dialog>}
    <header className="page-bar">
      <button className="btn icon menu-button" aria-label="打开目录" onClick={()=>setDrawer(true)}><Menu size={19}/></button>
      {collapsed && <button className="btn icon expand-button" title="展开侧栏" aria-label="展开侧栏" onClick={collapse}><PanelLeft size={17}/></button>}
      <nav aria-label="当前位置" className="trail">
        {parent && <span className="trail-parent">{parent}<ChevronRight size={13}/></span>}
        <a href={"#"+current.id}><current.icon size={16}/>{current.name}</a>
        {subtitle && <><ChevronRight size={13}/><span className="trail-title">{subtitle}</span></>}
      </nav>
      <div className="page-tools">
        {data.status==="closed" && !data.offline && <button className="btn subtle" onClick={settings}>正在重连</button>}
        <button className="btn icon quick-search" title="快速查找" aria-label="快速查找" onClick={()=>setSearch(true)}><Search size={17}/></button>
        <button className="btn icon" aria-label={dark?"切换到浅色":"切换到深色"} title={dark?"浅色":"深色"}
          onClick={theme}>{dark?<Sun size={17}/>:<Moon size={17}/>}</button>
        <button className="btn icon" aria-label="页面设置" title="设置" onClick={settings}><Settings2 size={17}/></button>
      </div>
    </header>
    <span className="sr-only" role="status">{status}</span>
    {search && <JumpTo api={api} close={()=>setSearch(false)}/>}
  </>;
}
