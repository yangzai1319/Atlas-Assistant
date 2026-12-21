export interface Project {
  project_id: string;
  name: string;
  goal: string;
  owner: string;
  status: "active" | "paused" | "done";
  updated_at: string;
}

export interface ProjectRow extends Project {
  latest_change?: string;
  pending_count: number;
  open_count: number;
  blocked_count: number;
  evidence_count: number;
}

export interface DeskRecord {
  project_id: string;
  name: string;
  owner: string;
  id: string;
  section: "decisions" | "actions" | "milestones";
  title: string;
  detail: string;
  updated_at: string;
  due_date: string | null;
}

export type Section = "milestones" | "evidence" | "actions" | "decisions";
export type SourceType = "manual" | "message" | "media" | "snapshot" | "draft";

export const sourceNames = { manual: "手动记录", message: "对话消息", media: "文件", snapshot: "状态记录", draft: "草稿" };
export const confidenceNames = { unverified: "待核对", supported: "已核对", disputed: "有争议" };
export const projectStates = { active: "进行中", paused: "已暂停", done: "已完成" };
export const actionStates = { todo: "待办", blocked: "受阻", done: "已完成" };
export const milestoneStates = { pending: "待完成", done: "已完成" };
export const decisionStates = { pending: "待决定", decided: "已决定" };

export interface Source {
  id: string;
  label: string;
  excerpt: string;
  source_time: string;
}

interface Item {
  id: string;
  updated_at: string;
}

export interface Evidence extends Item {
  report?: {report_id:string; line_id:string; page:number; kind:string; record_id:string | null};
  summary: string;
  confidence: "unverified" | "supported" | "disputed";
  source_type: SourceType;
  source_ref: string;
  source_label: string;
  source_excerpt: string;
  source_time: string | null;
}

export interface Milestone extends Item {
  title: string;
  due_date: string | null;
  status: "pending" | "done";
}

export interface Decision extends Item {
  title: string;
  status: "pending" | "decided";
  evidence_id: string | null;
  outcome: string;
  rationale: string;
}

export interface Action extends Item {
  title: string;
  status: "todo" | "blocked" | "done";
  approval: "manual" | "required";
  evidence_id: string | null;
  prerequisite: string;
  acceptance: string;
  result: string;
}

export interface ProjectDetail {
  project: Project;
  evidence: Evidence[];
  decisions: Decision[];
  actions: Action[];
  milestones: Milestone[];
  suggestions: {
    section: "decisions" | "actions" | "evidence";
    source_id: string;
    evidence_id: string | null;
    title: string;
    reason: string;
    acceptance: string;
  }[];
  changes: { seq: number; created_at: string; label: string }[];
  digest: { summary: string; created_at: string; last_seq: number } | null;
}
