import type { Report, ReportSummary, Review } from "./reports";
import { invoke } from "@tauri-apps/api/core";
import { open, save } from "@tauri-apps/plugin-dialog";
import type { DeskRecord, Project, ProjectDetail, ProjectRow, Section, Source, SourceType } from "./projects";
import type { Command, Dashboard, HistoryEvent } from "./autonomy";
import type {
  ChatMessage,
  ContactProfile,
  PersonBrief,
  MemberSummary,
  DraftSummary,
  DraftTask,
  HealthInfo,
  Lane,
  MediaAsset,
  MemoryFact,
  OpsApproval,
  OpsSnapshot,
  ServerConfig,
} from "./types";

const CONFIG_STORAGE_KEY = "atlas.server.config.v1";

export function loadServerConfig(): ServerConfig {
  try {
    const raw = localStorage.getItem(CONFIG_STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<ServerConfig>;
      if (parsed.serverUrl && parsed.token) {
        return { serverUrl: parsed.serverUrl, token: parsed.token };
      }
    }
  } catch {
    // ignore storage errors
  }
  return {
    serverUrl: "http://127.0.0.1:8787",
    token: "atlas-dev-token",
  };
}

export function saveServerConfig(cfg: ServerConfig): void {
  localStorage.setItem(CONFIG_STORAGE_KEY, JSON.stringify(cfg));
}

export function isTauriRuntime(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
}

export class AtlasHttpError extends Error {
  constructor(readonly status: number, readonly response: string) {
    super(`HTTP ${status}: ${response}`);
  }
}

export class AtlasApi {
  constructor(public config: ServerConfig) {}

  private base(): string {
    return this.config.serverUrl.replace(/\/+$/, "");
  }

  private headers(extra?: Record<string, string>): Record<string, string> {
    return {
      Authorization: `Bearer ${this.config.token}`,
      ...extra,
    };
  }

  private async request<T>(path: string, init?: RequestInit): Promise<T> {
    const resp = await fetch(`${this.base()}${path}`, {
      ...init,
      headers: {
        ...this.headers(),
        ...(init?.headers as Record<string, string> | undefined),
      },
    });
    if (!resp.ok) {
      const text = await resp.text();
      throw new AtlasHttpError(resp.status, text || resp.statusText);
    }
    return (await resp.json()) as T;
  }

  mediaStreamUrl(assetId: string, preferPreview = true): string {
    const q = new URLSearchParams({
      prefer_preview: String(preferPreview),
      token: this.config.token,
    });
    return `${this.base()}/api/v1/media/${assetId}/stream?${q.toString()}`;
  }

  mediaPosterUrl(assetId: string): string {
    const q = new URLSearchParams({ token: this.config.token });
    return `${this.base()}/api/v1/media/${assetId}/poster?${q.toString()}`;
  }

  getHealth(): Promise<HealthInfo> {
    return this.request<HealthInfo>("/health");
  }

  autonomy(): Promise<Dashboard> {
    return this.request("/api/v1/autonomy");
  }

  autonomyCount(): Promise<{ count: number }> {
    return this.request("/api/v1/autonomy/count");
  }

  autonomyHistory(before?: number): Promise<{ events: HistoryEvent[] }> {
    return this.request("/api/v1/autonomy/history" + (before ? "?before=" + before : ""));
  }

  updateAutonomy(command: Command): Promise<unknown> {
    const put = /^(schedule|projects\/|rules\/|commitments\/[^/]+$)/.test(command.path);
    return this.request("/api/v1/autonomy/" + command.path, {
      method: put ? "PUT" : "POST",
      headers: { "Content-Type": "application/json" },
      body: "body" in command ? JSON.stringify(command.body) : undefined,
    });
  }

  desk(): Promise<{ items: DeskRecord[] }> {
    return this.request("/api/v1/desk");
  }

  noteProposal(text: string): Promise<{ project_id: string | null; contact_id: string | null;
    project: { project_id: string; name: string; owner: string; goal: string } | null;
    contact: { contact_id: string; display_name: string; addresses: string[] } | null;
    reason: string; draft: string }> {
    return this.request("/api/v1/notes/proposal", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text }),
    });
  }

  listProjects(): Promise<{ projects: ProjectRow[] }> {
    return this.request("/api/v1/projects");
  }

  projectDetail(id: string): Promise<ProjectDetail> {
    return this.request(`/api/v1/projects/${encodeURIComponent(id)}`);
  }

  projectSources(kind: Exclude<SourceType, "manual">, query: string): Promise<{ sources: Source[] }> {
    return this.request(`/api/v1/project-sources/${kind}?q=${encodeURIComponent(query)}`);
  }

  saveProjectRecord(
    projectId: string | undefined, section: "project" | Section, itemId: string | undefined,
    body: Record<string, string | null>, version?: string,
  ): Promise<{ project: Project } | { item: { id: string } }> {
    const base = "/api/v1/projects" + (projectId ? "/" + encodeURIComponent(projectId) : "");
    const path = section === "project" ? base
      : base + "/" + section + (itemId ? "/" + encodeURIComponent(itemId) : "");
    return this.request(path, {
      method: version ? "PUT" : "POST",
      headers: { "Content-Type": "application/json", ...(version ? { "If-Match": `"${version}"` } : {}) },
      body: JSON.stringify(body),
    });
  }

  listLanes(laneType?: string, includeArchived = false): Promise<{ lanes: Lane[]; context_soft_limit: number }> {
    const q = new URLSearchParams();
    if (laneType) q.set("lane_type", laneType);
    if (includeArchived) q.set("include_archived", "true");
    return this.request("/api/v1/lanes" + (q.toString() ? "?" + q : ""));
  }

  editChat(laneId: string, change: { title: string } | { status: Lane["status"] }): Promise<{ lane: Lane }> {
    return this.request(`/api/v1/lanes/${encodeURIComponent(laneId)}`, {
      method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(change),
    });
  }

  createLane(title: string, lane_type: Lane["lane_type"] = "chat", metadata?: Lane["metadata"]): Promise<{ lane: Lane }> {
    return this.request("/api/v1/lanes", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title, lane_type, metadata }),
    });
  }

  getMessages(laneId: string): Promise<{ lane: Lane; messages: ChatMessage[] }> {
    return this.request(`/api/v1/lanes/${encodeURIComponent(laneId)}/messages`);
  }

  postMessage(
    laneId: string,
    content_md: string,
    media_ids: string[] = [],
  ): Promise<{ user_message: ChatMessage; assistant_message: ChatMessage; context_budget: Record<string, unknown> }> {
    return this.request(`/api/v1/lanes/${encodeURIComponent(laneId)}/messages`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content_md, media_ids }),
    });
  }

  compactLane(laneId: string): Promise<{ lane: Lane; checkpoint_summary: string }> {
    return this.request(`/api/v1/lanes/${encodeURIComponent(laneId)}/compact`, { method: "POST" });
  }

  // Media upload: supports both browser File (chunked/multipart) & Tauri native Rust disk streaming
  async uploadBrowserFile(file: File): Promise<MediaAsset> {
    const form = new FormData();
    form.append("file", file);
    const resp = await fetch(`${this.base()}/api/v1/media/upload?sync_parse=true`, {
      method: "POST",
      headers: this.headers(),
      body: form,
    });
    if (!resp.ok) {
      throw new Error(`Upload failed: HTTP ${resp.status}`);
    }
    const data = (await resp.json()) as { asset: MediaAsset };
    return data.asset;
  }

  async pickAndUploadNativeFile(): Promise<MediaAsset | null> {
    if (!isTauriRuntime()) {
      return null;
    }
    const selected = await open({ multiple: false, directory: false });
    if (!selected || Array.isArray(selected)) {
      return null;
    }
    const result = await invoke<{ asset: MediaAsset }>("upload_file_chunked", {
      serverUrl: this.base(),
      token: this.config.token,
      filePath: selected,
    });
    return result.asset;
  }

  async downloadAssetToDisk(asset: MediaAsset): Promise<string | null> {
    if (isTauriRuntime()) {
      const targetPath = await save({ defaultPath: asset.filename });
      if (!targetPath) return null;
      await invoke<number>("download_media_to_local", {
        serverUrl: this.base(),
        token: this.config.token,
        assetId: asset.asset_id,
        targetPath,
      });
      return targetPath;
    }
    const a = document.createElement("a");
    a.href = this.mediaStreamUrl(asset.asset_id, false);
    a.download = asset.filename;
    a.click();
    return asset.filename;
  }

  listMedia(mediaKind?: string): Promise<{ assets: MediaAsset[] }> {
    const q = mediaKind ? `?media_kind=${encodeURIComponent(mediaKind)}` : "";
    return this.request(`/api/v1/media${q}`);
  }

  searchMedia(q: string, kind: string, trash: boolean, offset: number): Promise<{ assets: MediaAsset[]; more: boolean }> {
    const params = new URLSearchParams({ q, trash: String(trash), offset: String(offset) });
    if (kind !== "all") params.set("media_kind", kind);
    return this.request("/api/v1/workspace/media?" + params);
  }

  deleteMedia(id: string): Promise<{ asset_id: string }> {
    return this.request("/api/v1/media/" + encodeURIComponent(id), { method: "DELETE" });
  }

  restoreMedia(id: string): Promise<{ asset_id: string }> {
    return this.request(`/api/v1/media/${encodeURIComponent(id)}/restore`, { method: "POST" });
  }

  getMedia(assetId: string): Promise<{asset: MediaAsset}> {
    return this.request("/api/v1/media/" + encodeURIComponent(assetId));
  }

  getMediaParsed(assetId: string): Promise<{
    asset_id: string;
    parse_status: string;
    l1_summary: string;
    markdown: string;
    metadata: Record<string, unknown>;
  }> {
    return this.request(`/api/v1/media/${encodeURIComponent(assetId)}/parsed`);
  }

  // HITL Draft Review / Revise / Send
  englishOption(id: string): Promise<{ version: number; enabled: boolean; model: boolean }> {
    return this.request(`/api/v1/drafts/${encodeURIComponent(id)}/english-option`);
  }

  composeDraft(payload: {
    channel: "sandbox"; recipients: string[]; subject: string; body_text: string;
  }): Promise<{ draft: DraftTask }> {
    return this.request("/api/v1/drafts/compose", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  }

  ingestExternal(payload: {
    channel: string;
    sender_address: string;
    sender_name: string;
    subject: string;
    body_text: string;
    attachments?: string[];
  }): Promise<{ draft: DraftTask }> {
    const { attachments, ...message } = payload;
    return this.request("/api/v1/inbox/ingest", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...message, media_ids: attachments }),
    });
  }

  draftSummaries(): Promise<{ drafts: DraftSummary[] }> {
    return this.request("/api/v1/drafts?summary=true");
  }

  listDrafts(state?: string): Promise<{ drafts: DraftTask[] }> {
    const q = state ? `?state=${encodeURIComponent(state)}` : "";
    return this.request(`/api/v1/drafts${q}`);
  }

  reviseDraft(
    draftId: string, user_feedback: string | undefined,
    edits?: { edited_body: string; expected_version: number },
  ): Promise<{ draft: DraftTask }> {
    return this.request(`/api/v1/drafts/${encodeURIComponent(draftId)}/revise`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ user_feedback, ...edits }),
    });
  }

  approveSendDraft(
    draftId: string,
    body: { idempotency_key: string; edited_body?: string; expected_version?: number; commit_preference?: boolean },
  ): Promise<{ draft: DraftTask }> {
    return this.request(`/api/v1/drafts/${encodeURIComponent(draftId)}/approve-send`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  }

  mailboxStatus(): Promise<{enabled:boolean; last_sync:string|null; error:string|null}> {
    return this.request("/api/v1/inbox/status");
  }

  pollMailbox(): Promise<{enabled:boolean; processed:number}> {
    return this.request("/api/v1/inbox/poll",{method:"POST"});
  }

  markHandled(id:string, version:number):Promise<{draft:DraftTask}> {
    return this.request("/api/v1/drafts/"+encodeURIComponent(id)+"/handled",{
      method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({expected_version:version}),
    });
  }

  dismissDraft(draftId: string, version?: number): Promise<{ draft: DraftTask }> {
    const query = version === undefined ? "" : `?expected_version=${version}`;
    return this.request(`/api/v1/drafts/${encodeURIComponent(draftId)}/dismiss${query}`, { method: "POST" });
  }

  // Memory & Contacts
  getCoreMemory(): Promise<{ docs: Record<string, string> }> {
    return this.request("/api/v1/memory/core");
  }

  updateCoreMemory(docName: string, content: string): Promise<{ doc: string; content: string }> {
    return this.request(`/api/v1/memory/core/${encodeURIComponent(docName)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content }),
    });
  }

  searchMemory(q: string): Promise<{ query: string; used_tokens: number; budget_tokens: number; items: MemoryFact[] }> {
    return this.request(`/api/v1/memory/search?q=${encodeURIComponent(q)}`);
  }

  listFacts(): Promise<{ facts: MemoryFact[] }> {
    return this.request("/api/v1/memory/facts");
  }

  createFact(payload: {
    title: string;
    content: string;
    scope: string;
    tags: string[];
  }): Promise<{ fact: MemoryFact }> {
    return this.request("/api/v1/memory/facts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  }

  deleteFact(factId: string): Promise<{ deleted: boolean }> {
    return this.request(`/api/v1/memory/facts/${encodeURIComponent(factId)}`, { method: "DELETE" });
  }

  listContacts(): Promise<{ contacts: ContactProfile[] }> {
    return this.request("/api/v1/contacts");
  }

  deleteContact(id: string): Promise<{ deleted: boolean }> {
    return this.request("/api/v1/contacts/" + encodeURIComponent(id), { method: "DELETE" });
  }

  upsertContact(payload: {
    contact_id?: string;
    language_pref?: string;
    notes_md?: string;
    display_name: string;
    relationship: string;
    addresses: string[];
    style_rules_md: string;
  }): Promise<{ contact: ContactProfile }> {
    return this.request("/api/v1/contacts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  }

  memberOverview(): Promise<{today:string; since:string; next_week:string; members:MemberSummary[]}> {
    return this.request("/api/v1/people/overview");
  }

  setMembership(contactId:string, projectId:string, added:boolean) {
    return this.request("/api/v1/people/"+encodeURIComponent(contactId)+"/projects/"+encodeURIComponent(projectId),
      {method:added ? "PUT" : "DELETE"});
  }

  personBrief(contactId: string): Promise<PersonBrief> {
    return this.request("/api/v1/people/" + encodeURIComponent(contactId) + "/brief");
  }

  reportList(): Promise<{reports: ReportSummary[]; muted: boolean; desk_limit:number}> {
    return this.request("/api/v1/reports");
  }
  reportDesk(): Promise<{reports: ReportSummary[]; notices: string[]}> {
    return this.request("/api/v1/reports/desk", { method: "POST" });
  }
  importReport(assetId: string): Promise<{id: string}> {
    return this.request("/api/v1/reports/import/" + encodeURIComponent(assetId), { method: "POST" });
  }
  report(id: string): Promise<Report> {
    return this.request("/api/v1/reports/" + encodeURIComponent(id));
  }
  reviewReport(id: string, review: Review): Promise<Report> {
    return this.request("/api/v1/reports/" + encodeURIComponent(id) + "/review", {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(review),
    });
  }
  retractReportEntry(id: string, entryId: string, version: number): Promise<Report> {
    return this.request("/api/v1/reports/" + encodeURIComponent(id) + "/entries/" + encodeURIComponent(entryId) + "/retract", {
      method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify({version}),
    });
  }
  muteReports(muted: boolean): Promise<{muted: boolean}> {
    return this.request("/api/v1/reports/preference", {
      method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify({ muted }),
    });
  }
  async reportPage(id: string, lineId: string): Promise<{blob:Blob; match:"full"|"partial"|"none"}> {
    return this.readSource("/api/v1/reports/" + encodeURIComponent(id) + "/source/" + encodeURIComponent(lineId));
  }

  comparisonSource(id:string,index:number) {
    return this.readSource("/api/v1/autonomy/notices/"+encodeURIComponent(id)+"/source/"+index);
  }

  private async readSource(path:string):Promise<{blob:Blob;match:"full"|"partial"|"none"}> {
    const response = await fetch(this.base() + path, { headers: this.headers() });
    if (!response.ok) throw new Error("HTTP " + response.status);
    const match = response.headers.get("X-Quote-Match");
    return {blob: await response.blob(), match: match === "full" || match === "partial" ? match : "none"};
  }

  // Ops & Tier-2 Approvals
  listOpsSnapshots(): Promise<{ snapshots: OpsSnapshot[] }> {
    return this.request("/api/v1/ops/snapshots");
  }

  triggerOpsProbe(): Promise<{ snapshot: OpsSnapshot }> {
    return this.request("/api/v1/ops/probe", { method: "POST" });
  }

  listApprovals(): Promise<{ approvals: OpsApproval[] }> {
    return this.request("/api/v1/approvals");
  }

  decideApproval(approvalId: string, approved: boolean, note?: string): Promise<{ approval: OpsApproval }> {
    return this.request(`/api/v1/approvals/${encodeURIComponent(approvalId)}/decide`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ approved, note }),
    });
  }
}
