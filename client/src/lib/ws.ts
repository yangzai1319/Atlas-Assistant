import type { ServerConfig, WsEnvelope } from "./types";

export type WsStatus = "connecting" | "open" | "closed";

export class AtlasWsClient {
  private ws: WebSocket | null = null;
  private reconnectTimer: number | null = null;
  private pingTimer: number | null = null;
  private lastSeq = 0;
  private closedManually = false;

  constructor(
    private config: ServerConfig,
    private onEvent: (ev: WsEnvelope) => void,
    private onStatus: (status: WsStatus) => void,
  ) {}

  start(): void {
    this.closedManually = false;
    this.connect();
  }

  stop(): void {
    this.closedManually = true;
    if (this.reconnectTimer !== null) window.clearTimeout(this.reconnectTimer);
    if (this.pingTimer !== null) window.clearInterval(this.pingTimer);
    this.ws?.close();
    this.ws = null;
  }

  private wsUrl(): string {
    const base = this.config.serverUrl.replace(/\/+$/, "").replace(/^http/i, "ws");
    const q = new URLSearchParams({
      after_seq: String(this.lastSeq),
      token: this.config.token,
    });
    return `${base}/api/v1/ws?${q.toString()}`;
  }

  private connect(): void {
    if (this.closedManually) return;
    this.onStatus("connecting");
    const ws = new WebSocket(this.wsUrl());
    this.ws = ws;

    ws.onopen = () => {
      this.onStatus("open");
      if (this.pingTimer !== null) window.clearInterval(this.pingTimer);
      this.pingTimer = window.setInterval(() => {
        if (ws.readyState === WebSocket.OPEN) ws.send("ping");
      }, 25000);
    };

    ws.onmessage = (evt) => {
      try {
        const parsed = JSON.parse(String(evt.data)) as WsEnvelope;
        if (typeof parsed.seq === "number" && parsed.seq > this.lastSeq) {
          this.lastSeq = parsed.seq;
        }
        if (parsed.event_type !== "pong") {
          this.onEvent(parsed);
        }
      } catch {
        // ignore malformed frames
      }
    };

    ws.onclose = () => {
      if (this.closedManually) return;
      this.onStatus("closed");
      if (this.pingTimer !== null) window.clearInterval(this.pingTimer);
      if (!this.closedManually) {
        this.reconnectTimer = window.setTimeout(() => this.connect(), 2500);
      }
    };
  }
}
