# 从零搭建：WeChat (`TashanGKD/RSI-Agent`) + `agent-chat-bridge` 完整指南

先从上游 **WeChat 收发底座（`TashanGKD/RSI-Agent`）** 把微信客户端跑起来，再用 **`agent-chat-bridge`** 提供多 Agent 大脑（`agy` / `codex` / `claude` / `DeepSeek` / `OpenAI` / `Ollama`）与插件能力，**无需修改上游 `TashanGKD/RSI-Agent` 一行源码**即可完整跑通。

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
- 请从上游官方仓库 `https://github.com/TashanGKD/RSI-Agent` 获取微信收发底座（遵循原作者 `NOTICE.md` 许可范围），通过本仓库兼容其公开的 `local-codex` HTTP 接口完成对接。

---

## 第 1 步：安装并登录 `TashanGKD/RSI-Agent` 微信底座

先获取上游微信底座并完成扫码登录：

```sh
git clone https://github.com/TashanGKD/RSI-Agent.git
cd RSI-Agent
```

根据你的系统选择对应路线：

### 路线 A：Windows 11 + WSL 2

按照上游 `deploy/wechat-wsl/README.md` 在 PowerShell 执行环境检查与客户端准备：

```powershell
.\deploy\wechat-wsl\Install-WeChat.ps1 -Action Check
.\deploy\wechat-wsl\Install-WeChat.ps1 -Action Install -PrepareOnly
```

完成显示与账号授权准备后启动微信客户端并用小号扫码登录，再确认状态：

```powershell
.\deploy\wechat-wsl\Install-WeChat.ps1 -Action WaitForLogin
```

确认输出 `login=desktop_open` 并完成该实例的账号绑定与 `owner-replies/config.json` 初始化。

### 路线 B：macOS（Docker / OrbStack + noVNC）或独立 Linux 主机

按照上游 `deploy/wechat-gui/README.md` 与 `docs/INTEGRATION.md` 启动 Linux 微信客户端并用小号扫码登录，然后跑通安装诊断确认无报错：

```sh
python3 -m rsi_agent --config <你的/installation.json> doctor
```

> **第 1 步完成标志**：微信小号已处于登录状态，且 `RSI-Agent` 侧已经拥有可用的 `installation.json` 与 `owner-replies/config.json`（如需进群可同时准备 `groups/config.json`）。

---

## 第 2 步：克隆 `agent-chat-bridge`、生成配对文件并选定 AI 大脑

在运行 AI 引擎的宿主机（或同一台 Linux）拉取本仓库并运行初始化脚本：

```sh
git clone https://github.com/liruirui321/agent-chat-bridge.git
cd agent-chat-bridge

# 第 1 步已单独克隆 RSI-Agent 时加上 --skip-clone；如未克隆，去掉 --skip-clone 会自动拉到 ./vendor/RSI-Agent
./scripts/setup_rsi_wechat.sh --skip-clone
```

脚本会生成仅自己可读写的配对目录与配置：
- `./private/rsi-token.txt`（`0600`，64 位十六进制 Token）
- `./private/rsi-state`（`0700`，状态与任务缓存目录）
- `./private/preferences.txt`（`0600`，纯文本聊天偏好模板）
- `./private/rsi-backend.json`（`0600`，严格匹配上游 7 字段）
- `./config.json`（从 `config.example.json` 复制）

随后编辑 `config.json` 的 `"provider"`，选择你要接管微信回复的 AI 引擎：

- **Antigravity (`agy`)**：
  ```json
  "provider": { "type": "agy", "binary": "agy", "model": "gemini-3-flash", "effort": "medium" }
  ```
- **Codex CLI (`codex`)**：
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

运行巡检确认配置、`plugins_loaded` 与 `0600` 权限通过：

```sh
python3 -m agent_chat_bridge doctor --config config.json
```

---

## 第 3 步：把 `RSI-Agent` 绑定到 `agent-chat-bridge` 并打通回环通道

1. 将 `./private/rsi-token.txt`、`./private/preferences.txt`、`./private/rsi-backend.json` 放到 `RSI-Agent` 触发器所在的环境中：
   - 保证状态目录权限为 `chmod 700`，三个文件权限为 `chmod 600`；
   - 若微信跑在容器或 WSL 内，确保 `rsi-backend.json` 中的 `token_file`、`state`、`preferences_file` 填的是**容器/WSL 内部的绝对路径**；
   - 保持 `rsi-backend.json` 的精确 7 个键不变（`backend`、`endpoint`、`token_file`、`state`、`model`、`preferences_file`、`engineering`）。
2. 在 `RSI-Agent` 的私聊配置（`owner-replies/config.json`）与群聊配置（`groups/config.json`）中，将 `"model"` 字段指向这份 `rsi-backend.json`。
3. **打通本地回环通道**：
   - **跨容器 / WSL / 远程 Linux**：在宿主机建立 SSH 反向隧道，将微信侧的 `127.0.0.1:18766` 转回本机 `127.0.0.1:18765`：
     ```sh
     ssh -fN -o ExitOnForwardFailure=yes -R 127.0.0.1:18766:127.0.0.1:18765 <user>@<wechat-linux-host>
     ```
   - **同机直连 Linux**：无需建立隧道，第 4 步启动 `rsi-worker` 时直接传入 `--port 18766` 与 `rsi-backend.json` 对齐即可。

---

## 第 4 步：启动 `rsi-worker`、全链路验收与常驻运行

### 1. 启动 `agent-chat-bridge rsi-worker`

```sh
python3 -m agent_chat_bridge rsi-worker \
  --config config.json \
  --token-file ./private/rsi-token.txt \
  --port 18765
```
（同机直连时改用 `--port 18766`。）

### 2. 验证 `/health` 握手

```sh
curl -sS -H "Authorization: Bearer $(cat ./private/rsi-token.txt)" http://127.0.0.1:18765/health
```

返回 `{"backend": "local-codex", "ready": true, ...}` 说明鉴权与协议版本已就绪。

### 3. 在 `RSI-Agent` 端跑只读自检并启动监听

先运行不发送微信消息的 `check`：

```sh
cd ../RSI-Agent  # 或你的 RSI-Agent 实际路径
python3 -B -m rsi_agent --config <你的/owner-replies/config.json> replies check
python3 -B -m rsi_agent --config <你的/groups/config.json> groups check
```

两项自检均正常后，启动实时监听：

```sh
python3 -B -m rsi_agent --config <你的/owner-replies/config.json> replies run
python3 -B -m rsi_agent --config <你的/groups/config.json> groups run
```

如需开机/后台常驻，可使用 `systemd`（Linux）或 `launchd`（macOS `~/Library/LaunchAgents/*.plist`）托管 `python3 -m agent_chat_bridge rsi-worker --config ... --token-file ... --port 18765`。

---

## 第 5 步：常见问题排查

| 现象 | 原因与解决办法 |
| --- | --- |
| 启动报错 `Private 0600 permissions required` | 对私密文件执行 `chmod 600 ./private/rsi-token.txt ./private/rsi-backend.json ./private/preferences.txt`，并对状态目录执行 `chmod 700 ./private/rsi-state` |
| `/health` 返回 `401 unauthorized` | 确认 `RSI-Agent` 读取的 `rsi-token.txt` 与 `rsi-worker --token-file` 内容完全一致、无多余空格或换行差异 |
| 大模型回答慢，担心触发 8 秒 HTTP 超时 | `rsi-worker` 收到 `POST /requests` 会立即返回 `202 {"state": "running"}` 并在后台线程执行推理，完全适配 `RSI-Agent` 的异步轮询，不会卡死超时 |
| 报错找不到 `agy` / `codex` / `claude` | 在终端或常驻服务环境变量 `PATH` 中加入对应 CLI 所在目录，并运行 `python3 -m agent_chat_bridge doctor` 确认 `cli_resolved` 非空 |
