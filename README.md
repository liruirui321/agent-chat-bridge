# agent-chat-bridge

一个**零第三方依赖（纯 Python 3.9+ 标准库）**、**多 Agent 后端可切换**、**插件化两级路由**的通用聊天机器人桥接框架。

你可以用它把 **Antigravity (`agy`)**、**Codex (`codex`)**、**Claude Code (`claude`)** 或任意 **OpenAI 兼容 API（DeepSeek / Ollama / vLLM / OpenAI）** 统一抽象成聊天大脑，按需挂载自定义或私有业务插件包（`plugin_modules` / `ACB_PLUGIN_MODULES`），并内置 **纯文本去 Markdown**、**防封号滑窗限流** 与 **连续失败熔断器**，通过 HTTP Webhook 或自定义 Transport 接入微信、飞书、Telegram 等任意聊天通道。

---

## 核心架构

```text
+-----------------------------------------------------------------------+
|  Chat Transports (可插拔聊天通道层)                                     |
|  - CLISimulatorTransport  (30秒本地终端体验 / 群聊与私聊策略调试)        |
|  - HTTPBridgeTransport    (GET /health, POST /v1/message + Bearer鉴权) |
|  - Custom Transport       (继承 ChatTransport 接入微信 / 飞书 / TG)     |
+-----------------------------------+-----------------------------------+
                                    | IncomingMessage / OutgoingReply
                                    v
+-----------------------------------------------------------------------+
|  Core Router & Middleware (策略门控、双层插件路由与防封中间件)           |
|  1. ChatPolicy 门控: enabled / reply_all / selective / mention_only    |
|  2. Tier-1 确定性快路径: 显式口令秒回，免消耗大模型 Token               |
|  3. Tier-2 指令协同: LLM 输出 [[TAG:...]] 指令 -> 外层替换为实时数据    |
|  4. 动态插件加载: plugin_modules / ACB_PLUGIN_MODULES 挂载外部插件包    |
|  5. Middleware: 去 Markdown 纯文本化 / 滑窗限流 / 失败熔断器             |
+-----------------------------------+-----------------------------------+
                                    | AgentProvider.complete()
                                    v
+-----------------------------------------------------------------------+
|  Agent Providers (统一多 Agent 引擎抽象)                                |
|  - AntigravityProvider (`agy` CLI + 会话持久化)                        |
|  - CodexProvider       (`codex` CLI + session resume)                 |
|  - ClaudeCodeProvider  (`claude` CLI + JSON 输出)                      |
|  - OpenAICompatProvider (DeepSeek / OpenAI / Ollama / vLLM)           |
|  - GenericCLIProvider  (任意自定义 CLI 模板)                           |
|  - MockProvider        (内置离线演示后端)                              |
+-----------------------------------------------------------------------+
```

---

## 30 秒快速开始

```sh
git clone https://github.com/liruirui321/agent-chat-bridge.git
cd agent-chat-bridge
cp config.example.json config.json

# 1. 运行全套单元测试（无需任何第三方包或真实 API Key）
python3 -m unittest discover -s tests -v

# 2. 校验配置、已加载插件与密钥文件权限
python3 -m agent_chat_bridge doctor --config config.json

# 3. 启动交互式终端模拟器（支持 /group, /private, /chat <id> 切换会话策略）
python3 -m agent_chat_bridge chat --config config.json

# 4. 或启动 HTTP Webhook 桥接服务（默认仅监听 127.0.0.1:8787）
python3 -m agent_chat_bridge serve --config config.json
```

---

## 一行配置切换 Agent 大脑

在 `config.json` 中替换 `provider` 字段即可无缝切换底层 Agent，业务插件和聊天通道无需任何改动：

- **Antigravity (`agy`)**：
  ```json
  { "type": "agy", "binary": "agy", "model": "gemini-3-flash", "effort": "medium" }
  ```
- **Codex CLI (`codex`)**：
  ```json
  { "type": "codex", "binary": "codex", "model": "gpt-5" }
  ```
- **Claude Code (`claude`)**：
  ```json
  { "type": "claude", "binary": "claude", "model": "sonnet" }
  ```
- **OpenAI 兼容接口（OpenAI / DeepSeek / 本地 Ollama 等）**：
  ```json
  {
    "type": "openai_compat",
    "base_url": "https://api.deepseek.com/v1",
    "api_key_env": "DEEPSEEK_API_KEY",
    "model": "deepseek-chat"
  }
  ```

所有 CLI Provider 均通过 `ThreadStore` 按 `chat_id` 自动持久化上下文会话 ID。

---

## 按会话精细隔离（群聊 / 私聊权限）

`config.json` 的 `chats` 支持针对每个 `chat_id` 独立配置：

- `enabled`: 是否启用机器人（设 `false` 可彻底静默某个群）
- `mode`:
  - `reply_all`：每条消息都回应
  - `selective`：由模型输出 `{"speak": bool, "text": "..."}` 自主判断是否插话
  - `mention_only`：仅回应 `@Bot` 消息（**严格在 Tier-1 插件之前拦截**，防止群里随手发的消息误触发）
- `plain_text`: 是否剥离 Markdown 符号以适配纯文本客户端
- `persona` / `persona_file`: 每个群独立人设提示词
- `enabled_plugins`: 按群白名单开启已注册插件（例如 `["echo"]` 或你的自定义插件名）

---

## 挂载外部 / 私有业务插件包

框架本身自带轻量示例插件 `echo`（用于验证两级路由），任何第三方或私有插件包只需暴露 `register_plugins(registry, cfg)`，即可无需修改核心代码直接加载：

- 在 `config.json` 中配置 `plugins.plugin_modules: ["your_plugin_package"]`；
- 或通过环境变量 `ACB_PLUGIN_MODULES="your_plugin_package"` 动态注入。

详细扩展方式见 [插件开发与挂载指南](docs/PLUGINS.md)。

---

## 对接外部聊天通道（微信 / 飞书 / Telegram）

> 注：本仓库聚焦「Agent 引擎抽象 + 插件路由 + 策略防风控」中立核心，不包含任何闭源 IM 客户端二进制或抓包底座。你可将任意外部客户端收到的消息转发至本框架。

启动 `python3 -m agent_chat_bridge serve` 后，任何外部聊天适配器只需把收到的一条消息 `POST` 到 `/v1/message`：

```sh
curl -sS -X POST http://127.0.0.1:8787/v1/message \
  -H 'Content-Type: application/json' \
  -d '{
    "chat_id": "demo_vip_group",
    "sender_id": "user_01",
    "sender_name": "Alice",
    "text": "ping hello",
    "is_group": true,
    "mentioned": true
  }'
```

返回标准化 JSON (`OutgoingReply`)：

```json
{
  "chat_id": "demo_vip_group",
  "speak": true,
  "text": "[echo] hello",
  "route": "tier1_plugin",
  "plugin_used": "echo",
  "meme_tag": "",
  "blocked_reason": ""
}
```

若配置了环境变量 `ACB_BRIDGE_TOKEN`，服务会强制校验 `Authorization: Bearer <token>`（使用 `hmac.compare_digest` 常量时间比较）。

如果希望把本框架与你现有的 `RSI-Agent` 运行时直接合并运行（进程内 `RSIBridgeAdapter` 或 Sidecar 模式 `HTTPBridgeClient`），请参见 [RSI-Agent 合并集成指南](docs/RSI_AGENT_INTEGRATION.md)；更多架构细节见 [架构说明](docs/ARCHITECTURE.md)。

---

## 安全与合规边界

- 所有包含密钥的 JSON 配置文件在 POSIX 系统下通过 `load_private_json` 强制校验**非符号链接、普通文件且权限为 `0600`**（`chmod 600`），否则拒绝加载。
- 异常信息与 HTTP 错误会自动脱敏替换密钥，不回显凭据。
- 本仓库采用 **MIT 协议** 开源，不包含任何第三方闭源客户端、专有协议二进制文件、真实账号凭据或个人聊天数据。
