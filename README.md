# agent-chat-bridge

一个**零第三方依赖（纯 Python 3.9+ 标准库）**、**多 Agent 后端可切换**、**插件化两级路由**的通用聊天机器人桥接框架。

## 10 秒看懂两层分工

整套方案拆成**职责完全解耦的两层**：

1. **微信收发底座（上游 [TashanGKD/RSI-Agent](https://github.com/TashanGKD/RSI-Agent)）**：
   负责 Linux / WSL / Docker 微信客户端、扫码登录、原生读库与 V2 安全队列发送（遵循原作者 `NOTICE.md`，本仓库不打包也不再分发其源码）。
2. **通用 AI 大脑层（本仓库 `agent-chat-bridge`，MIT 协议）**：
   零改动兼容 `RSI-Agent` 的本地 HTTP 接口，让你一行配置自由切换 **Antigravity (`agy`)**、**Codex (`codex`)**、**Claude Code (`claude`)** 或任意 **OpenAI 兼容 API（DeepSeek / OpenAI / Ollama / vLLM）**，并内置多群隔离、纯文本去 Markdown、限流熔断与动态插件扩展。

---

## 完整搭建流程（从 `TashanGKD/RSI-Agent` 起步，4 步跑通）

### Step 1：先安装并登录 `TashanGKD/RSI-Agent` 微信底座

先把微信客户端与触发器跑起来：

```sh
git clone https://github.com/TashanGKD/RSI-Agent.git
cd RSI-Agent
```

按你的平台完成安装与扫码登录：

- **Windows 11 + WSL 2**：按上游 `deploy/wechat-wsl/README.md` 在 PowerShell 依次执行：
  `.\deploy\wechat-wsl\Install-WeChat.ps1 -Action Check` -> `.\deploy\wechat-wsl\Install-WeChat.ps1 -Action Install -PrepareOnly` -> 扫码登录 -> `.\deploy\wechat-wsl\Install-WeChat.ps1 -Action WaitForLogin`（确认返回 `login=desktop_open` 并完成本机账号绑定）。
- **macOS（Docker / OrbStack）或独立 Linux 主机**：按上游 `deploy/wechat-gui/README.md` 与 `docs/INTEGRATION.md` 启动 Linux 微信客户端并扫码登录，跑通：
  `python3 -m rsi_agent --config <你的/installation.json> doctor`。

> **本步完成标志**：微信小号已在线，且 `RSI-Agent` 侧已准备好 `installation.json` 与 `owner-replies/config.json`（及可选 `groups/config.json`）。

### Step 2：拉取 `agent-chat-bridge` 并生成配对文件 + 选择 AI 大脑

```sh
git clone https://github.com/liruirui321/agent-chat-bridge.git
cd agent-chat-bridge

# 你已在 Step 1 克隆过 RSI-Agent，加 --skip-clone 即可；若尚未克隆可去掉该参数（会自动拉到 ./vendor/RSI-Agent）
./scripts/setup_rsi_wechat.sh --skip-clone
```

脚本会自动创建受保护（`0600`/`0700`）的配对文件与初始配置：
- `private/rsi-token.txt`（64 位随机 Bearer Token）
- `private/preferences.txt`（纯文本口语回复规范）
- `private/rsi-backend.json`（`RSI-Agent` 标准 7 字段后端配置，默认回环端口 `18766`）
- `config.json`（从 `config.example.json` 复制）

编辑 `config.json` 的 `"provider"`，选择你想用的底层 AI（见下方 [一行配置切换 Agent 大脑](#一行配置切换-agent-大脑)）。

### Step 3：把 `RSI-Agent` 的 `model` 指向 `agent-chat-bridge`（零改上游源码）

1. 将 `./private/rsi-token.txt`、`./private/preferences.txt`、`./private/rsi-backend.json` 放到 `RSI-Agent` 触发器可读的私有目录，全部保持 `chmod 600`（状态目录 `rsi-state` 保持 `chmod 700`；若在容器/WSL 内运行，确认 `rsi-backend.json` 内的路径是容器/WSL 内的绝对路径）。
2. 在 `RSI-Agent` 的私聊配置（`owner-replies/config.json`）与群聊配置（`groups/config.json`）中，把 `"model"` 字段指向这份 `rsi-backend.json`。
3. **跨容器 / WSL / 远程 Linux 时**，在运行 `agent-chat-bridge` 的机器上打通本地 SSH 反向隧道：
   ```sh
   ssh -fN -o ExitOnForwardFailure=yes -R 127.0.0.1:18766:127.0.0.1:18765 <user>@<wechat-linux-host>
   ```
   （若 `RSI-Agent` 与 `agent-chat-bridge` 跑在同一台 Linux 机器，无需隧道，Step 4 启动参数直接改用 `--port 18766`。）

### Step 4：启动 `rsi-worker` 并验收收发

```sh
# 1. 启动兼容 TashanGKD/RSI-Agent 的 Worker（同机直连时改为 --port 18766）
python3 -m agent_chat_bridge rsi-worker \
  --config config.json \
  --token-file ./private/rsi-token.txt \
  --port 18765

# 2. 另开终端检查 /health（返回 {"backend": "local-codex", "ready": true, ...} 即联通）
curl -sS -H "Authorization: Bearer $(cat ./private/rsi-token.txt)" http://127.0.0.1:18765/health
```

然后在 `RSI-Agent` 目录执行只读检查与启动监听：

```sh
python3 -B -m rsi_agent --config <你的/owner-replies/config.json> replies check
python3 -B -m rsi_agent --config <你的/groups/config.json> groups check

python3 -B -m rsi_agent --config <你的/owner-replies/config.json> replies run
python3 -B -m rsi_agent --config <你的/groups/config.json> groups run
```

更详细的逐项排错表、常驻运行模板与参数说明见：**[微信 + RSI-Agent 完整搭建教程](docs/RSI_WECHAT_QUICKSTART.md)**。

---

## 一行配置切换 Agent 大脑

在 `config.json` 中替换 `provider` 字段即可无缝切换底层 Agent，插件与通道无需任何改动：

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

## 核心架构

```text
+-------------------------------------------------------------------------+
|  Chat Transports (可插拔聊天通道层)                                       |
|  - RSIWorkerTransport     (兼容 TashanGKD/RSI-Agent local-codex HTTP协议)|
|  - CLISimulatorTransport  (30秒本地终端体验 / 群聊与私聊策略调试)          |
|  - HTTPBridgeTransport    (GET /health, POST /v1/message + Bearer鉴权)   |
|  - Custom Transport       (继承 ChatTransport 接入飞书 / Telegram 等)     |
+------------------------------------+------------------------------------+
                                     | IncomingMessage / OutgoingReply
                                     v
+-------------------------------------------------------------------------+
|  Core Router & Middleware (策略门控、双层插件路由与防封中间件)             |
|  1. ChatPolicy 门控: enabled / reply_all / selective / mention_only      |
|  2. Tier-1 确定性快路径: 显式口令秒回，免消耗大模型 Token                 |
|  3. Tier-2 指令协同: LLM 输出 [[TAG:...]] 指令 -> 外层替换为实时数据      |
|  4. 动态插件加载: plugin_modules / ACB_PLUGIN_MODULES 挂载外部插件包      |
|  5. Middleware: 去 Markdown 纯文本化 / 滑窗限流 / 失败熔断器               |
+------------------------------------+------------------------------------+
                                     | AgentProvider.complete()
                                     v
+-------------------------------------------------------------------------+
|  Agent Providers (统一多 Agent 引擎抽象)                                  |
|  - AntigravityProvider (`agy` CLI + 会话持久化)                          |
|  - CodexProvider       (`codex` CLI + session resume)                   |
|  - ClaudeCodeProvider  (`claude` CLI + JSON 输出)                        |
|  - OpenAICompatProvider (DeepSeek / OpenAI / Ollama / vLLM)             |
|  - GenericCLIProvider  (任意自定义 CLI 模板)                             |
|  - MockProvider        (内置离线演示后端)                                |
+-------------------------------------------------------------------------+
```

---

## 不装微信？30 秒本地终端体验 / 通用 HTTP Webhook 接入

如果你想先离线试跑框架逻辑，或者对接飞书 / Telegram 等自建机器人：

```sh
cp config.example.json config.json

# 1. 运行全套单元测试（无需任何第三方包或真实 API Key）
python3 -m unittest discover -s tests -v

# 2. 校验配置、已加载插件与密钥文件权限
python3 -m agent_chat_bridge doctor --config config.json

# 3. 启动交互式终端模拟器（支持 /group, /private, /chat <id> 切换会话策略）
python3 -m agent_chat_bridge chat --config config.json

# 4. 或启动通用 HTTP Webhook 服务（默认仅监听本机回环 127.0.0.1:8787，与 localhost:8787 等价）
python3 -m agent_chat_bridge serve --config config.json
```

外部脚本把消息 `POST` 到本机 `http://127.0.0.1:8787/v1/message`（仅本机回环访问）：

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

返回标准化 JSON (`OutgoingReply`)；若配置环境变量 `ACB_BRIDGE_TOKEN`，服务会强制校验 `Authorization: Bearer <token>`（使用 `hmac.compare_digest` 常量时间比较）。更多细节见 [RSI-Agent 集成说明](docs/RSI_AGENT_INTEGRATION.md) 与 [架构说明](docs/ARCHITECTURE.md)。

---

## 按会话精细隔离 & 动态挂载外部/私有插件包

- `config.json` 的 `chats` 支持针对每个 `chat_id` 独立设置：`enabled`（静默某群）、`mode`（`reply_all` / `selective` / `mention_only`，未 `@` 严格拦截在插件前）、`plain_text`、`persona` / `persona_file`、`enabled_plugins`。
- 框架自带轻量示例插件 `echo`；任何外部或私有插件包只需导出 `register_plugins(registry, cfg)`，在 `config.json` 配置 `plugins.plugin_modules` 或通过 `ACB_PLUGIN_MODULES` 环境变量即可无缝挂载，详见 [插件开发与挂载指南](docs/PLUGINS.md)。

---

## 安全与合规边界

- 所有包含密钥的 JSON 配置文件与 Token 文件在 POSIX 系统下强制校验**非符号链接、普通文件且权限为 `0600`**（`chmod 600`），否则拒绝加载。
- 异常信息与 HTTP 错误会自动脱敏替换密钥，不回显凭据。
- 本仓库采用 **MIT 协议** 开源，不包含任何第三方闭源客户端、专有协议二进制文件、真实账号凭据或个人聊天数据。
