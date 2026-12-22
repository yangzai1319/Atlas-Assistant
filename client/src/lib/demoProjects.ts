import type { DemoState } from "./demo";

export type ResearchKind = "goal" | "milestone" | "experiment" | "finding" | "decision" | "commitment";
export type ResearchStatus = "open" | "blocked" | "reported" | "done";

export type ResearchHistory = {
  version: number;
  teacher: boolean;
  status: ResearchStatus;
  note: string;
  due: string;
  created_at: string;
};

export type ResearchItem = {
  id: string;
  project_id: string;
  title: string;
  body?: string;
  kind: ResearchKind;
  status: ResearchStatus;
  due: string;
  version: number;
  updated_at: string;
  public: boolean;
  owner_id: string | null;
  owner_name?: string | null;
  meeting_id?: string | null;
  history?: ResearchHistory[];
};

export type ResearchReminder = {
  id: string;
  kind: "overdue" | "today" | "soon" | "blocked" | "review" | "missing" | "revise" | "persistent" | "meeting" | "stale";
  project_id: string | null;
  title: string;
  page: "projects" | "reports" | "plans" | "tasks";
  priority: number;
  item_id?: string | null;
  acknowledged?: boolean;
  first_seen?: string | null;
};

export type ResearchWeek = {
  project_id: string;
  submitted: number;
  members: number;
  updated: number;
  completed: number;
  due: number;
  last_activity: string | null;
};

export type ResearchState = {
  today: string;
  meetings?: { id: string; project_id: string; created_at: string }[];
  items: ResearchItem[];
  reminders: ResearchReminder[];
  weekly: ResearchWeek[];
};

export type DemoProjectsData = DemoState & { research: ResearchState };
export type ProjectPage = "projects" | "reports" | "plans" | "tasks";
export type ProjectOpen = (page: ProjectPage, projectId?: string) => void;

export function projectReminders(research: ResearchState, projectId: string) {
  return research.reminders.filter(r => (r.page === "projects" || r.page === "reports") &&
    (!projectId || r.project_id === projectId));
}

export const kindLabel: Record<ResearchKind, string> = {
  goal: "目标",
  milestone: "里程碑",
  experiment: "实验",
  finding: "发现",
  decision: "决定",
  commitment: "承诺",
};

export const statusLabel: Record<ResearchStatus, string> = {
  open: "进行中",
  blocked: "卡点",
  reported: "待确认",
  done: "已完成",
};
