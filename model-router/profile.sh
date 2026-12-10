#!/usr/bin/env bash

profile_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
llama_server=${LLAMA_SERVER:-"$profile_dir/../../llama.cpp/build/bin/llama-server"}

run_profile() {
    local route=$1 mode=$2 flag value
    shift 2
    case $mode in
        '') exec "$@" ;;
        --emit-preset) shift ;; # Skip the executable and translate its arguments.
        *) printf 'Неизвестный режим запуска: %s\n' "$mode" >&2; return 2 ;;
    esac

    printf '[%s]\n' "$route"
    while (($#)); do
        flag=$1
        shift
        if [[ $flag != --?* ]]; then
            printf 'Для пресета указывайте параметры в полной форме: %s\n' "$flag" >&2
            return 2
        fi
        value=true
        if (($#)) && [[ $1 != --* ]]; then
            value=$1
            shift
        fi
        case $flag in
            --alias|--host|--port) ;; # The router assigns these for its child process.
            *) printf '%s = %s\n' "${flag#--}" "$value" ;;
        esac
    done
}
