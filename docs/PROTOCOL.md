# Client <-> Server 通信协议约定

## 1. 认证

- 开发模式可使用 `ATLAS_DEV_TOKEN`（通过 `Authorization: Bearer <token>` 或 WebSocket `?token=<token>` 传递）。
- 生产模式使用 `POST /api/v1/auth/pair`（配对码 + 设备指纹）签发短期 JWT + 刷新令牌，客户端存入 OS Keychain / Keystore。

## 2. REST API 概览 (`/api/v1`)

| 模块 | 端点 | 说明 |
| :--- | :--- | :--- |
| 健康检查 | `GET /health` | 返回网关、Harness 模式/连接态、媒体工具可用性与时间 |
| 泳道与对话 | `GET /lanes`, `POST /lanes`, `GET /lanes/{lane_id}/messages`, `POST /lanes/{lane_id}/messages` | 创建/列出泳道、拉取历史、提交多模态消息并触发 Codex 回合 |
| 媒体传输与解析 | `POST /media/uploads/init`, `PUT /media/uploads/{upload_id}/chunks/{index}`, `POST /media/uploads/{upload_id}/complete`, `GET /media`, `GET /media/{asset_id}`, `GET /media/{asset_id}/stream`, `GET /media/{asset_id}/parsed` | 分片断点续传、HTTP `206 Range` 流式播放、获取转写字幕与解析 Markdown |
| 待审草稿 (HITL) | `POST /inbox/ingest`, `GET /drafts`, `GET /drafts/{draft_id}`, `POST /drafts/{draft_id}/revise`, `POST /drafts/{draft_id}/approve-send`, `POST /drafts/{draft_id}/dismiss` | 外部消息入队（含可插拔渠道/沙箱测试）、自然语言改稿、签名确认外发与撤回窗 |
| 长期记忆 | `GET /memory/core`, `PUT /memory/core/{doc}`, `GET /memory/search`, `POST /memory/facts`, `DELETE /memory/facts/{fact_id}`, `GET /contacts`, `PUT /contacts/{contact_id}` | 查看/编辑 L0 核心画像、混合检索 L1 事实、管理联系人风格规则 |
| 科研运维与审批 | `GET /ops/snapshots`, `POST /ops/probe`, `GET /approvals`, `POST /approvals/{approval_id}/decide` | 查看仿真服务器快照、手动触发只读探针、批准/拒绝 Codex 高危执行请求 |

## 3. WebSocket 实时事件流 (`/api/v1/ws?after_seq=<int>&token=<str>`)

服务端推送单调递增 `seq` 的 JSON 事件，断线重连只需携带本地最后收到的 `after_seq` 即可无损补帧：

- `message.created`：完整消息落库
- `turn.delta`：Codex 流式输出片段（`lane_id`, `turn_id`, `delta`, `item_type`）
- `turn.completed`：回合完成及最新上下文预算统计
- `approval.requested` / `approval.resolved`：高危命令/文件操作审批卡
- `draft.updated` / `draft.sent`：外部草稿生成、改稿 Diff 或外发回执
- `media.parsed`：附件异步解析完成通知
- `ops.snapshot`：科研服务器状态刷新与异常告警
