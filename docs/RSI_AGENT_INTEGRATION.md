# 与 `TashanGKD/RSI-Agent` 合并集成指南 (RSI-Agent Integration)

`agent-chat-bridge` 以**纯 MIT 许可协议**独立维护，不包含任何上游闭源客户端源码。下面提供三种将 `agent-chat-bridge` 与 `RSI-Agent` 结合使用的方式，推荐优先使用**方式 0**。

---

## 方式 0（最推荐，零改代码直接替换大脑）：`rsi-worker` 兼容协议模式

`agent-chat-bridge rsi-worker` 原生实现了 `TashanGKD/RSI-Agent` 的 `local-codex` HTTP 接口（`GET /health`、`POST /requests` 异步 `202 -> 200` 轮询、`POST /delivery-receipts`、`POST /runtime-heartbeat`），**无需修改 `RSI-Agent` 一行源码**即可切换 `agy` / `codex` / `claude` / `openai_compat` 大脑并挂载插件。

一步安装与全流程请直接阅读：**[微信 + RSI-Agent 从零搭建完整教程](RSI_WECHAT_QUICKSTART.md)**。

---

## 方式 A：进程内插件集成（`RSIBridgeAdapter`）

如果你希望继续保留 `RSI-Agent` 自带的后端调用循环，只复用 `agent-chat-bridge` 的插件路由体系：将 `agent_chat_bridge/`（以及你自己的自定义插件包，如有）安装或同步到 `RSI-Agent` 运行环境中，在触发器循环里调用 `RSIBridgeAdapter`：

```python
from agent_chat_bridge.adapters.rsi_bridge import RSIBridgeAdapter

adapter = RSIBridgeAdapter.from_env(
    bot_name='MyBot',
    plugin_modules=('my_private_plugins',),  # 可选：挂载外部或私有插件模块
    plugin_config={
        'echo': {'enabled': False},
    },
)

# 1. Tier-1 显式口令快路径（按群隔离 enabled_plugins，先于模型执行）
fast_reply = adapter.try_handle_tier1(
    incoming_text,
    chat_id=group_id,
    quote_text=quoted_text,
    enabled_plugins=('my_plugin',),
    is_group=True,
    mentioned=was_mentioned,
)

# 2. Tier-2 拼装插件能力提示词到大模型上下文
system_prompt += '\n' + adapter.build_system_prompt(('my_plugin',))

# 3. 模型回复后自动解析 [[TAG:...]] 等自定义指令
final_reply = adapter.resolve_directives(
    model_reply,
    enabled_plugins=('my_plugin',),
)
```

---

## 方式 B：独立通用 HTTP Bridge 服务（`HTTPBridgeClient`）

如果希望彻底解耦进程或接入自定义 Webhook 客户端（飞书 / Telegram / 其他 IM 网关）：

1. 启动 `agent-chat-bridge` HTTP 服务：
   ```sh
   ACB_BRIDGE_TOKEN="replace-with-strong-token" \
     python3 -m agent_chat_bridge serve --config config.json
   ```
2. 在外部消息循环中通过 `HTTPBridgeClient` 转发消息：
   ```python
   from agent_chat_bridge.adapters.rsi_bridge import HTTPBridgeClient

   client = HTTPBridgeClient('http://127.0.0.1:8787', bearer_token='replace-with-strong-token')
   resp = client.send_message(
       chat_id='group_alpha',
       sender_id='user_01',
       text='ping hello',
       is_group=True,
       mentioned=True,
   )
   if resp.get('speak'):
       send_to_chat(resp['text'])
   ```

---

## 安全与权限建议

- 所有密钥、Token 文件（如 `rsi-token.txt`）与群聊状态标记均应保持 `0600` 权限（`chmod 600`），状态目录保持 `0700`。
- 每次更新 `agent-chat-bridge` 后，建议执行 `python3 -m agent_chat_bridge doctor --config config.json` 与 `python3 -m unittest discover -s tests -v` 核验权限与行为。
