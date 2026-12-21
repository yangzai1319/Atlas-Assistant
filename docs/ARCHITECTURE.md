# Atlas Assistant 系统架构说明

## 1. 运行拓扑（Linux 16c32g + 域名 HTTPS + Tauri 2 多端原生 App）

- **入口层**：Caddy 托管域名 TLS 1.3，反代至本机 `127.0.0.1:8787`（支持 WSS 长连接与大文件分片上传）。
- **控制平面（`assistant-gateway`）**：FastAPI + asyncio + SQLite WAL，负责设备鉴权、WebSocket 序列号事件流（断线按 `seq` 补帧）、泳道路由、上下文预算看护、媒体分片存储与 HTTP `206 Range` 流式分发、HITL 拟稿审批状态机与受控 `OutboxDispatcher`。
- **执行引擎（`codex-app-server`）**：官方 Rust `codex app-server --listen ws://127.0.0.1:4500 --ws-auth capability-token`，通过 Magpie 中转调用模型，仅监听本机回环地址，通过标准 MCP 协议调用本地四大工具集：
  - `memory-mcp`：L0/L1/L2 混合检索、按区段读原文、提议时序事实与联系人偏好；
  - `mailbox-mcp`：只读外部来信与附件摘要、创建/修订草稿（**无直接外发工具**）；
  - `media-mcp`：读取已解析文档/图片图注/视频时间戳字幕与关键帧索引；
  - `research-ops-mcp`：读取私人仿真服务器状态/日志/指标，发起受分级审批保护的运维动作。
- **异步 Worker（`assistant-worker`）**：
  - `MediaParserWorker`：面向 16c32g CPU 优化的 `FFmpeg`（faststart + 关键帧）+ `faster-whisper (int8)` + `Docling/PyMuPDF`（预留 `MinerU` 开关）；
  - `app.worker_main` 定期运行只读探针、项目增量摘要和 [Atlas Autonomy](AUTONOMY.md)。采集在写事务外完成，计划、提醒、规则和事件在独立 SQLite 事务内提交。任务域以 `autonomy:<kind>:<project_id>` 隔离，全局事件使用 `all`。常规提醒使用本地规则。
  - 开启[资料对照](COMPARISONS.md)后，独立任务读取新材料与同课题的已决定事项、可用基线。模型回合在数据库事务之外运行，写入前再次核验材料与引文。
- **邮件收取与审核**由网关负责。启用[只读邮箱](MAIL.md)后，`ImapInboxPoller` 使用 TLS 和只读目录，先筛选发件人，再读取正文和 PDF。待审回复和附件引用一起保存，周报进入核对队列。复制和标记处理结果均留在本地。
- **外发渠道**由 `ChannelManager` 注册。当前使用 `SandboxChannelAdapter` 演练审核，未知渠道和只读来信均拒绝发送。

## 2. 上下文控长策略

1. **Lane 泳道隔离**：`chat:*`、`ops:*`、`draft:*`、`heartbeat` 各自绑定独立 Codex `thread_id`。
2. **三层记忆（L0/L1/L2）**：L0 硬上限 1,200 tokens；L1 按 RRF（FTS5 + 向量 + 时序权重）在预算内（默认 2,500 tokens）召回摘要与指针；L2 仅按引用区间按需读取。
3. **工具输出截断落盘**：超过 2,500 字符的工具输出自动写入 artifact 文件并只返回紧凑摘要。
4. **软阈值预压缩刷盘**：单泳道累计估算 Token 达软阈值（默认 48,000）时先提炼持久事实入库，再生成 Checkpoint Summary 开启接续线程，前端历史连续、底层上下文轻盈。
