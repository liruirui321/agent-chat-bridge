# 从零搭建：WeChat (`TashanGKD/RSI-Agent`) + `agent-chat-bridge` 完整指南

只需克隆 `liruirui321/agent-chat-bridge` 一个仓库，通过内置的 `scripts/setup_rsi_wechat.sh` 与 `rsi-worker` 兼容协议服务，即可在几分钟内把 **Linux / WSL / Docker 微信客户端** 接入 **Antigravity (`agy`)**、**Codex (`codex`)**、**Claude Code (`claude`)** 或任意 **OpenAI 兼容接口（DeepSeek / OpenAI / Ollama）**，无需修改上游 `TashanGKD/RSI-Agent` 的源码。

---

## 整体架构

```text
+-----------------------------------+       SSH 反向隧道 / 本地回环
|  WeChat 端 (TashanGKD/RSI-Agent)  |  <===============================>  127.0.0.1:18766 -> 127.0.0.1:18765
|  - 官方 Linux 微信桌面客户端       |      HTTP + Bearer 64-hex Token
|  - 触发器: replies run / groups run|
|  - 读取 private/rsi-backend.json  |
+-----------------------------------+
                                                                                 |
                                                                                 v
                                                       +---------------------------------------------------+
                                                       |  agent-chat-bridge rsi-worker (本机 AI 接收端)     |
                                                       |  - 兼容 GET /health, POST /requests (202/200)     |
                                                       |  - 一键切换 agy / codex / claude / openai_compat  |
                                                       |  - 按 chat_id 隔离人设、纯文本清洗与插件两级路由   |
                                                       +---------------------------------------------------+
```

### 版权与合规边界说明

- 本仓库（`agent-chat-bridge`）以 **MIT 协议** 独立开源，不打包、不再分发 `TashanGKD/RSI-Agent` 的源码或腾讯官方微信客户端二进制。
- `scripts/setup_rsi_wechat.sh` 会在本地帮你从上游官方仓库 `https://github.com/TashanGKD/RSI-Agent.git` 拉取微信收发底座（遵循原作者 `NOTICE.md` 许可范围），并通过 `RSI-Agent` 公开的本地回环 `local-codex` HTTP 接口对接。

---

## 第 1 步：克隆本仓库并一键初始化

```sh
git clone https://github.com/liruirui321/agent-chat-bridge.git
cd agent-chat-bridge

# 自动拉取上游 TashanGKD/RSI-Agent 到 ./vendor/RSI-Agent
# 并生成 0600 权限的 Token、state 目录、preferences.txt 与 rsi-backend.json
./scripts/setup_rsi_wechat.sh
```

常用可选参数：

- `--dir <path>`：自定义 `RSI-Agent` 克隆目录（默认 `./vendor/RSI-Agent`）
- `--private-dir <path>`：自定义生成私密文件目录（默认 `./private`）
- `--worker-port <port>`：本地 `rsi-worker` 监听端口（默认 `18765`）
- `--tunnel-port <port>`：写入 `rsi-backend.json` 的回环端口（默认 `18766`）
- `--skip-clone`：若你本机已有 `RSI-Agent`，可跳过克隆步骤

---

## 第 2 步：在 `config.json` 选择你的 Agent 大脑

脚本会自动从 `config.example.json` 复制出 `config.json`。按你常用的 AI 后端修改其中 `"provider"` 段即可：

- **Antigravity (`agy`)**：
  ```json
  "provider": { "type": "agy", "binary": "agy", "model": "gemini-3-flash", "effort": "medium" }
  ```
- **Codex (`codex`)**：
  ```json
  "provider": { "type": "codex", "binary": "codex", "model": "gpt-5" }
  ```
- **Claude Code (`claude`)**：
  ```json
  "provider": { "type": "claude", "binary": "claude", "model": "sonnet" }
  ```
- **OpenAI / DeepSeek / 本地 Ollama**：
  ```json
  "provider": {
    "type": "openai_compat",
    "base_url": "https://api.deepseek.com/v1",
    "api_key_env": "DEEPSEEK_API_KEY",
    "model": "deepseek-chat"
  }
  ```

运行巡检确认配置与 `0600` 权限正常：

```sh
python3 -m agent_chat_bridge doctor --config config.json
```

---

## 第 3 步：启动并登录 `TashanGKD/RSI-Agent` 微信客户端

根据你的操作系统二选一：

### 路线 A：Windows + WSL

直接按照刚克隆下来的上游指南操作：
`./vendor/RSI-Agent/deploy/wechat-wsl/README.md`

### 路线 B：macOS（Docker / OrbStack + noVNC）或独立 Linux 主机

按照 `./vendor/RSI-Agent/docs/INTEGRATION.md` 启动 Linux 微信容器或桌面环境并用微信扫码登录，然后：

1. 将 `./private/rsi-token.txt`、`./private/preferences.txt`、`./private/rsi-backend.json` 放到微信触发器可见的私有目录（若运行在容器或 WSL 内，确保路径为容器内绝对路径、`rsi-state` 目录为 `0700`、三个文件权限均为 `chmod 600`）。
2. 在 `RSI-Agent` 的私聊配置（`owner-replies/config.json`）与群聊配置（`groups/config.json`）中，把 `"model"` 字段指向上面这份 `rsi-backend.json` 的路径。

> 注意：`RSI-Agent` 严格要求 `rsi-backend.json` 必须且仅包含 `backend`、`endpoint`、`token_file`、`state`、`model`、`preferences_file`、`engineering` 这 7 个字段，`setup_rsi_wechat.sh` 已按此格式生成。

---

## 第 4 步：打通本地回环并启动 `rsi-worker`

### 情况 1：微信在 Docker 容器 / WSL / 另一台 Linux 中

在运行 `agent-chat-bridge` 的宿主机上启动一条本地 SSH 反向隧道，将容器内的 `127.0.0.1:18766` 映射回宿主机的 `127.0.0.1:18765`：

```sh
ssh -fN -o ExitOnForwardFailure=yes -R 127.0.0.1:18766:127.0.0.1:18765 <user>@<wechat-linux-host>
```

### 情况 2：微信触发器与 `agent-chat-bridge` 跑在同一台 Linux 机器上

无需 SSH 隧道，直接让 `rsi-worker` 监听 `18766`（或与 `rsi-backend.json` 中 `endpoint` 保持一致的同一端口）即可：

```sh
python3 -m agent_chat_bridge rsi-worker \
  --config config.json \
  --token-file ./private/rsi-token.txt \
  --port 18766
```

跨容器/WSL 场景默认启动命令：

```sh
python3 -m agent_chat_bridge rsi-worker \
  --config config.json \
  --token-file ./private/rsi-token.txt \
  --port 18765
```

---

## 第 5 步：全链路验收与常驻运行

### 1. 检查 Worker 健康状态

```sh
curl -sS -H "Authorization: Bearer $(cat ./private/rsi-token.txt)" http://127.0.0.1:18765/health
```

看到 `{"backend": "local-codex", "ready": true, ...}` 即表示接口与鉴权协议已完全对齐。

### 2. 在 `RSI-Agent` 端运行只读自检（不发送微信消息）

```sh
cd ./vendor/RSI-Agent
python3 -B -m rsi_agent --config <你的/owner-replies/config.json> replies check
python3 -B -m rsi_agent --config <你的/groups/config.json> groups check
```

### 3. 启动微信消息监听

```sh
python3 -B -m rsi_agent --config <你的/owner-replies/config.json> replies run
python3 -B -m rsi_agent --config <你的/groups/config.json> groups run
```

如需开机/后台常驻，可用 `systemd`（Linux）或 `launchd`（macOS `~/Library/LaunchAgents/*.plist`）托管 `python3 -m agent_chat_bridge rsi-worker --config ...`。

---

## 第 6 步：常见问题排查

| 现象 | 原因与解决办法 |
| --- | --- |
| 启动报错 `Private 0600 permissions required` | 对私钥文件执行 `chmod 600 ./private/rsi-token.txt ./private/rsi-backend.json ./private/preferences.txt`，并对状态目录执行 `chmod 700 ./private/rsi-state` |
| `/health` 返回 `401 unauthorized` | 确认 `RSI-Agent` 读取的 `rsi-token.txt` 与 `rsi-worker --token-file` 内容完全一致、无多余空格或换行差异 |
| 大模型回答慢，担心触发 8 秒 HTTP 超时 | `rsi-worker` 收到 `POST /requests` 会立即返回 `202 {"state": "running"}` 并在后台线程执行推理，完全适配 `RSI-Agent` 的异步轮询，不会卡死超时 |
| 报错找不到 `agy` / `codex` / `claude` | 在终端或常驻服务环境变量 `PATH` 中加入对应 CLI 所在目录，并运行 `python3 -m agent_chat_bridge doctor` 确认 `cli_resolved` 非空 |
