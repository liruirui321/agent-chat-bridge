"""Core conversation routing, policy gating, and two-tier plugin orchestration."""
from __future__ import annotations
import json

from ..config import BridgeConfig
from ..middleware.humanize import CircuitBreaker, RateLimiter
from ..middleware.wechat_style import extract_meme_tag, sanitize_plain_text
from ..plugins import PluginRegistry, create_plugins
from ..providers import AgentProvider, ProviderError, create_provider
from ..types import ChatPolicy, IncomingMessage, OutgoingReply


class ChatBridgeEngine:
    """Routes normalized IncomingMessages across policies, plugins, providers, and middleware."""

    def __init__(
        self,
        config: BridgeConfig,
        *,
        provider: AgentProvider | None = None,
        plugins: PluginRegistry | None = None,
        rate_limiter: RateLimiter | None = None,
        circuit_breaker: CircuitBreaker | None = None,
    ):
        self.config = config
        self.provider = provider or create_provider(config.provider, state_dir=config.state_dir)
        self.plugins = plugins or create_plugins(config.plugins)

        hcfg = config.humanize or {}
        self.humanize_enabled = bool(hcfg.get('enabled', False))
        if self.humanize_enabled:
            self.rate_limiter = rate_limiter or RateLimiter(
                config.state_dir,
                min_gap=float(hcfg.get('min_gap', 10.0)),
                max_per_min=int(hcfg.get('max_per_min', 6)),
                max_per_hour=int(hcfg.get('max_per_hour', 120)),
            )
            self.circuit_breaker = circuit_breaker or CircuitBreaker(
                config.state_dir,
                threshold=int(hcfg.get('circuit_threshold', 3)),
            )
        else:
            self.rate_limiter = rate_limiter
            self.circuit_breaker = circuit_breaker

    def _is_mentioned(self, msg: IncomingMessage) -> bool:
        if msg.mentioned:
            return True
        bot = self.config.bot_name.strip().lower()
        return bool(bot and f'@{bot}' in (msg.text or '').lower())

    def _build_system_prompt(self, msg: IncomingMessage, policy: ChatPolicy, active_plugins: list, *, json_mode: bool) -> str:
        del msg
        parts = [f'你的名字叫 {self.config.bot_name}，正在通过聊天窗口和对方自然对话。']
        if policy.persona:
            parts.append(f'[会话人设与偏好]\n{policy.persona}')
        if policy.plain_text:
            parts.append('请使用自然简洁的纯文本回复（1～3 句口语为主），禁用 Markdown 加粗/标题/反引号。')
        for plugin in active_plugins:
            block = plugin.system_prompt().strip()
            if block:
                parts.append(block)
        if json_mode:
            parts.append(
                '当前处于群聊选择性回复模式：只在对方明显是对你说话、提问、@你或话题需要你时才发言。'
                '请严格输出合法 JSON 对象：{"speak": true/false, "text": "简短回复正文；不发言则为空"}。'
            )
        return '\n\n'.join(parts)

    def _apply_post(self, text: str, policy: ChatPolicy, active_plugins: list) -> tuple[str, str]:
        out = text
        for plugin in active_plugins:
            out = plugin.resolve_directive(out)
        out, meme = extract_meme_tag(out)
        if policy.plain_text:
            out = sanitize_plain_text(out)
        return out.strip(), meme

    def _guard_rate_and_breaker(self, msg: IncomingMessage, reply: OutgoingReply) -> OutgoingReply:
        if not reply.speak or not self.humanize_enabled:
            return reply
        if self.circuit_breaker and self.circuit_breaker.is_tripped():
            return OutgoingReply(chat_id=msg.chat_id, speak=False, route='blocked', blocked_reason='circuit_breaker_open')
        if self.rate_limiter:
            wait = self.rate_limiter.next_wait()
            if wait > 0:
                return OutgoingReply(chat_id=msg.chat_id, speak=False, route='rate_limited', blocked_reason=f'wait_{wait}s')
            self.rate_limiter.record()
        return reply

    def handle_message(self, msg: IncomingMessage) -> OutgoingReply:
        """Process one incoming chat event end-to-end and return an OutgoingReply."""
        policy = self.config.policy_for(msg.chat_id)
        if not policy.enabled:
            return OutgoingReply(chat_id=msg.chat_id, speak=False, route='disabled', blocked_reason='chat_disabled')

        if msg.is_group and policy.mode == 'mention_only' and not self._is_mentioned(msg):
            return OutgoingReply(chat_id=msg.chat_id, speak=False, route='quiet', blocked_reason='mention_only')

        active_plugins = self.plugins.for_names(policy.enabled_plugins)

        # Tier-1 deterministic fast-path
        for plugin in active_plugins:
            hit = plugin.try_handle(msg, bot_name=self.config.bot_name)
            if hit:
                final_text = sanitize_plain_text(hit) if policy.plain_text else hit.strip()
                return self._guard_rate_and_breaker(
                    msg,
                    OutgoingReply(chat_id=msg.chat_id, speak=True, text=final_text, route='tier1_plugin', plugin_used=plugin.name),
                )

        # Tier-2 AgentProvider turn + directive post-processing
        json_mode = msg.is_group and policy.mode == 'selective'
        system_prompt = self._build_system_prompt(msg, policy, active_plugins, json_mode=json_mode)
        messages = list(msg.history or [])
        user_content = msg.text if not msg.sender_name or not msg.is_group else f'{msg.sender_name}: {msg.text}'
        if msg.quote_text:
            user_content = f'[引用]\n{msg.quote_text}\n\n{user_content}'
        messages.append({'role': 'user', 'content': user_content})

        try:
            res = self.provider.complete(messages, chat_id=msg.chat_id, system_prompt=system_prompt, json_mode=json_mode)
        except ProviderError as exc:
            if self.circuit_breaker:
                self.circuit_breaker.record_failure(str(exc))
            return OutgoingReply(chat_id=msg.chat_id, speak=False, route='provider_error', blocked_reason=str(exc)[:160])

        speak = res.speak
        raw_text = res.text
        if json_mode:
            try:
                parsed = json.loads(raw_text)
                if isinstance(parsed, dict) and 'speak' in parsed:
                    speak = bool(parsed['speak'])
                    raw_text = str(parsed.get('text') or '')
            except ValueError:
                pass

        if not speak or not raw_text.strip():
            return OutgoingReply(chat_id=msg.chat_id, speak=False, route='quiet')

        final_text, meme_tag = self._apply_post(raw_text, policy, active_plugins)
        if not final_text and not meme_tag:
            return OutgoingReply(chat_id=msg.chat_id, speak=False, route='quiet')

        out = OutgoingReply(chat_id=msg.chat_id, speak=True, text=final_text, route='tier2_provider', meme_tag=meme_tag)
        guarded = self._guard_rate_and_breaker(msg, out)
        if guarded.speak and self.circuit_breaker:
            self.circuit_breaker.record_success()
        return guarded
