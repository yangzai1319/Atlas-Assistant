/// <reference types="vite/client" />
import { useCallback, useEffect, useRef, useState } from "react";
import { isTauriRuntime } from "./api";

export type Person = { id: string; name: string; role: "teacher" | "student" | "pending" | "revoked" };
export type Member = Person & { project_ids: string[] };
export type Note = {
  id: string;
  title: string;
  body: string;
  project_id: string | null;
  source_id: string | null;
  updated_at: string;
  version: number;
};
export type Plan = {
  id: string;
  project_id: string | null;
  title: string;
  due: string;
  done: boolean;
  source_id: string | null;
  created_at: string;
};
export type Task = {
  id: string;
  report_id: string | null;
  meeting_reports: string[];
  parent_id: string | null;
  sources: { id: string; text: string }[];
  rule_version: number | null;
  unavailable: boolean;
  request_id: string;
  project_id: string | null;
  owner_id: string;
  owner_name: string;
  domain: string;
  prompt: string;
  result: string;
  progress: string[];
  reply: string;
  created_at: string;
  status: "queued" | "running" | "done" | "failed" | "review" | "answered" | "cancelled";
};
export type Report = {
  id: string;
  project_id: string;
  owner_id: string;
  owner_name: string;
  title: string;
  progress: string;
  blockers: string;
  plan: string;
  previous_id: string | null;
  version: number;
  status: "submitted" | "revise" | "accepted" | "superseded";
  feedback: string;
  created_at: string;
};
export type DemoState = {
  me: Person;
  preferences: { style: "adaptive" | "brief" | "explain" | "actions"; review: boolean; version: number };
  session_count: number;
  mode: "mock" | "codex";
  projects: { id: string; name: string }[];
  members: Member[];
  invitations: { id: number; project_ids: string[]; expires: number }[];
  tasks: Task[];
  reports: Report[];
  plans: Plan[];
  archived_plans: Plan[];
  notes: Note[];
  shares: { id: string; project_id: string; text: string }[];
  rules: {
    id: string;
    project_id: string;
    text: string;
    status: "pending" | "active" | "retired";
    version: number;
    source_id: string;
  }[];
};
export type Session = { server: string; token: string; memberId?: string };
export type Mutate = (path: string, body: object | null) => Promise<unknown>;
export const desktop = isTauriRuntime();

export function serverAddress(value: string) {
  let url: URL;
  try {
    url = new URL(value.trim() || (desktop ? "" : location.origin));
  } catch {
    throw new Error("请填写完整的服务器地址。");
  }
  if (url.username || url.password || url.search || url.hash || url.pathname !== "/")
    throw new Error("请填写服务器根地址，去掉账号、路径和参数。");
  if (
    desktop
      ? url.protocol !== "https:"
      : url.origin !== location.origin || !["http:", "https:"].includes(url.protocol)
  )
    throw new Error(desktop ? "桌面端仅支持 HTTPS 服务器。" : "请在邀请链接所属的网站登录。");
  return url.origin;
}

export function previousServer() {
  if (!desktop) return location.origin;
  try {
    return localStorage.getItem("atlas.demo.server") || "";
  } catch {
    return "";
  }
}
type Device = { name: string; device: string };
export function devicesAt(server: string): Device[] {
  if (!server) return [];
  try {
    const raw = JSON.parse(localStorage.getItem("atlas.demo.device:" + server) || "[]");
    return (Array.isArray(raw) ? raw : [raw])
      .filter((d) => typeof d?.name === "string" && d.name && typeof d.device === "string" && d.device)
      .map(({ name, device }) => ({ name, device }));
  } catch {
    return [];
  }
}

export function rememberDevice(server: string, identity: Device) {
  const others = devicesAt(server).filter((d) => d.name !== identity.name);
  localStorage.setItem("atlas.demo.device:" + server, JSON.stringify([identity, ...others]));
}

// randomUUID is only available in a secure context. Use Web Crypto on local HTTP demos too.
export function requestId() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  return Array.from(
    bytes,
    (b, i) => ([4, 6, 8, 10].includes(i) ? "-" : "") + b.toString(16).padStart(2, "0"),
  ).join("");
}

export function message(error: unknown) {
  return error instanceof Error ? error.message : "操作未完成，请重试。";
}
class Expired extends Error {}
export async function request<T>(
  session: Session,
  path: string,
  body?: object | null,
  signal?: AbortSignal,
): Promise<T> {
  const headers = new Headers();
  if (!desktop) headers.set("X-Atlas-Web", "1");
  if (session.memberId) headers.set("X-Atlas-Member", session.memberId);
  if (session.token) headers.set("Authorization", "Bearer " + session.token);
  if (body) headers.set("Content-Type", "application/json");
  const controller = new AbortController();
  const cancel = () => controller.abort();
  signal?.addEventListener("abort", cancel);
  const timeout = window.setTimeout(cancel, 30000);
  try {
    const response = await fetch(serverAddress(session.server) + "/demo/" + path, {
      method: body === null ? "DELETE" : body ? "POST" : "GET",
      headers,
      body: body ? JSON.stringify(body) : undefined,
      signal: controller.signal,
      mode: desktop ? "cors" : "same-origin",
      cache: "no-store",
      credentials: desktop ? "omit" : "same-origin",
      redirect: "error",
    });
    const data = await response.json().catch(() => null);
    if (!response.ok) {
      const reason = typeof data?.detail === "string" ? data.detail : "请求未完成（" + response.status + "）";
      if (response.status === 401 || (response.status === 403 && path === "state")) throw new Expired(reason);
      throw new Error(reason);
    }
    if (data == null) throw new Error("请检查服务器地址，服务没有返回有效数据。");
    return data;
  } catch (error) {
    if (controller.signal.aborted) throw new Error("请求超时，请刷新确认操作结果。");
    if (error instanceof TypeError) throw new Error("连接失败，请检查网络和服务器地址。");
    throw error;
  } finally {
    clearTimeout(timeout);
    signal?.removeEventListener("abort", cancel);
  }
}

// Stream events only invalidate the snapshot. Coalesce bursts without racing older reads.
export function useDemo(session: Session, lock: (reason: string) => void) {
  const [data, setData] = useState<DemoState>();
  const [error, setError] = useState("");
  const [streaming, setStreaming] = useState(false);
  const current = useRef<AbortController | undefined>(undefined);
  const dirty = useRef(false);
  const refresh = useCallback(async () => {
    if (current.current) {
      dirty.current = true;
      return;
    }
    const read = new AbortController();
    current.current = read;
    do {
      dirty.current = false;
      try {
        const state = await request<DemoState>(session, "state", undefined, read.signal);
        if (read.signal.aborted) return;
        setData(state);
        setError("");
      } catch (e) {
        if (read.signal.aborted) return;
        if (e instanceof Expired) lock(message(e));
        else setError(message(e));
      }
    } while (dirty.current);
    current.current = undefined;
  }, [session, lock]);
  useEffect(() => {
    void refresh();
    window.addEventListener("online", refresh);
    window.addEventListener("focus", refresh);
    return () => {
      current.current?.abort();
      current.current = undefined;
      window.removeEventListener("online", refresh);
      window.removeEventListener("focus", refresh);
    };
  }, [refresh]);
  const live = data?.me.role === "teacher" || data?.me.role === "student";
  useEffect(() => {
    if (!live) return;
    const controller = new AbortController();
    const { signal } = controller;
    let retry: number;
    async function listen() {
      try {
        const response = await fetch(serverAddress(session.server) + "/demo/events", {
          headers: {
            Accept: "text/event-stream",
            ...(session.token ? { Authorization: "Bearer " + session.token } : { "X-Atlas-Web": "1" }),
            ...(session.memberId ? { "X-Atlas-Member": session.memberId } : {}),
          },
          signal,
          mode: desktop ? "cors" : "same-origin",
          cache: "no-store",
          credentials: desktop ? "omit" : "same-origin",
          redirect: "error",
        });
        if (!response.ok || !response.body) return;
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        while (!signal.aborted) {
          const { done, value } = await reader.read();
          if (done || signal.aborted) break;
          buffer += decoder.decode(value, { stream: true });
          const lines = buffer.split("\n");
          buffer = lines.pop()!;
          if (lines.some((line) => /^data:\s*\d+\s*$/.test(line))) {
            setStreaming(true);
            void refresh();
          }
        }
      } catch {
        /* Poll while the stream is unavailable. */
      } finally {
        if (!signal.aborted) {
          setStreaming(false);
          retry = window.setTimeout(listen, 12000);
        }
      }
    }
    void listen();
    return () => {
      controller.abort();
      clearTimeout(retry);
    };
  }, [live, refresh, session]);
  useEffect(() => {
    const timer = window.setInterval(refresh, live && streaming && !error ? 30000 : 4000);
    return () => clearInterval(timer);
  }, [refresh, live, streaming, error]);
  const mutate: Mutate = async (path, body) => {
    try {
      const result = await request(session, path, body);
      void refresh();
      return result;
    } catch (e) {
      if (e instanceof Expired) lock(message(e));
      throw e;
    }
  };
  return { data, error, streaming, refresh, mutate };
}
