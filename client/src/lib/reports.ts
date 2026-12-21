export const kinds = { progress: "进展", commitment: "承诺", blocker: "卡点" };
export type Kind = keyof typeof kinds;
export interface ReportSummary {
  id: string;
  asset_id: string;
  draft_id?: string;
  filename: string;
  version: number;
  person: string;
  contact_id: string | null;
  project_id: string | null;
  project_name: string | null;
  state: "pending" | "reviewed" | "ignored";
  basis: string;
  warning: string;
  created_at: string;
  updated_at: string;
  anchor: string;
  pending: number;
  confirmed: number;
  blockers: number;
  promises: number;
  snooze_until: string | null;
}
export interface Entry {
  id: string;
  kind: Kind;
  quote: string;
  summary: string;
  due_date: string | null;
  decision: "pending" | "confirmed" | "ignored";
  page: number;
  contact_id?: string | null;
  project_id?: string | null;
  assigned_project_id?: string | null;
  target_person?: string;
  target_project_name?: string | null;
  evidence_id?: string;
  record_id?: string;
}
export interface Report extends ReportSummary { entries: Entry[] }
export interface Review {
  version: number;
  contact_id?: string;
  project_id?: string;
  operation?: "review" | "ignore" | "later" | "restore";
  choices?: { id: string; action: "ignore" | "confirm"; kind?: Kind; summary?: string; due_date?: string | null;
    contact_id?: string; project_id?: string }[];
}
export function reportCount(r: ReportSummary) {
  if (!r.pending) return r.warning ? "请查看原件" : "已核对";
  return [[r.pending - r.blockers - r.promises,"项进展"], [r.promises,"项承诺"], [r.blockers,"个卡点"]]
    .filter(([count]) => count).map(parts => parts.join(" ")).join(" · ");
}
