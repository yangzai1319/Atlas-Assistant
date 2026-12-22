# Atlas Assistant 仓库协作与安全规则

1. **禁止提交敏感信息**：不得在任何代码、测试、示例配置或文档中写入真实域名、服务器 IP/SSH 别名、Magpie API Key、邮箱密码、JWT 密钥或私有科研原始数据。
2. **外发安全不变量**：`server/mcp_servers/mailbox_mcp.py` 严禁暴露直接外发外部消息的工具；一切对外发送必须经过 `OutboxDispatcher` 并校验用户显式审批令牌与 `idempotency_key`。
3. **上下文控长不变量**：不同任务域必须使用独立 `lane_id`，不得把巡检日志或草稿多轮修改混入用户主聊天线程。
4. **前端界面规范**：新建或重绘 UI 时沿用项目现有的主题和组件体系，根据使用场景自主设计清晰、可用的交互，关注信息层级、状态反馈和基本可访问性。
5. **变更验证**：
   - 服务端 Python 改动需运行 `pytest -v` 与 `python -m compileall app mcp_servers`。
   - 客户端改动需运行 `pnpm typecheck`、`pnpm build` 及 `cargo check --manifest-path src-tauri/Cargo.toml`。

@RTK.md
