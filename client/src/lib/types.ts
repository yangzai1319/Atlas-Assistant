export interface ServerConfig {
  serverUrl: string;
  token: string;
}

export interface HealthInfo {
  status: string;
  time: string;
  env: string;
  harness: {
    mode: string;
    endpoint: string;
    reachable: boolean;
    error?: string;
  };
  channels: string[];
  context_soft_limit: number;
}

export interface Lane {
  lane_id: string;
  lane_type: "chat" | "ops" | "draft" | "heartbeat";
  title: string;
  metadata?: { project_id?: string };
  codex_thread_id: string | null;
  est_context_tokens: number;
  compaction_count: number;
  checkpoint_summary: string;
  status: "active" | "archived";
  updated_at: string;
}

export interface ChatMessage {
  seq: number;
  message_id: string;
  lane_id: string;
  role: "user" | "assistant" | "system" | "approval_card" | "draft_card";
  content_md: string;
  structured: Record<string, unknown>;
  media_ids: string[];
  token_estimate: number;
  created_at: string;
}

export interface MediaAsset {
  asset_id: string;
  sha256: string;
  filename: string;
  mime_type: string;
  media_kind: "image" | "video" | "audio" | "document" | "data" | "other";
  size_bytes: number;
  storage_path: string;
  preview_path: string | null;
  parse_status: "pending" | "processing" | "ready" | "failed";
  parse_error: string | null;
  l1_summary: string;
  l2_markdown_path: string | null;
  metadata: Record<string, unknown>;
  created_at: string;
}

export interface DraftRevision {
  revision_id: string;
  version: number;
  user_feedback: string | null;
  body_text: string;
  diff_unified: string;
  cited_memory_ids: string[];
  created_at: string;
}

export interface ExternalMessage {
  ext_msg_id: string;
  channel: string;
  external_thread_id: string;
  sender_address: string;
  sender_name: string;
  contact_id: string | null;
  subject: string;
  body_text: string;
  media_ids: string[];
  received_at: string;
}

export interface PersonBrief {
  contact: Pick<ContactProfile,"contact_id"|"display_name"|"relationship"|"addresses">;
  projects: {joined_at:string|null; owned:number; project_id:string; latest:string|null; name:string; goal:string; status:"active"|"paused"|"done"; updated_at:string}[];
  commitments: {id:string; direction:"incoming"|"outgoing"; overdue:boolean; project_id:string; project_name:string; title:string; due_date:string; result:string;
    report_id:string|null; line_id:string|null; quote:string|null;
    update?:{href:string; label:string; at:string; possible_delivery:boolean}}[];
  reports: {id:string; filename:string; state:string; created_at:string; updated_at:string}[];
  entries: {id:string; report_id:string; page:number; quote:string; kind:"progress"|"commitment"|"blocker";
    summary:string; due_date:string|null; decision:string; project_id:string|null; project_name:string|null}[];
  activities: {kind:string; label:string; excerpt:string; at:string; href:string}[];
  last_activity_at:string|null;
  quiet_days:number|null;
  quiet:boolean;
  today:string;
  blockers:{id:string; title:string; prerequisite:string; project_id:string; project_name:string; report_id:string|null; line_id:string|null; page:number|null}[];
  proposal:{notice_id?:string; title:string; reason:string; draft:string; subject:string; source:{href:string;quote:string}} | null;
  questions: {text:string; quote:string; id:string; href:string; page?:number; project_id:string}[];
}

export interface MemberSummary {
  contact_id:string;
  projects:{project_id:string; name:string; decision:{id:string; outcome:string; updated_at:string}|null}[];
  quiet:boolean;
  quiet_days:number|null;
  blockers:PersonBrief["blockers"];
  reports:PersonBrief["reports"];
  progress:PersonBrief["entries"][number]|null;
  pending:number;
  due:PersonBrief["commitments"];
  overdue:number;
  questions:PersonBrief["questions"];
}

export interface DraftSummary {
  draft_id: string;
  state: string;
  updated_at: string;
  subject: string;
  contact_id: string | null;
  sender_name: string;
  received_at: string;
}

export interface DraftTask {
  draft_id: string;
  ext_msg_id: string;
  lane_id: string;
  channel: string;
  state: string;
  current_version: number;
  recipients: string[];
  subject: string;
  body_text: string;
  attachments: string[];
  cited_memory_ids: string[];
  proposed_pref_update: string;
  idempotency_key: string | null;
  sent_at: string | null;
  send_receipt: Record<string, unknown>;
  external_message: ExternalMessage | null;
  revisions: DraftRevision[];
  updated_at: string;
}

export interface MemoryFact {
  fact_id: string;
  tier: string;
  scope: string;
  title: string;
  content: string;
  tags: string[];
  source_ref: string | null;
  valid_from: string;
  valid_until: string | null;
  score?: number;
}

export interface ContactProfile {
  contact_id: string;
  display_name: string;
  relationship: string;
  addresses: string[];
  language_pref: string;
  style_rules_md: string;
  notes_md: string;
  updated_at: string;
}

export interface OpsSnapshot {
  snapshot_id: string;
  target_name: string;
  status: "healthy" | "warning" | "critical" | "unknown";
  summary: string;
  metrics: Record<string, unknown>;
  created_at: string;
}

export interface OpsApproval {
  approval_id: string;
  lane_id: string;
  turn_id: string | null;
  kind: string;
  summary: string;
  command_or_payload: string;
  risk_tier: number;
  status: "pending" | "approved" | "denied" | "expired";
  decision_note: string | null;
  created_at: string;
}

export interface WsEnvelope {
  seq: number | null;
  event_type: string;
  lane_id?: string | null;
  payload: Record<string, unknown>;
}
