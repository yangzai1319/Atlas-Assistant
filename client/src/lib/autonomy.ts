import type { Project } from "./projects";

export interface Schedule {
  offset: number;
  morning: string;
  quiet_start: string;
  quiet_end: string;
  minutes: number;
  compute_available: boolean;
  silence_days: number;
  desk_limit: number;
  auto_reports: boolean;
  auto_followup: boolean;
  auto_compare: boolean;
}

export function offsetClock(offset: number) {
  const minutes = Math.abs(offset);
  return [Math.floor(minutes / 60), minutes % 60].map(n => String(n).padStart(2, "0")).join(":");
}

export function utcLabel(offset: number) {
  return "UTC" + (offset < 0 ? "-" : "+") + offsetClock(offset);
}

// The schedule stores a fixed offset, including offsets outside the common choices.
export const commonOffsets: [number, string][] = [
  [480, "北京、新加坡"], [540, "东京、首尔"], [420, "曼谷"], [330, "印度"],
  [345, "尼泊尔"], [570, "达尔文"], [600, "布里斯班"], [0, "协调世界时"],
  [60, "中欧冬季"], [120, "中欧夏季"], [-240, "北美东部夏季"], [-300, "北美东部冬季"],
  [-420, "北美西部夏季"], [-480, "北美西部冬季"],
];

export function scheduleDetail(detail: string) {
  return detail.replace(/^UTC 偏移 (-?\d+) 分钟/, (_, minutes) => utcLabel(Number(minutes)));
}

export interface Policy {
  priority: number;
  keywords: string[];
  sources: string[];
  estimates: Record<string, { minutes: number; compute: boolean }>;
}

export const noticeNames = {
  comparison: "资料对照", student_quiet: "近期未更新", student_followup: "跟进稿", daily: "晨报", weekly: "周报", research: "仿真异常", opportunity: "订阅更新",
  blocker: "行动受阻", idle: "课题未更新", source: "来源异常", review: "复查决定",
  deadline: "节点到期", commitment: "承诺到期", candidate: "待确认规则",
};
export interface Notice {
  id: string;
  kind: keyof typeof noticeNames;
  project_id: string | null;
  title: string;
  reason: string;
  suggestion: string;
  priority: number;
  created_at: string;
  payload: { asset_id?:string; filename?:string; evidence_id?:string;
    items?:{difference:string; condition:string; quote:string; page:number|null; line:number|null;
      baseline_kind:"decisions"|"evidence"; baseline_id:string; baseline_quote:string}[];
    contact_id?: string; report_id?: string; line_id?: string; page?: number; quote?: string; outcome?: string; draft?: string; id?: string; decision_id?: string; ref?: string; published?: string; approval?: string; prerequisite?: string };
}

export interface Dashboard {
  model_available: boolean;
  contacts: {contact_id:string; display_name:string; relationship:string; addresses:string[]}[];
  projects: (Pick<Project, "project_id" | "name" | "status"> & { policy: Policy })[];
  actions: { project_id: string; id: string; title: string }[];
  schedule: Schedule;
  quiet: boolean;
  last: { finished: string; sources: Record<string, string | number> } | null;
  sources: Record<string, string>;
  notices: Notice[];
  rules: { notice_id: string; project_id: string; next_due: string; title: string; enabled: number }[];
  commitments: { direction:"incoming"|"outgoing"; id: string; report_id?:string; line_id?:string; contact_id?:string; project_id: string; person: string; title: string; due_date: string; result: string; updated_at: string }[];
  plan: { id: string; project_id: string; title: string; reason: string; minutes: number; deferred: string }[];
}

export interface HistoryEvent {
  seq: number;
  action: string;
  created_at: string;
  project_id: string | null;
  title: string | null;
  reason: string | null;
  suggestion: string | null;
  detail: string;
  actor: string;
}

export type Command =
  | { path: "scan" }
  | { path: "schedule"; body: Schedule }
  | { path: `projects/${string}`; body: Policy }
  | { path: "commitments"; body: { direction:"incoming"|"outgoing"; contact_id?:string; project_id: string; title: string; person: string; due_date: string } }
  | { path: `commitments/${string}`; body: { due_date: string; updated_at: string } }
  | { path: `commitments/${string}/fulfill`; body: { result: string } }
  | { path: `rules/${string}`; body: { enabled: boolean } }
  | { path: `notices/${string}`; body: { choice: "ack" | "snooze" | "dismiss" | "save" | "enable"; note?: string } };

export type Run = (command: Command, success: string) => Promise<boolean>;
