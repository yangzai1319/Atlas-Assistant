# Atlas Assistant

打开客户端即可进入**项目指挥台**。先写下目标，再关联一条消息、媒体文件、运维快照或草稿。你可以据此记录决策，安排下一步行动，并在验收时填入实际结果。

## 项目指挥台

| 想了解的事 | 在哪里查看 |
| --- | --- |
| 哪些事项需要拍板，哪些行动受阻 | 概览里的「需要关注」，每条建议都附有依据和验收条件 |
| 当时参考了什么 | 证据页保留来源、摘录和核对状态，决策与行动可引用同项目证据 |
| 下一步如何验收 | 行动页记录前置条件、执行要求、验收条件和结果 |
| 上次查看后改了什么 | 最近记录即时更新，后台 Worker 按心跳汇总新增变化 |

项目页只记录计划与结果。草稿发送仍走原审批流程，执行运维操作仍需独立授权。当前项目建议由本地规则生成。

## Atlas Autonomy

打开「主动」，点「立即检查」，即可查看今天排得下的行动、需要决定的事项和临近截止的交付。默认每天 08:00 生成晨报，周一附周报。后台定时运行需要启动 Worker。

| 入口 | 能做什么 |
| --- | --- |
| 提醒 | 筛选晨报、周报、科研异常、论文与工具发现、决策复盘和期限风险，附上反馈或延后一小时 |
| 今日计划 | 按目标、截止日期、优先级、时间预算和算力重新安排工作，展开查看依据 |
| 承诺 | 记录向谁交付什么，改期、确认兑现并保留实际结果 |
| 规则 | 确认重复行动生成的每周待办模板，随时暂停或恢复 |
| 历史 | 回看当时的建议、用户选择、计划变化与规则运行结果 |
| 设置 | 调整时区偏移、免打扰、算力、项目关键词、行动估时和只读来源 |

默认仅使用本地项目数据。接入日志和订阅的方法见 [Atlas Autonomy 配置与验收](docs/AUTONOMY.md)。自动化权限限于在项目里创建待办。

## 系统组成

24/7 私有部署的全能型科研个人助手：
- **Linux 服务器（16c / 32GB RAM）** 常驻核心大脑与执行层：FastAPI 网关 + 官方无头 `codex app-server` Harness（经 Magpie 中转）+ 三层长期记忆索引与上下文控长引擎 + 双向多媒体解析管线 + 可插拔外部渠道与 HITL 拟稿人审改稿状态机 + 科研仿真巡检。
- **自研多端原生客户端（Tauri 2: Rust + React/TS）**：一套代码覆盖 Windows / macOS / Linux 与 Android / iOS，提供原生分片传输、安全凭证库、科研级渲染（Markdown / KaTeX / 代码高亮 / Mermaid / 图表 / PDF / 图片灯箱 / 流式视频与跳转字幕）以及交互式待审收件箱与高危命令审批卡。

## 核心架构约束

1. **外发硬隔离**：Codex 挂载的 MCP 工具中绝不暴露直接发送外部消息的能力，只允许创建/修订草稿；正式外发只能由网关 `OutboxDispatcher` 在校验用户原生端签名确认与幂等键后执行。
2. **上下文严格控长**：按任务隔离短线程（`chat` / `ops` / `draft` / `heartbeat` 泳道）+ L0/L1/L2 分层记忆按需召回 + 工具输出落盘截断 + 软阈值预压缩刷盘。
3. **无密钥入库**：域名、服务器地址、Magpie Key、JWT Secret 与 Codex 凭证一律通过环境变量或服务器本地文件注入。

## 快速开始（本地开发与自检）

### 1. 启动服务端（支持 Mock Harness 零费用联调，也可直连 `codex app-server`）

```bash
cd server
uv venv && uv pip install -e ".[dev]"
source .venv/bin/activate
pytest -v
# 启动本地开发网关（默认 Mock Harness，设置 ATLAS_HARNESS_MODE=codex 接入真实 codex app-server）
uvicorn app.main:app --host 127.0.0.1 --port 8787 --reload
```

要生成变化摘要，在另一个终端进入同一个 `server/` 目录并运行 `.venv/bin/python -m app.worker_main`。默认每 300 秒检查一次。Windows 命令见[工作区导航](docs/WORKSPACE.md)。

### 2. 启动 Tauri 2 多端客户端

```bash
cd client
pnpm install
pnpm dev              # Web 预览（对接 127.0.0.1:8787）
pnpm tauri dev        # 启动原生桌面端
# Android 真机/模拟器（需已配置 Android SDK & NDK）
pnpm tauri android dev
```

## Linux 16c32g 服务器部署

参见 `deploy/` 下的 `systemd` 单元、`codex-config.example.toml`、`caddy/Caddyfile.example` 与 `docs/ARCHITECTURE.md`。

## 工作区入口

- [工作区导航](docs/WORKSPACE.md) 记录目录地图、Windows 开发命令和验证矩阵。
- [个人 Agent 远景](docs/AGENT-VISION.md) 记录长期产品方向和分阶段路线。
- [协作约定](AGENTS.md) 记录安全边界、上下文隔离和变更必检项。
