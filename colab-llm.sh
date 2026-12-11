#!/usr/bin/env bash
set -euo pipefail

export PATH="$HOME/.local/bin:$PATH"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REMOTE_DEPLOY="${SCRIPT_DIR}/remote/deploy_model.py"

SESSION="${COLAB_SESSION:-colab-llm}"
GPU="${COLAB_GPU:-L4}"
QUANT="${LLM_QUANT:-auto}"
CTX_SIZE="${LLM_CTX:-auto}"
N_CPU_MOE="${LLM_N_CPU_MOE:-auto}"
THINKING="${LLM_THINKING:-off}"
PORT="${LLM_PORT:-18080}"
HF_REPO="${LLM_HF_REPO:-unsloth/Qwen4-35B-A3B-GGUF}"
ENABLE_VISION="${LLM_VISION:-0}"
API_KEY="${LLM_API_KEY:-}"

usage() {
  cat <<'EOF'
Usage: ./colab-llm.sh <command> [options]

Commands:
  auth                Authorize google-colab-cli via OAuth2 & show compute unit balance
  up [options]        Create/reuse Colab GPU session & deploy GGUF LLM via llama-server
  tunnel [options]    Open WebSocket-over-SSH port forward (0.0.0.0:<port> -> Colab 127.0.0.1:<port>)
  chat "<prompt>"     Send a quick test chat completion (uses local tunnel if open, else remote curl)
  logs                Show remote GPU status and tail llama-server.log
  status              List active Colab sessions and compute unit usage
  down                Stop and release the Colab GPU session (stops billing immediately)

Options:
  -s, --session NAME  Colab session name (default: colab-llm)
  --gpu TYPE          GPU accelerator: L4 | G4 | A100 | T4 | H100 (default: L4)
  --quant NAME        GGUF quant: auto | UD-IQ4_XS | UD-Q4_K_XL | UD-Q5_K_XL | UD-Q8_K_XL | ...
  --ctx N             Context window size (default: auto)
  --ncmoe N           MoE layers kept on CPU (default: auto)
  --thinking on|off   Enable or disable thinking mode (default: off)
  --vision            Also download mmproj for vision inputs
  --port N            Local/remote API port (default: 18080; avoid Colab internal 8080)
  --repo ID           Hugging Face GGUF repo ID (default: unsloth/Qwen4-35B-A3B-GGUF)
  --api-key KEY       Optional bearer API key for llama-server
EOF
}

require_colab() {
  if ! command -v colab >/dev/null 2>&1; then
    echo "Error: 'colab' CLI not found. Install via: uv tool install google-colab-cli --with 'jupyter-kernel-client<1.0' --with keyrings.alt" >&2
    exit 1
  fi
}

ensure_ssh_key() {
  mkdir -p "$HOME/.ssh" && chmod 700 "$HOME/.ssh"
  if [[ ! -f "$HOME/.ssh/id_ed25519" ]]; then
    ssh-keygen -t ed25519 -N "" -f "$HOME/.ssh/id_ed25519" -C "colab-llm-cli" >/dev/null
    echo "[colab-llm] Generated ~/.ssh/id_ed25519"
  fi
}

CMD="${1:-help}"
shift || true

POSITIONAL=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    -s|--session) SESSION="$2"; shift 2 ;;
    --gpu) GPU="$2"; shift 2 ;;
    --quant) QUANT="$2"; shift 2 ;;
    --ctx) CTX_SIZE="$2"; shift 2 ;;
    --ncmoe) N_CPU_MOE="$2"; shift 2 ;;
    --thinking) THINKING="$2"; shift 2 ;;
    --vision) ENABLE_VISION="1"; shift ;;
    --port) PORT="$2"; shift 2 ;;
    --repo) HF_REPO="$2"; shift 2 ;;
    --api-key) API_KEY="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) POSITIONAL+=("$1"); shift ;;
  esac
done

case "$CMD" in
  help|-h|--help)
    usage
    ;;

  auth)
    require_colab
    ensure_ssh_key
    echo "[colab-llm] Checking/initiating Colab OAuth2 login..."
    colab usage
    ;;

  status)
    require_colab
    echo "=== Active Sessions ==="
    colab sessions || true
    echo "=== Compute Units ==="
    colab usage || true
    ;;

  up)
    require_colab
    ensure_ssh_key
    if colab sessions 2>/dev/null | grep -qw "$SESSION"; then
      echo "[colab-llm] Reusing active session '$SESSION'..."
    else
      echo "[colab-llm] Provisioning Colab GPU runtime (session=$SESSION, gpu=$GPU)..."
      colab new -s "$SESSION" --gpu "$GPU"
    fi

    echo "[colab-llm] Running remote deployment script on '$SESSION'..."
    ENV_ARGS=(
      --env "HF_REPO=${HF_REPO}"
      --env "QUANT=${QUANT}"
      --env "CTX_SIZE=${CTX_SIZE}"
      --env "N_CPU_MOE=${N_CPU_MOE}"
      --env "THINKING=${THINKING}"
      --env "ENABLE_VISION=${ENABLE_VISION}"
      --env "PORT=${PORT}"
    )
    if [[ -n "$API_KEY" ]]; then
      ENV_ARGS+=(--env "API_KEY=${API_KEY}")
    fi
    if [[ -n "${HF_TOKEN:-}" ]]; then
      ENV_ARGS+=(--env "HF_TOKEN=${HF_TOKEN}")
    fi

    colab exec -s "$SESSION" --timeout 0 "${ENV_ARGS[@]}" -f "$REMOTE_DEPLOY"
    echo ""
    echo "[colab-llm] Deployment finished! Start local OpenAI-compatible API tunnel with:"
    echo "  ./colab-llm.sh tunnel -s ${SESSION} --port ${PORT}"
    ;;

  tunnel)
    require_colab
    ensure_ssh_key
    echo "[colab-llm] Opening SSH tunnel: http://127.0.0.1:${PORT}/v1 -> Colab(${SESSION}):127.0.0.1:${PORT}"
    echo "[colab-llm] Press Ctrl+C to close tunnel (Colab VM stays alive until you run 'down')."
    exec ssh -N \
      -L "0.0.0.0:${PORT}:127.0.0.1:${PORT}" \
      -i "$HOME/.ssh/id_ed25519" \
      -o "ProxyCommand=colab ssh --proxy-mode --force -s ${SESSION}" \
      -o StrictHostKeyChecking=no \
      -o UserKnownHostsFile=/dev/null \
      -o ServerAliveInterval=30 \
      -o ServerAliveCountMax=3 \
      root@colab-runtime
    ;;

  chat)
    PROMPT="${POSITIONAL[*]:-Hello, please confirm the inference server is online.}"
    PAYLOAD="$(python3 -c 'import json,sys; print(json.dumps({"model":"local-model","messages":[{"role":"user","content":sys.argv[1]}],"max_tokens":512}))' "$PROMPT")"
    AUTH_HEADER=()
    if [[ -n "$API_KEY" ]]; then
      AUTH_HEADER=(-H "Authorization: Bearer ${API_KEY}")
    fi

    if curl -sf "http://127.0.0.1:${PORT}/health" >/dev/null 2>&1; then
      curl -sS "http://127.0.0.1:${PORT}/v1/chat/completions" \
        -H "Content-Type: application/json" "${AUTH_HEADER[@]}" \
        -d "$PAYLOAD" | python3 -c 'import sys,json; d=json.load(sys.stdin); print(d["choices"][0]["message"]["content"])'
    else
      require_colab
      ensure_ssh_key
      echo "[colab-llm] Local tunnel not open; querying remote Colab session '$SESSION' directly..." >&2
      colab ssh -s "$SESSION" -- bash -lc "curl -sS http://127.0.0.1:${PORT}/v1/chat/completions -H 'Content-Type: application/json' -d $(printf '%q' "$PAYLOAD")" \
        | python3 -c 'import sys,json; d=json.load(sys.stdin); print(d["choices"][0]["message"]["content"])'
    fi
    ;;

  logs)
    require_colab
    ensure_ssh_key
    colab ssh -s "$SESSION" -- bash -lc "nvidia-smi; echo '=== llama-server.log (last 60 lines) ==='; tail -n 60 /content/llama-server.log 2>/dev/null || echo 'No log yet'"
    ;;

  down)
    require_colab
    echo "[colab-llm] Stopping and releasing Colab session '$SESSION'..."
    colab stop -s "$SESSION"
    ;;

  *)
    echo "Unknown command: $CMD" >&2
    usage
    exit 1
    ;;
esac
