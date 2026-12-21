export interface Schedule {
  offset: number;
  morning: string;
  quiet_start: string;
  quiet_end: string;
  minutes: number;
  compute_available: boolean;
}

export interface Policy {
  priority: number;
  keywords: string[];
  sources: string[];
  estimates: Record<string, { minutes: number; compute: boolean }>;
}

export const noticeNames = {
  daily: "晨报", weekly: "周报", research: "科研观察", opportunity: "机会发现",
  blocker: "阻塞", idle: "停滞", source: "来源异常", review: "决策复盘",
  deadline: "里程碑", commitment: "承诺", candidate: "候选规则",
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
  payload: { ref?: string; published?: string; approval?: string; prerequisite?: string };
}

export interface Dashboard {
  projects: { project_id: string; name: string; status: string; policy: Policy }[];
  actions: { project_id: string; id: string; title: string }[];
  schedule: Schedule;
  quiet: boolean;
  last: { finished: string; sources: Record<string, string | number> } | null;
  sources: Record<string, string>;
  notices: Notice[];
  rules: { notice_id: string; project_id: string; next_due: string; title: string; enabled: number }[];
  commitments: { id: string; project_id: string; person: string; title: string; due_date: string; result: string; updated_at: string }[];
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
  | { path: "commitments"; body: { project_id: string; title: string; person: string; due_date: string } }
  | { path: `commitments/${string}`; body: { due_date: string; updated_at: string } }
  | { path: `commitments/${string}/fulfill`; body: { result: string } }
  | { path: `rules/${string}`; body: { enabled: boolean } }
  | { path: `notices/${string}`; body: { choice: "ack" | "snooze" | "dismiss" | "save" | "enable"; note?: string } };

export type Run = (command: Command, success: string) => Promise<boolean>;
