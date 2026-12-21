import { useCallback, useEffect, useRef, useState } from "react";
import type { AtlasApi } from "./api";
import type { Dashboard } from "./autonomy";
import type { DeskRecord, ProjectRow } from "./projects";
import type { ContactProfile, DraftSummary, DraftTask, Lane, MediaAsset, MemoryFact, OpsApproval, OpsSnapshot } from "./types";
import { AtlasWsClient, type WsStatus } from "./ws";
import { problem } from "./display";

interface Workspace {
  spotlight?: Awaited<ReturnType<AtlasApi["reportDesk"]>>;
  weekly?: Awaited<ReturnType<AtlasApi["reportList"]>>;
  mail: DraftSummary[]; lanes: Lane[]; drafts: DraftTask[]; assets: MediaAsset[]; facts: MemoryFact[]; contacts: ContactProfile[];
  snapshots: OpsSnapshot[]; approvals: OpsApproval[]; projects: ProjectRow[]; items: DeskRecord[];
  docs: Record<string, string>; agenda?: Dashboard;
}
const empty: Workspace = { lanes: [], drafts: [], mail: [], assets: [], facts: [], contacts: [], snapshots: [],
  approvals: [], projects: [], items: [], docs: {} };

export function useWorkspace(api: AtlasApi, page: string) {
  const [data, setData] = useState(empty);
  const [loaded, setLoaded] = useState("");
  const [offline, setOffline] = useState(false);
  const [issues, setIssues] = useState<string[]>([]);
  const [status, setStatus] = useState<WsStatus>("connecting");
  const [revision, setRevision] = useState(0);
  const [stream, setStream] = useState({ id: "", text: "" });
  const request = useRef(0);
  const refresh = useCallback(async () => {
    const version = ++request.current;
    const missing: string[] = [];
    const next = { ...empty };
    const tasks: Promise<void>[] = [];
    async function load<K extends keyof Workspace>(key: K, label: string, task: Promise<Workspace[K]>) {
      try { next[key] = await task; }
      catch (err) { missing.push(problem(err, label)); }
    }
    const desk = page === "desk";
    const projects = page === "projects";
    if (desk) tasks.push(load("spotlight", "周报", api.reportDesk()));
    if (["reports","projects","inbox"].includes(page)) tasks.push(load("weekly", "周报", api.reportList()));
    if (desk || projects || ["chat", "media", "inbox", "reports"].includes(page))
      tasks.push(load("projects", "课题", api.listProjects().then(r => r.projects)));
    if (desk || projects) tasks.push(load("mail", "邮件", api.draftSummaries().then(r => r.drafts)));
    if (page === "inbox")
      tasks.push(load("drafts", "邮件", api.listDrafts().then(r => r.drafts)));
    if (desk || projects) tasks.push(load("agenda", "提醒", api.autonomy()));
    if (desk) tasks.push(load("items", "课题进度", api.desk().then(r => r.items)));
    if (desk || page === "ops")
      tasks.push(load("snapshots", "设备", api.listOpsSnapshots().then(r => r.snapshots)));
    if (desk || page === "ops" || page === "chat")
      tasks.push(load("approvals", "操作请求", api.listApprovals().then(r => r.approvals)));
    if (projects || page === "chat")
      tasks.push(load("lanes", "对话", api.listLanes("chat").then(r => r.lanes.filter(l => l.lane_type === "chat"))));
    if (projects || page === "chat" || page === "media")
      tasks.push(load("assets", "文件", api.listMedia().then(r => r.assets)));
    if (desk || projects || page === "memory" || page === "reports")
      tasks.push(load("contacts", "联系人", api.listContacts().then(r => r.contacts)));
    if (page === "memory" || page === "inbox")
      tasks.push(load("facts", "笔记", api.listFacts().then(r => r.facts)));
    if (page === "memory")
      tasks.push(load("docs", "个人偏好", api.getCoreMemory().then(r => r.docs)));
    await Promise.all(tasks);
    if (version !== request.current) return;
    setIssues(missing);
    setData(next);
    setLoaded(page);
    setOffline(tasks.length > 0 && tasks.length === missing.length);
    setRevision(v => v + 1);
  }, [api,page]);

  const reload = useRef(refresh);
  // Async actions can finish after navigation. Always refresh the active page.
  const refreshActive = useCallback(() => reload.current(), []);
  useEffect(() => {
    reload.current = refresh;
    void refresh();
    return () => { request.current++; };
  }, [refresh]);
  useEffect(() => {
    let timer: number;
    function schedule() {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => void reload.current(), 150);
    }
    const tick = window.setInterval(() => { if (!document.hidden) schedule(); }, 60000);
    window.addEventListener("focus", schedule);
    const ws = new AtlasWsClient(api.config, ev => {
      if (ev.event_type === "turn.delta" && ev.lane_id) {
        const id = ev.lane_id;
        setStream(last => ({ id, text: (last.id === id ? last.text : "") + String(ev.payload.delta ?? "") }));
      } else {
        if (ev.event_type === "turn.completed") setStream(s => s.id === ev.lane_id ? { id: "", text: "" } : s);
        schedule();
      }
    }, setStatus);
    ws.start();
    return () => {
      window.clearTimeout(timer);
      window.clearInterval(tick);
      window.removeEventListener("focus", schedule);
      ws.stop();
    };
  }, [api]);
  const loading = loaded !== page;
  return { ...(loading ? empty : data), loading, offline: !loading && offline, issues: loading ? [] : issues,
    status, revision, refresh: refreshActive, stream };
}
export type WorkspaceData = ReturnType<typeof useWorkspace>;
