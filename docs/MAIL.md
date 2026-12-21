# 只读邮箱与回复审核

IMAP 默认关闭。启用后，Atlas 只读检查邮箱，把符合条件的来信和 PDF 交给本地审核。使用者核对草稿、复制回复，在自己的邮件客户端处理，再选择「标记已处理」。这一步只更新 Atlas，邮箱中的已读标志、目录和邮件内容保持原样。

## 配置

服务端通过既有配置入口读取环境变量。由部署环境提供凭据，仓库中不保存账户信息。启用前先确认联系人、回看范围和周报自动整理设置。

| 变量 | 默认值 | 用途 |
| --- | --- | --- |
| `ATLAS_IMAP_ENABLED` | `false` | 启用后台和手动收取 |
| `ATLAS_IMAP_HOST`、`ATLAS_IMAP_USERNAME`、`ATLAS_IMAP_PASSWORD` | 空 | 启用时由部署环境提供 |
| `ATLAS_IMAP_PORT`、`ATLAS_IMAP_MAILBOX` | `993`、`INBOX` | 使用隐式 TLS，验证证书链和主机名，只读打开目录 |
| `ATLAS_IMAP_ALLOWED_SENDERS` | `[]` | 额外允许的完整地址，JSON 数组，例如 `["review@example.invalid"]` |
| `ATLAS_IMAP_INITIAL_LOOKBACK` | `0` | 首连或 UIDVALIDITY 变化时回看最近 0–100 封，按目录中实际存在的邮件计数 |
| `ATLAS_IMAP_FETCH_LIMIT` | `20` | 每轮最多处理 1–100 个远端 UID，本地重试另有保留名额 |
| `ATLAS_IMAP_MAX_MESSAGE_BYTES` | `16777216` | 单封完整 MIME 邮件上限，最大 64 MiB |
| `ATLAS_IMAP_TIMEOUT_SEC`、`ATLAS_IMAP_POLL_INTERVAL_SEC` | `20`、`120` | 连接超时和两轮之间的等待秒数 |

**默认从首次成功打开目录时的 UIDNEXT 起收。** 同一邮箱和有效期内重启会继续已有进度。改动回看数不会重置已有游标。显式回看先取最近 N 封的范围，再筛发件人。新加入白名单的地址只影响尚待筛选的邮件。旧版 `imap_seen.json` 保留原样，新入口使用 SQLite。

## 筛选、时间和恢复

- 只接受唯一的 From 邮箱地址。去掉两端空白并忽略大小写后，地址必须只属于一个联系人，或在显式列表内。重复建档地址仅能通过显式列表放行，此时不自动绑定联系人。显示名、域名后缀和 Reply-To 都不会授予权限。From 可以被伪造，审核时仍需核对来源。
- 先通过 `BODY.PEEK[HEADER.FIELDS (FROM MESSAGE-ID)]` 读取最多 16 KiB 的指定头字段，同时取 UID、大小和 INTERNALDATE。跳过不合条件、头部截断或超限的邮件。通过后再按声明大小读取 `BODY.PEEK[]`，复核 UID、实际长度和发件人。优先保留纯文本。仅有 HTML 时只提取文本，丢弃脚本、样式、链接目标和远程资源，不渲染页面。
- 接收时间取服务器 INTERNALDATE 并按原偏移转换为 UTC，供联系人动态和周报使用。时间缺失或无效时保留待重试项。草稿和审计时间记录实际操作时刻。
- 按主机、端口、账号和目录隔离进度。自建的 `imap_mailboxes` 与 `imap_work` 在同一事务推进游标并登记 UID。每次 UID 搜索最多跨 4096 个号码，稀疏区间用只读取 UID 的序号查询定位。UIDVALIDITY 变化时清除旧的未取信 UID，保留已落库的本地恢复任务。
- 同一邮箱和发件人下按 Message-ID 去重，缺少有效 ID 时用邮件原文摘要。来信、PDF 资产记录、独立草稿会话、首版和恢复标记一并提交。解析前已关联来信，自动周报遵循现有设置和审核流程。仅收取具备 PDF 类型或扩展名且带 PDF 文件头的附件。
- 已登记的 PDF 使用原资产重试。解析器连续两次返回 `failed` 时保留附件、记录 `imap.pdf_failed` 并结束该附件的自动重试。其他附件和后续来信继续处理。网络或数据库异常保留进度供下轮恢复。建议同一邮箱由一个网关实例轮询，实例内定时和手动轮询共用锁。

## 已认证接口

| 方法与路径 | 行为 |
| --- | --- |
| `GET /api/v1/inbox/status` | 返回 `{"enabled":false,"last_sync":null,"error":null}` 形状的数据。上次无待重试错误的轮询时间使用 UTC 字符串，错误仅返回固定提示。 |
| `POST /api/v1/inbox/poll` | 手动推进一页。关闭时返回 `enabled=false`、`processed=0` 和提示。启用时 `processed` 包含本轮完成的本地恢复项，部分待重试时附 `error`，整轮不可用时返回 503。 |
| `POST /api/v1/drafts/{id}/handled` | 请求体为 `{"expected_version":1}`，版本取草稿详情的 `current_version`。只接受当前版本的 `imap` 来信回复且状态为 `PENDING_REVIEW`。成功返回 `{"draft": ...}`，状态为 `DISMISSED`，归档会话，记录 `draft.handled` 并发布 `draft.updated`。缺少草稿返回 404，渠道、状态、重复操作或版本冲突返回 409，版本格式错误返回 422。 |

前端从草稿详情读取渠道和版本。IMAP 的 `DISMISSED` 展示为「已处理」，不显示发送回执。IMAP 的 `approve-send` 和普通 `dismiss` 返回 409。手动 `inbox/ingest` 仅接受沙箱。沙箱发送继续通过 `OutboxDispatcher`，校验人工审批、已保存的版本、审批人和幂等键，未注册渠道直接拒绝。
