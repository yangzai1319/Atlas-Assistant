# Client <-> Server 通信协议约定

## 1. 认证

- 开发模式可使用 `ATLAS_DEV_TOKEN`（通过 `Authorization: Bearer <token>` 或 WebSocket `?token=<token>` 传递）。
- 生产模式使用 `POST /api/v1/auth/pair`（配对码 + 设备指纹）签发短期 JWT + 刷新令牌，客户端存入 OS Keychain / Keystore。

## 2. REST API 概览 (`/api/v1`)

| 模块 | 端点 | 说明 |
| :--- | :--- | :--- |
| 今日案头 | `GET /desk`、`GET /drafts?summary=true` | 前者返回进行中课题的待决定事项、受阻行动和有日期的未完成节点。后者只读邮件摘要，保留原有状态筛选 |
| 学生周报 | `GET /reports`、`GET /reports/{id}`、`POST /reports/import/{asset_id}`、`GET /reports/{id}/source/{line_id}` | 列表、明细、手动整理和带引文标记的原页预览 |
| 审核和提示 | `POST /reports/{id}/review`、`POST /reports/{id}/entries/{line_id}/retract`、`POST /reports/desk`、`PUT /reports/preference` | 版本校验、原子审核、案头展示记录和周报静音，详见[周报审核说明](REPORTS.md) |
| 课题与成员 | `GET /projects`, `POST /projects`, `GET /projects/{project_id}`, `PUT /projects/{project_id}` | 项目清单、目标、进展、建议及变化摘要 |
| 成员与组会 | `GET /people/overview`, `GET /people/{contact_id}/brief`, `PUT` 或 `DELETE /people/{contact_id}/projects/{project_id}` | 成员近况与组会、个人底稿、增删明确的参与关系 |
| 随手记 | `POST /notes/proposal` | 返回候选成员、课题和草稿，收录需另行确认 |
| 只读邮箱 | `GET /inbox/status`, `POST /inbox/poll`, `POST /drafts/{draft_id}/handled` | [收件与处理](MAIL.md)。标记已处理需提交待审版本号，仅变更本地状态 |
| 对照单原文 | `GET /autonomy/notices/{id}/source/{index}` | 从 0 开始的引文序号。返回标注的 PDF 页图或带行号的文本片段 |
| 项目记录 | `POST /projects/{project_id}/{collection}`, `PUT /projects/{project_id}/{collection}/{id}` | 新增记录，全量编辑里程碑、决策和行动 |
| 来源检索 | `GET /project-sources/{kind}?q=...` | 从消息、媒体、运维快照、草稿中选择实际记录 |
| 健康检查 | `GET /health` | 返回网关、Harness 模式/连接态、媒体工具可用性与时间 |
| 泳道与对话 | `GET /lanes`, `POST /lanes`, `GET /lanes/{lane_id}/messages`, `POST /lanes/{lane_id}/messages` | 创建/列出泳道、拉取历史、提交多模态消息并触发 Codex 回合 |
| 媒体传输与解析 | `POST /media/uploads/init`, `PUT /media/uploads/{upload_id}/chunks/{index}`, `POST /media/uploads/{upload_id}/complete`, `GET /media`, `GET /media/{asset_id}`, `GET /media/{asset_id}/stream`, `GET /media/{asset_id}/parsed` | 分片断点续传、HTTP `206 Range` 流式播放、获取转写字幕与解析 Markdown |
| 待审草稿 (HITL) | `POST /inbox/ingest`, `POST /drafts/compose`, `GET /drafts`, `GET /drafts/{draft_id}`, `POST /drafts/{draft_id}/revise`, `POST /drafts/{draft_id}/approve-send`, `POST /drafts/{draft_id}/dismiss` | 外部消息入队（含可插拔渠道/沙箱测试）、按规则改稿、签名确认与幂等发送。客户端在请求发出前提供 5 秒撤销时间 |
| 长期记忆 | `GET /memory/core`, `PUT /memory/core/{doc}`, `GET /memory/search`, `POST /memory/facts`, `DELETE /memory/facts/{fact_id}`, `GET /contacts`, `POST /contacts`, `DELETE /contacts/{contact_id}` | 查看/编辑 L0 核心画像、混合检索 L1 事实、管理联系人风格规则 |
| 科研运维与审批 | `GET /ops/snapshots`, `POST /ops/probe`, `GET /approvals`, `POST /approvals/{approval_id}/decide` | 查看仿真服务器快照、手动触发只读探针、批准/拒绝 Codex 高危执行请求 |

## 3. WebSocket 实时事件流 (`/api/v1/ws?after_seq=<int>&token=<str>`)

服务端推送单调递增 `seq` 的 JSON 事件，断线重连只需携带本地最后收到的 `after_seq` 即可无损补帧：

- `message.created`：完整消息落库
- `turn.delta`：Codex 流式输出片段（`lane_id`, `turn_id`, `delta`, `item_type`）
- `turn.completed`：回合完成及最新上下文预算统计
- `approval.requested` / `approval.resolved`：高危命令/文件操作审批卡
- `report.updated` 仅传周报编号，独立记录准备、关联与人工审核。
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

## 5. Atlas Autonomy

以下路径以 `/api/v1/autonomy` 为前缀，均需要设备鉴权。写入设置、项目和承诺后，下一轮心跳按新数据计算。客户端保存后主动调用一次 `/scan`。

| 请求 | 行为 |
| --- | --- |
| GET 根路径 | 返回 `schedule, quiet, projects, actions, sources, last, plan, notices, commitments, rules`。每项目含 `policy`，待处理按优先级和时间取前 200 条 |
| GET `/count` | 返回待处理 `count`，免打扰时为零 |
| GET `/history?before=<seq>` | 按序号降序返回最多 50 条事件，首次省略 `before`，后续传上页最后序号 |
| POST `/scan` | 运行一次与 Worker 相同的检查。独立来源错误在 `last.sources` 和提醒中显示 |
| PUT `/schedule` | `offset` 为 UTC 偏移分钟，`morning, quiet_start, quiet_end` 用 HH:MM，另有 `minutes, compute_available` |
| PUT `/projects/{pid}` | 设置 `priority`（1 至 3）、`keywords`、`sources` 别名列表以及 `estimates`。后者按本项目行动 ID 映射到 `{minutes,compute}` |
| POST `/commitments` | 传 `project_id, person, title, due_date`，成功返回 201 和 `id` |
| PUT `/commitments/{id}` | 用原 `updated_at` 和新 `due_date` 改期 |
| POST `/commitments/{id}/fulfill` | 提交非空 `result`，保留首次兑现结果 |
| POST `/notices/{id}` | 传 `choice` 与可选 `note`。支持 `ack, dismiss, snooze`，科研观察和机会发现可 `save`，候选规则经显式 `enable` 启用 |
| PUT `/rules/{notice_id}` | 传布尔值 `enabled` 暂停或恢复已确认的规则 |

重复处理或过期确认返回 409，未知项目返回 404，非法字段、跨项目估时和未配置来源返回 422。提醒可见时持久化 `autonomy.ready`，只包含 `id, kind, project_id`，使用独立的 `autonomy:<kind>:<project_id或all>` 泳道。跨进程更新由客户端轮询获取。详见[触发条件与验收](AUTONOMY.md)。
