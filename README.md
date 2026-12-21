# Atlas Assistant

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
