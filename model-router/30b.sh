
#!/usr/bin/env bash
set -euo pipefail
source "$(dirname -- "${BASH_SOURCE[0]}")/profile.sh"

model=/home/pull597/.cache/huggingface/hub/models--bartowski--Qwen_Qwen3-30B-A3B-Instruct-2507-GGUF/blobs/382b4f5a164d200f93790ee0e339fae12852896d23485cfb203ce868fea33a95

run_profile qwen3-30b-a3b "${1:-}" "$llama_server" \
    --model "$model" --alias qwen30b --host 127.0.0.1 --port 8080 \
    --ctx-size 16384 --parallel 1 \
    --n-gpu-layers 999 --n-cpu-moe 16 \
    --batch-size 2048 --ubatch-size 512 \
    --cache-type-k q8_0 --cache-type-v q8_0 \
    --flash-attn on --jinja
