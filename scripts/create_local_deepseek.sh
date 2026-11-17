#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export HOME="$PROJECT_ROOT/.ollama-home"
export OLLAMA_MODELS="$PROJECT_ROOT/models/ollama"
export OLLAMA_HOST="127.0.0.1:11434"

MODELFILE="$PROJECT_ROOT/models/deepseek-r1-1.5b/Modelfile"
GGUF="$PROJECT_ROOT/models/deepseek-r1-1.5b/DeepSeek-R1-Distill-Qwen-1.5B-Q4_K_M.gguf"

if [[ ! -f "$GGUF" ]]; then
  echo "Missing GGUF: $GGUF" >&2
  exit 1
fi

"$PROJECT_ROOT/tools/ollama/ollama" create deepseek-r1:1.5b-local -f "$MODELFILE"
