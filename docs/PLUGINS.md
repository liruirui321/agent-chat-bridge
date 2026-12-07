# 插件开发与动态挂载指南 (Plugins)

## 1. 内置示例插件 (`echo`)

框架内置了一个轻量级 `EchoPlugin`（插件名 `echo`），用于验证两级路由是否正常工作：

- **Tier-1 显式口令**：发送 `echo hello` 或 `ping world`，不经过大模型直接返回 `[echo] ...`。
- **Tier-2 模型指令**：提示词开启后，模型可输出 `[[ECHO:示例文本]]`，外层解析器自动替换为 `[echo] 示例文本`。

如在生产环境不需要示例插件，可在配置中关闭：

```json
{
  "plugins": {
    "echo": { "enabled": false }
  }
}
```

## 2. 编写自定义插件

继承 `agent_chat_bridge.plugins.ChatPlugin`，实现 3 个方法：

- `try_handle(msg, bot_name) -> str | None`：拦截显式命令（Tier-1 快路径）。
- `system_prompt() -> str`：告诉大模型何时输出你的自定义指令标签。
- `resolve_directive(reply_text) -> str`：把大模型输出中的标签替换为实时 API 查询结果。

## 3. 通过 `plugin_modules` 挂载外部 / 私有插件包

无需改动核心仓库代码，只需在你的独立插件包中导出 `register_plugins(registry, cfg)`：

```python
from agent_chat_bridge.plugins import PluginRegistry


def register_plugins(registry: PluginRegistry, cfg: dict | None = None) -> PluginRegistry:
    raw = cfg or {}
    # 根据 raw 中的配置项注册你的 ChatPlugin 实例
    # registry.register(MyCustomPlugin(...))
    return registry
```

然后在 `config.json` 中声明模块名，或设置环境变量 `ACB_PLUGIN_MODULES`（多个模块以英文逗号分隔）：

```json
{
  "plugins": {
    "plugin_modules": ["my_private_plugins"],
    "echo": { "enabled": false },
    "my_service": {
      "enabled": true,
      "api_config": "./private/my_service.json"
    }
  }
}
```

### 密钥文件规范 (`0600`)

如果自定义插件需要读取包含密钥的 JSON 文件，建议统一调用 `agent_chat_bridge.config.load_private_json`：

- 仅接受非符号链接的普通文件；
- 在 POSIX 系统上强制要求文件权限为 `0600`（`chmod 600`），且字段名以 `_config` 或 `_file` 结尾时可由 `agent-chat-bridge doctor` 自动巡检。
