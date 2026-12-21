# Atlas Assistant 运维与部署手册（Linux 16c / 32GB + 域名 + Magpie）

本手册面向后续将仿真空闲出来的 **16c / 32GB RAM Linux 服务器**作为 24H 个人科研助手宿主机，同时配套 Tauri 2 多端原生客户端使用。

## 1. Linux 服务器基础依赖

```bash
# 系统级多媒体与代理依赖（Ubuntu/Debian 示例）
sudo apt-get update
sudo apt-get install -y ffmpeg git caddy python3-venv

# 安装官方 Codex CLI / app-server（x86_64 / arm64 原生支持）
npm install -g @openai/codex
codex --version
```

## 2. 目录与服务用户初始化

```bash
sudo useradd -r -m -s /bin/bash atlas
sudo mkdir -p /opt/atlas-assistant /etc/atlas-assistant \
  /var/lib/atlas-assistant/{data,vault,media,workspace}
sudo chown -R atlas:atlas /opt/atlas-assistant /var/lib/atlas-assistant

# 拉取代码并创建独立 Python 环境
sudo -u atlas git clone <YOUR_PRIVATE_REPO_URL> /opt/atlas-assistant
cd /opt/atlas-assistant/server
sudo -u atlas uv venv .venv
sudo -u atlas uv pip install --python .venv/bin/python -e ".[media,mcp]"
```

## 3. 配置 Magpie 中转与安全凭证（绝不入库）

1. 生成本地回环通信令牌与 JWT 密钥：
   ```bash
   openssl rand -hex 32 | sudo tee /etc/atlas-assistant/codex-ws.token >/dev/null
   sudo chown atlas:atlas /etc/atlas-assistant/codex-ws.token
   sudo chmod 600 /etc/atlas-assistant/codex-ws.token
   ```
2. 复制环境变量模板并填写真实配置：
   ```bash
   sudo cp /opt/atlas-assistant/deploy/env.example /etc/atlas-assistant/atlas.env
   sudo chmod 600 /etc/atlas-assistant/atlas.env
   # 编辑填写：ATLAS_JWT_SECRET、ATLAS_BOOTSTRAP_TOKEN、MAGPIE_API_KEY
   # 确认 ATLAS_HARNESS_MODE=codex 且 ATLAS_ALLOW_DEV_TOKEN=false
   ```
3. 配置 Codex 使用 Magpie 中转与本地 4 个 MCP 服务：
   ```bash
   sudo -u atlas mkdir -p /home/atlas/.codex
   sudo -u atlas cp /opt/atlas-assistant/deploy/codex-config.example.toml /home/atlas/.codex/config.toml
   # 编辑填入你的 Magpie base_url（API Key 已由 atlas.env 中的 MAGPIE_API_KEY 注入）
   ```

## 4. 启动 24H systemd 服务与域名 HTTPS

```bash
sudo cp /opt/atlas-assistant/deploy/systemd/*.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now codex-app-server assistant-gateway assistant-worker

# 配置 Caddy 域名自动申请 TLS 1.3 证书
sudo cp /opt/atlas-assistant/deploy/caddy/Caddyfile.example /etc/caddy/Caddyfile
# 编辑替换为你的真实域名后重载：
sudo systemctl reload caddy
```

验证服务健康：

```bash
systemctl status codex-app-server assistant-gateway assistant-worker --no-pager
curl -s http://127.0.0.1:8787/health | python3 -m json.tool
```

## 5. 数据备份与回滚

- **数据库在线热备（SQLite WAL 安全方式）**：
  ```bash
  sqlite3 /var/lib/atlas-assistant/data/atlas.db ".backup '/var/backups/atlas-$(date +%F).db'"
  ```
- **L0/L1 Markdown 知识库**：建议在 `/var/lib/atlas-assistant/vault` 初始化独立私有 Git 仓库，定期自动提交快照。
- **媒体大文件目录**：`/var/lib/atlas-assistant/media/blobs` 采用 SHA-256 内容寻址，可直接使用 `rsync` 或 `restic` 增量备份。

## 6. 多端原生客户端打包（Windows / Android / macOS / iOS）

```bash
cd client
pnpm install

# Windows 桌面端安装包
pnpm tauri build

# Android 真机调试与 APK/AAB 打包（需已安装 Android SDK / NDK / rustup android targets）
pnpm tauri android init
pnpm tauri android dev
pnpm tauri android build
```
