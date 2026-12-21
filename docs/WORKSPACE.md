# Atlas Assistant 工作区总览

## 项目定位

Atlas Assistant 是一个长期运行的个人研究助手工作区。

它把对话、长期记忆、媒体解析、科研运维、草稿审核和多端访问放在同一套受控系统里。服务端负责状态、执行和安全边界，客户端负责观察、交互和审批。

## 目录地图

```text
Atlas-Assistant/
├─ client/       Tauri 2 + React + TypeScript 客户端
├─ server/       FastAPI 网关、Worker、MCP 服务和测试
├─ deploy/       systemd、Caddy、Codex 和环境配置模板
├─ docs/         架构、协议、运维、工作区和产品愿景
├─ AGENTS.md     仓库协作与安全不变量
├─ RTK.md        RTK 输出压缩约定
└─ README.md     快速开始与系统概览
```

## 文档入口

| 文档 | 用途 |
| --- | --- |
| `README.md` | 快速启动和整体介绍 |
| `docs/WORKSPACE.md` | 进入仓库后的导航、命令和验证矩阵 |
| `docs/ARCHITECTURE.md` | 运行拓扑、泳道和记忆分层 |
| `docs/PROTOCOL.md` | 客户端与服务端的 REST、WebSocket 和审批协议 |
| `docs/OPERATIONS.md` | Linux 主机部署、服务管理和备份 |
| `docs/AGENT-VISION.md` | 个人 Agent 的长期产品方向和分阶段路线 |
| `AGENTS.md` | 安全边界、上下文隔离和必检项 |

## 当前基线

- Git 仓库已经初始化，当前分支为 `main`。
- RTK 已通过 `rtk init --codex` 配置，项目 Hook 位于 `.codex/hooks.json`。
- 服务端包含 FastAPI 网关、异步 Worker、记忆模块、媒体模块、泳道路由和 MCP 工具集。
- 客户端包含聊天、收件箱、媒体、记忆和科研运维入口。
- 当前实现适合继续做本地 Mock 联调和协议演练。
- 真实外部渠道、生产凭据、服务器地址和私有科研数据继续通过部署环境注入。

## 常用命令

### 服务端

```powershell
Set-Location server
if (!(Test-Path .\.venv\Scripts\python.exe)) { uv venv }
uv pip install --python .\.venv\Scripts\python.exe -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest -v
.\.venv\Scripts\python.exe -m compileall app mcp_servers
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8787 --reload
```

### 客户端

```powershell
Set-Location client
pnpm install
pnpm typecheck
pnpm build
pnpm tauri dev
```

### Tauri 原生检查

```powershell
cargo check --manifest-path client/src-tauri/Cargo.toml
```

## 验证矩阵

| 变更范围 | 最小验证 |
| --- | --- |
| 服务端 Python | `pytest -v` 和 `python -m compileall app mcp_servers` |
| 客户端（在 `client/` 运行） | `pnpm typecheck`、`pnpm build` 和 `cargo check --manifest-path src-tauri/Cargo.toml` |
| 协议或跨端行为 | 上述检查加受影响入口的本地联调 |
| 部署模板 | 检查模板没有真实域名、主机地址或凭据 |

## 新任务的推荐入口

1. 先阅读 `AGENTS.md` 和本文件。
2. 找到受影响的入口，再读取相关模块和测试。
3. 先写清任务对象、泳道、审批级别和验收条件。
4. 复用已有路由、仓储、事件和组件，保持改动集中。
5. 完成最小充分验证，再更新对应文档。

## 系统边界

- `chat`、`ops`、`draft` 和 `heartbeat` 使用独立 `lane_id`。
- 外部消息只能进入草稿和审批流程，正式发送由 `OutboxDispatcher` 执行。
- 高危运维动作需要审批记录、用户确认和幂等键。
- 运行数据、媒体文件、凭据和私有科研原始数据留在部署环境，不进入代码仓库。
- 健康检查、业务验收和科学结论分别记录，避免把系统在线状态直接当成任务完成。

## 近期主线

第一条主线建议围绕“项目状态和证据”展开。先让 Atlas 能持续回答每个项目的目标、当前状态、下一步、阻塞项、证据和待确认事项，再扩展主动执行能力。
