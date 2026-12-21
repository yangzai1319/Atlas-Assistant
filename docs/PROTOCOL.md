# Client <-> Server 通信协议约定

## 1. 认证

- 开发模式可使用 `ATLAS_DEV_TOKEN`（通过 `Authorization: Bearer <token>` 或 WebSocket `?token=<token>` 传递）。
- 生产模式使用 `POST /api/v1/auth/pair`（配对码 + 设备指纹）签发短期 JWT + 刷新令牌，客户端存入 OS Keychain / Keystore。

## 2. REST API 概览 (`/api/v1`)

| 模块 | 端点 | 说明 |
| :--- | :--- | :--- |
| 项目指挥台 | `GET /projects`, `POST /projects`, `GET /projects/{project_id}`, `PUT /projects/{project_id}` | 项目清单、目标、进展、建议及变化摘要 |
| 项目记录 | `POST /projects/{project_id}/{collection}`, `PUT /projects/{project_id}/{collection}/{id}` | 新增记录，全量编辑里程碑、决策和行动 |
| 来源检索 | `GET /project-sources/{kind}?q=...` | 从消息、媒体、运维快照、草稿中选择实际记录 |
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
- `project.updated` 仅含 `project_id` 和 `section`，客户端重新拉取项目。事件随业务记录一起提交，不写入对话泳道。

## 4. 项目记录

以上项目端点均需鉴权。创建返回 HTTP 201，项目放在 `project` 字段，子记录放在 `item` 字段。编辑使用 PUT，附带 `If-Match` 时值为双引号包裹的原记录 `updated_at`。旧版本返回 409，记录缺失或证据属于其他项目返回 404，字段校验错误返回 422。

| 对象或集合 | 数据及约束 |
| --- | --- |
| 项目 | 必填 `name`、`goal`，另有 `owner` 和 `status`（`active/paused/done`） |
| `milestones` | `title`、可选 `due_date`（YYYY-MM-DD）、`status`（`pending/done`） |
| `evidence` | 仅新增。必填 `summary`、`source_type`、`source_ref`。核对状态 `confidence` 为 `unverified/supported/disputed` |
| `decisions` | `title`、可选 `evidence_id`。从 `pending` 改为 `decided` 需填写 `outcome` 和 `rationale` |
| `actions` | `title`、`acceptance`、可选 `evidence_id` 和 `approval`（`manual/required`）。状态默认 `todo`，`blocked` 需 `prerequisite`，`done` 需 `result` |

来源检索支持 `message/media/snapshot/draft`，最多返回 50 条。提交时 `source_ref` 使用所选记录的 `id`，由服务端读取标签、时间与最多 400 字的摘录。手动记录使用 `manual` 并在 `source_ref` 填写出处。证据保留保存时的副本，后续改稿保留旧摘录。项目引用不触发外发、审批或执行。

详情返回四个集合、`project`、`suggestions`、最近 10 条 `changes` 和最近一期 `digest`。建议含 `source_id`、`reason` 和 `acceptance`。尚无心跳汇总时 `digest` 为 `null`。每轮汇总只处理上次 `last_seq` 之后的项目记录。前台每分钟、窗口获得焦点或手动刷新时读取最新摘要。
