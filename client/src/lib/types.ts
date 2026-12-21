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
