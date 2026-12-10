#!/usr/bin/env bash
set -euo pipefail

source "$(dirname -- "${BASH_SOURCE[0]}")/profile.sh"
preset=$(mktemp)
trap 'rm -f -- "$preset"' EXIT

printf '[*]\nparallel = 1\n\n' > "$preset"
for profile in "$profile_dir/14b.sh" "$profile_dir/30b.sh" "$profile_dir/35b.sh"; do
    bash "$profile" --emit-preset >> "$preset"
    printf '\n' >> "$preset"
done

"$llama_server" --host 127.0.0.1 --port "${LLAMA_ROUTER_PORT:-8080}" \
    --models-preset "$preset" --models-max 1
