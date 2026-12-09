
#!/usr/bin/env bash
set -euo pipefail
source "$(dirname -- "${BASH_SOURCE[0]}")/profile.sh"

model="$HOME/.cache/huggingface/hub/models--bartowski--Qwen_Qwen3.5-35B-A3B-GGUF/snapshots/3d2a22d4eb631b9c8fd2be94599dc2fd84b4a595/Qwen_Qwen3.5-35B-A3B-Q4_K_M.gguf"

run_profile qwen3.5-35b-a3b "${1:-}" "$llama_server" \
    --model "$model" --alias qwen35b --host 127.0.0.1 --port 8080 \
    --ctx-size 16384 --parallel 1 \
    --n-gpu-layers 999 --n-cpu-moe 16 \
    --batch-size 2048 --ubatch-size 512 \
    --cache-type-k q8_0 --cache-type-v q8_0 \
    --flash-attn on --jinja
