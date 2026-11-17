#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export HOME="$PROJECT_ROOT/.ollama-home"
export OLLAMA_MODELS="$PROJECT_ROOT/models/ollama"
export OLLAMA_HOST="127.0.0.1:11434"
export OLLAMA_LLM_LIBRARY="cpu"
export OLLAMA_NO_CLOUD="true"
export LLAMA_ARG_DEVICE="none"
export LLAMA_ARG_N_GPU_LAYERS="0"

exec "$PROJECT_ROOT/tools/ollama/ollama" serve
