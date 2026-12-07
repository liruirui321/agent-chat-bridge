#!/bin/sh
set -eu

REPO_ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
RSI_DIR="$REPO_ROOT/vendor/RSI-Agent"
PRIVATE_DIR="$REPO_ROOT/private"
WORKER_PORT="18765"
TUNNEL_PORT="18766"
SKIP_CLONE=0

usage() {
    cat <<'EOF'
Usage: ./scripts/setup_rsi_wechat.sh [options]

Options:
  --dir <path>          Directory to clone TashanGKD/RSI-Agent (default: ./vendor/RSI-Agent)
  --private-dir <path>  Directory for 0600 tokens, state, and rsi-backend.json (default: ./private)
  --worker-port <port>  Local agent-chat-bridge rsi-worker port (default: 18765)
  --tunnel-port <port>  Loopback endpoint port written into rsi-backend.json (default: 18766)
  --skip-clone          Skip cloning upstream TashanGKD/RSI-Agent
  -h, --help            Show this help message
EOF
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --dir)
            RSI_DIR="$2"
            shift 2
            ;;
        --private-dir)
            PRIVATE_DIR="$2"
            shift 2
            ;;
        --worker-port)
            WORKER_PORT="$2"
            shift 2
            ;;
        --tunnel-port)
            TUNNEL_PORT="$2"
            shift 2
            ;;
        --skip-clone)
            SKIP_CLONE=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "Unknown option: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
done

case "$WORKER_PORT$TUNNEL_PORT" in
    *[!0-9]*|"")
        echo "Ports must be numeric." >&2
        exit 2
        ;;
esac

if [ "$SKIP_CLONE" -eq 0 ]; then
    if [ -d "$RSI_DIR/.git" ] || [ -d "$RSI_DIR" ]; then
        echo "[1/5] Upstream RSI-Agent directory already exists: $RSI_DIR (skipping clone)"
    else
        echo "[1/5] Cloning TashanGKD/RSI-Agent -> $RSI_DIR"
        mkdir -p "$(dirname -- "$RSI_DIR")"
        git clone --depth 1 https://github.com/TashanGKD/RSI-Agent.git "$RSI_DIR"
    fi
else
    echo "[1/5] Skipping upstream clone (--skip-clone)"
fi

echo "[2/5] Preparing private directories ($PRIVATE_DIR, chmod 700)"
umask 077
mkdir -p "$PRIVATE_DIR" "$PRIVATE_DIR/rsi-state" "$PRIVATE_DIR/rsi-state/inputs"
chmod 700 "$PRIVATE_DIR" "$PRIVATE_DIR/rsi-state" "$PRIVATE_DIR/rsi-state/inputs"
PRIVATE_ABS="$(CDPATH= cd -- "$PRIVATE_DIR" && pwd)"

TOKEN_FILE="$PRIVATE_ABS/rsi-token.txt"
if [ ! -f "$TOKEN_FILE" ]; then
    echo "[3/5] Generating 64-hex Bearer token -> $TOKEN_FILE (0600)"
    python3 -c 'import secrets; print(secrets.token_hex(32))' > "$TOKEN_FILE"
    chmod 600 "$TOKEN_FILE"
else
    chmod 600 "$TOKEN_FILE"
    echo "[3/5] Reusing existing token file -> $TOKEN_FILE (0600)"
fi

PREFS_FILE="$PRIVATE_ABS/preferences.txt"
if [ ! -f "$PREFS_FILE" ]; then
    cat > "$PREFS_FILE" <<'EOF'
你正在微信聊天窗口里以简洁、自然、纯文本口语回复。
不要输出 Markdown 标题、加粗符号或多余反引号；不确定的事实不编造。
EOF
    chmod 600 "$PREFS_FILE"
fi

BACKEND_JSON="$PRIVATE_ABS/rsi-backend.json"
echo "[4/5] Writing RSI-Agent local-codex compatible config -> $BACKEND_JSON (0600)"
python3 - "$BACKEND_JSON" "$TUNNEL_PORT" "$TOKEN_FILE" "$PRIVATE_ABS/rsi-state" "$PREFS_FILE" <<'PY'
import json
import sys
from pathlib import Path

out_path = Path(sys.argv[1])
tunnel_port = int(sys.argv[2])
token_file, state_dir, prefs_file = sys.argv[3], sys.argv[4], sys.argv[5]
payload = {
    'backend': 'local-codex',
    'endpoint': f'http://127.0.0.1:{tunnel_port}',
    'token_file': token_file,
    'state': state_dir,
    'model': 'agent-chat-bridge',
    'preferences_file': prefs_file,
    'engineering': False,
}
out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
PY
chmod 600 "$BACKEND_JSON"

if [ ! -f "$REPO_ROOT/config.json" ] && [ -f "$REPO_ROOT/config.example.json" ]; then
    echo "[5/5] Creating starter config.json from config.example.json"
    cp "$REPO_ROOT/config.example.json" "$REPO_ROOT/config.json"
else
    echo "[5/5] Keeping existing config.json"
fi

cat <<EOF

Bootstrap complete! Next steps:
  1. Edit config.json to select your AI backend (agy / codex / claude / openai_compat).
  2. Start and log into WeChat in RSI-Agent (see docs/RSI_WECHAT_QUICKSTART.md).
     Point RSI-Agent's owner/group "model" field to:
       $BACKEND_JSON
     (If WeChat runs inside Docker/WSL, copy rsi-token.txt, preferences.txt, and rsi-backend.json
      with chmod 600 paths adjusted inside the container/WSL, then open an SSH loopback tunnel:
        ssh -fN -R 127.0.0.1:$TUNNEL_PORT:127.0.0.1:$WORKER_PORT <user>@<wechat-linux-host>
      Or if running on the same Linux host, set --port $TUNNEL_PORT when starting rsi-worker.)
  3. Start agent-chat-bridge worker:
       python3 -m agent_chat_bridge rsi-worker --config config.json --token-file "$TOKEN_FILE" --port $WORKER_PORT
EOF
