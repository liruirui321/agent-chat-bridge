# 与 RSI-Agent 合并集成指南 (RSI-Agent Integration)

`agent-chat-bridge` 以**纯 MIT 许可协议**独立维护，不包含任何上游闭源客户端源码。若你本地已经有一套正在运行的 `RSI-Agent`（例如接好微信收发与队列的容器实例），可以通过下面任意一种方式把两套系统无缝合为一体：

---

## 方式 A：进程内集成（`RSIBridgeAdapter`，推荐）

将 `agent_chat_bridge/`（以及你自己的自定义插件包，如有）同步或安装到你的 `RSI-Agent` 运行环境中（`PYTHONPATH` 可导入即可），然后在触发器循环里调用 `RSIBridgeAdapter`：

```python
from agent_chat_bridge.adapters.rsi_bridge import RSIBridgeAdapter

adapter = RSIBridgeAdapter.from_env(
    bot_name='MyBot',
    plugin_modules=('my_private_plugins',),  # 可选：挂载外部或私有插件模块
    plugin_config={
        'echo': {'enabled': False},
        # 在此透传你自己的插件配置 dict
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

优势：
- **零网络额外开销**，继续沿用你本地的原生消息校验、防撤回与发送队列。
- **插件热插拔**：通过 `plugin_modules`、`extra_plugins` 或 `ACB_PLUGIN_MODULES` 注入的新 `ChatPlugin`，无需重写外层循环即可直接同步给所有已启用群聊。

---

## 方式 B：独立 Sidecar HTTP 服务（`HTTPBridgeClient`）

如果希望彻底解耦进程或跨语言调用：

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

- 每个群聊目录中的开关标记与配置（例如 `bridge_enabled`）以及所有 API 密钥 JSON 均应保持 `0600` 权限（`chmod 600`），并严格排除无需接入的群聊。
- 每次升级 `agent-chat-bridge` 或外部插件包后，只需重新运行你的同步脚本并跑一遍集成测试，即可把新后端与新插件平滑推送到线上运行实例。
