#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export HOME="$PROJECT_ROOT/.ollama-home"
export OLLAMA_MODELS="$PROJECT_ROOT/models/ollama"
export OLLAMA_HOST="127.0.0.1:11434"

"$PROJECT_ROOT/tools/ollama/ollama" list
curl -fsS "$OLLAMA_HOST/api/version"
echo
