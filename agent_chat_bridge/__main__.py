"""Command-line entrypoint for agent-chat-bridge (`chat`, `serve`, `rsi-worker`, `doctor`)."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import shutil
import sys

from .config import BridgeConfig, ConfigError
from .core.router import ChatBridgeEngine
from .transports.cli_sim import CLISimulatorTransport
from .transports.http_bridge import HTTPBridgeTransport, resolve_bearer_token
from .transports.rsi_worker import RSIWorkerTransport, load_worker_token


def _load_engine(config_path: str | None) -> tuple[BridgeConfig, ChatBridgeEngine]:
    if config_path:
        cfg = BridgeConfig.from_file(config_path)
    elif Path('config.json').is_file():
        cfg = BridgeConfig.from_file('config.json')
    elif Path('config.example.json').is_file():
        cfg = BridgeConfig.from_file('config.example.json')
    else:
        cfg = BridgeConfig()
    return cfg, ChatBridgeEngine(cfg)


def _check_secret_file(raw_path: str) -> str:
    p = Path(raw_path).expanduser()
    if not p.exists():
        return 'missing'
    if p.is_symlink():
        return 'unsafe_symlink'
    if os.name == 'posix' and (p.stat().st_mode & 0o077):
        return f'unsafe_perms_{oct(p.stat().st_mode & 0o777)}'
    return 'ok_0600'


def _cmd_doctor(cfg: BridgeConfig, engine: ChatBridgeEngine) -> dict:
    provider_type = str(cfg.provider.get('type') or 'mock').lower()
    binary = str(cfg.provider.get('binary') or provider_type)
    cli_path = shutil.which(binary) if provider_type in ('agy', 'antigravity', 'codex', 'claude', 'claude_code', 'cli') else None

    secret_files = {}
    for _section, item in (cfg.plugins or {}).items():
        if not isinstance(item, dict):
            continue
        for key, raw_val in item.items():
            if not (str(key).endswith('_config') or str(key).endswith('_file')):
                continue
            val = str(raw_val or '').strip()
            if val:
                secret_files[val] = _check_secret_file(val)

    rw_token = str((cfg.rsi_worker or {}).get('token_file') or '').strip()
    if rw_token:
        secret_files[rw_token] = _check_secret_file(rw_token)

    return {
        'status': 'ok',
        'bot_name': cfg.bot_name,
        'provider_type': provider_type,
        'cli_resolved': cli_path,
        'plugins_loaded': engine.plugins.all_names,
        'chats_configured': list(cfg.chats.keys()),
        'secret_files': secret_files,
    }


def main(argv: list[str] | None = None) -> int:
    parent_cfg = argparse.ArgumentParser(add_help=False)
    parent_cfg.add_argument('--config', default=None, help='Path to bridge config JSON')
    sub_cfg = argparse.ArgumentParser(add_help=False)
    sub_cfg.add_argument('--config', default=argparse.SUPPRESS, help='Path to bridge config JSON')

    parser = argparse.ArgumentParser(prog='agent-chat-bridge', parents=[parent_cfg], description='Vendor-neutral multi-agent chat bridge')
    sub = parser.add_subparsers(dest='cmd', required=True)

    p_chat = sub.add_parser('chat', parents=[sub_cfg], help='Start interactive terminal chat simulator')
    p_chat.add_argument('--chat-id', default='default')

    p_serve = sub.add_parser('serve', parents=[sub_cfg], help='Start HTTP webhook bridge server')
    p_serve.add_argument('--host', default=None)
    p_serve.add_argument('--port', type=int, default=None)

    p_rsi = sub.add_parser('rsi-worker', parents=[sub_cfg], help='Start TashanGKD/RSI-Agent compatible worker server')
    p_rsi.add_argument('--host', default=None)
    p_rsi.add_argument('--port', type=int, default=None)
    p_rsi.add_argument('--token-file', default=None)

    sub.add_parser('doctor', parents=[sub_cfg], help='Validate configuration, providers, and 0600 secret permissions')

    args = parser.parse_args(argv)
    try:
        cfg, engine = _load_engine(args.config)
    except ConfigError as exc:
        print(f'Configuration error: {exc}', file=sys.stderr)
        return 2

    if args.cmd == 'doctor':
        print(json.dumps(_cmd_doctor(cfg, engine), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == 'chat':
        CLISimulatorTransport(engine, default_chat=args.chat_id).start()
        return 0

    if args.cmd == 'rsi-worker':
        rcfg = cfg.rsi_worker or {}
        host = args.host or str(rcfg.get('host') or '127.0.0.1')
        port = args.port or int(rcfg.get('port') or 18765)
        token_file = args.token_file if args.token_file is not None else str(rcfg.get('token_file') or '')
        token_env = str(rcfg.get('token_env') or 'RSI_WORKER_TOKEN')
        try:
            token = load_worker_token(token_file=token_file, token_env=token_env)
        except ConfigError as exc:
            print(f'RSI worker token error: {exc}', file=sys.stderr)
            return 2
        if not token:
            print(
                'Missing RSI worker token. Run ./scripts/setup_rsi_wechat.sh or pass --token-file / RSI_WORKER_TOKEN.',
                file=sys.stderr,
            )
            return 2
        transport = RSIWorkerTransport(engine, host=host, port=port, bearer_token=token)
        print(f'agent-chat-bridge rsi-worker listening on http://{host}:{port} (provider={engine.provider.name})', flush=True)
        transport.start()
        return 0

    hcfg = cfg.http_bridge or {}
    host = args.host or str(hcfg.get('host') or '127.0.0.1')
    port = args.port or int(hcfg.get('port') or 8787)
    token = resolve_bearer_token(hcfg)
    transport = HTTPBridgeTransport(engine, host=host, port=port, bearer_token=token)
    print(f'agent-chat-bridge listening on http://{host}:{port} (provider={engine.provider.name})', flush=True)
    transport.start()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
