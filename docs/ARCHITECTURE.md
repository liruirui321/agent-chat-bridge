# 架构设计 (Architecture)

## 分层职责

1. **Transport 层 (`agent_chat_bridge/transports/`)**
   - 只负责从聊天入口收消息、还原为 `IncomingMessage`，并把 `OutgoingReply` 发回原会话。
   - 默认提供 `CLISimulatorTransport` 与 `HTTPBridgeTransport`。外部微信、飞书、Telegram 适配器只需实现 `ChatTransport` 或直接请求 `/v1/message`。

2. **Core Router 层 (`agent_chat_bridge/core/router.py`)**
   - 加载每个 `chat_id` 的 `ChatPolicy`。
   - **前置隔离**：先判断 `policy.enabled`，再判断 `mention_only`（未 `@` 直接静默，不触发任何插件或大模型）。
   - **两级插件协同**：
     - **Tier 1**：遍历已开启插件的 `try_handle()`，显式口令与分享链接直接走零延迟快路径；
     - **Tier 2**：把已开启插件的 `system_prompt()` 拼装入大模型上下文，模型决策需要查实时数据时输出 `[[TAG:...]]` 占位指令，外层立即调用 `resolve_directive()` 替换为真实 API 结果并防幻觉清理。

3. **Provider 层 (`agent_chat_bridge/providers/`)**
   - 统一抽象 `AgentProvider.complete(messages, chat_id, system_prompt, json_mode)`。
   - CLI 类后端（`agy` / `codex` / `claude` / `cli`）通过 `ThreadStore` 持久化会话 ID；HTTP 类后端（`openai_compat`）直接走标准 `/v1/chat/completions`。

4. **Middleware 层 (`agent_chat_bridge/middleware/`)**
   - `RateLimiter`：基于本地状态文件的滑动窗口限流（最小发送间隔、每分钟上限、每小时上限），支持通过 `ACB_*` 环境变量调节。
   - `CircuitBreaker`：连续异常达到阈值自动熔断保护。
   - `sanitize_plain_text`：去除 Markdown 代码块、粗体、标题、列表标记，把 `[标题](url)` 转成纯文本可读格式。
