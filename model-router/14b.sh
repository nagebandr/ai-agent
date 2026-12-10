#!/usr/bin/env bash
set -euo pipefail
source "$(dirname -- "${BASH_SOURCE[0]}")/profile.sh"

run_profile qwen3-14b-abliterated "${1:-}" "$llama_server" \
    --hf-repo RootMonsteR/Qwen3-14B-Abliterated-GGUF:Q5_K_M \
    --alias qwen14b --host 127.0.0.1 --port 8080 \
    --ctx-size 16384 --n-gpu-layers 999 \
    --cache-type-k q8_0 --cache-type-v q8_0 --flash-attn on --jinja
