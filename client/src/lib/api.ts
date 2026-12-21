import { invoke } from "@tauri-apps/api/core";
import { open, save } from "@tauri-apps/plugin-dialog";
import type { Project, ProjectDetail, ProjectRow, Section, Source, SourceType } from "./projects";
import type { Command, Dashboard, HistoryEvent } from "./autonomy";
import type {
  ChatMessage,
  ContactProfile,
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
      throw new Error(`HTTP ${resp.status}: ${text || resp.statusText}`);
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

  listLanes(laneType?: string): Promise<{ lanes: Lane[]; context_soft_limit: number }> {
    const q = laneType ? `?lane_type=${encodeURIComponent(laneType)}` : "";
    return this.request(`/api/v1/lanes${q}`);
  }

  createLane(title: string, lane_type: Lane["lane_type"] = "chat"): Promise<{ lane: Lane }> {
    return this.request("/api/v1/lanes", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title, lane_type }),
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
  ingestExternal(payload: {
    channel: string;
    sender_address: string;
    sender_name: string;
    subject: string;
    body_text: string;
  }): Promise<{ draft: DraftTask }> {
    return this.request("/api/v1/inbox/ingest", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  }

  listDrafts(state?: string): Promise<{ drafts: DraftTask[] }> {
    const q = state ? `?state=${encodeURIComponent(state)}` : "";
    return this.request(`/api/v1/drafts${q}`);
  }

  reviseDraft(draftId: string, user_feedback: string): Promise<{ draft: DraftTask }> {
    return this.request(`/api/v1/drafts/${encodeURIComponent(draftId)}/revise`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ user_feedback }),
    });
  }

  approveSendDraft(
    draftId: string,
    body: { idempotency_key: string; edited_body?: string; commit_preference?: boolean },
  ): Promise<{ draft: DraftTask }> {
    return this.request(`/api/v1/drafts/${encodeURIComponent(draftId)}/approve-send`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  }

  dismissDraft(draftId: string): Promise<{ draft: DraftTask }> {
    return this.request(`/api/v1/drafts/${encodeURIComponent(draftId)}/dismiss`, { method: "POST" });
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

  upsertContact(payload: {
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
