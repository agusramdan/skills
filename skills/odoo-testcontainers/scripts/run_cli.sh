#!/usr/bin/env bash
set -euo pipefail

skill_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd -P)
docker_bin=${DOCKER:-docker}
runner_image=${ODOO_TESTCONTAINERS_RUNNER_IMAGE:-odoo-testcontainers/runner:0.1.0}

if (($# < 1)); then
    printf 'Usage: %s <runner-script.py> [arguments...]\n' "$0" >&2
    exit 2
fi
runner_script=$1
shift
case "$runner_script" in
    run_test.py|doctor.py|list_sessions.py) ;;
    *) printf 'Unsupported runner script: %s\n' "$runner_script" >&2; exit 2 ;;
esac

if ! command -v "$docker_bin" >/dev/null 2>&1; then
    printf '%s\n' 'Docker CLI is required. Python is provided by the runner container.' >&2
    exit 127
fi
if ! "$docker_bin" image inspect "$runner_image" >/dev/null 2>&1; then
    sh "$skill_dir/scripts/bootstrap.sh"
fi

host_cwd=$(pwd -P)
arguments=("$@")
repo_arg=
config_arg=
for ((index = 0; index < ${#arguments[@]}; index++)); do
    argument=${arguments[index]}
    case "$argument" in
        --repo)
            index=$((index + 1))
            repo_arg=${arguments[index]:-}
            ;;
        --repo=*) repo_arg=${argument#--repo=} ;;
        --config)
            index=$((index + 1))
            config_arg=${arguments[index]:-}
            ;;
        --config=*) config_arg=${argument#--config=} ;;
    esac
done

repo_dir=
if [[ -n "$repo_arg" ]]; then
    if [[ "$repo_arg" = /* ]]; then
        repo_dir=$(CDPATH= cd -- "$repo_arg" 2>/dev/null && pwd -P) || {
            printf 'Repository directory does not exist: %s\n' "$repo_arg" >&2
            exit 2
        }
    else
        repo_dir=$(CDPATH= cd -- "$host_cwd/$repo_arg" 2>/dev/null && pwd -P) || {
            printf 'Repository directory does not exist: %s\n' "$repo_arg" >&2
            exit 2
        }
    fi
    [[ "$repo_dir" != / ]] || { printf '%s\n' 'The repository root cannot be /.' >&2; exit 2; }
fi

declare -A mount_modes=()
add_mount() {
    local candidate=$1 mode=$2 resolved existing
    [[ -e "$candidate" ]] || return 0
    resolved=$(realpath -e -- "$candidate") || return 0
    if [[ ! -d "$resolved" ]]; then resolved=$(dirname -- "$resolved"); fi
    [[ "$resolved" != / ]] || return 0
    existing=${mount_modes["$resolved"]:-}
    if [[ "$existing" == rw || ( "$existing" == ro && "$mode" == ro ) ]]; then return 0; fi
    mount_modes["$resolved"]=$mode
}

resolve_from_cwd() {
    local candidate=$1
    if [[ "$candidate" = /* ]]; then realpath -m -- "$candidate"; else realpath -m -- "$host_cwd/$candidate"; fi
}
if [[ -n "$repo_dir" ]]; then
    for ((index = 0; index < ${#arguments[@]}; index++)); do
        case "${arguments[index]}" in
            --repo)
                index=$((index + 1))
                arguments[index]=$repo_dir
                ;;
            --repo=*) arguments[index]="--repo=$repo_dir" ;;
        esac
    done
fi
if [[ -n "$repo_dir" ]]; then
    [[ "$host_cwd" == / ]] || add_mount "$host_cwd" ro
    add_mount "$repo_dir" rw
fi

for ((index = 0; index < ${#arguments[@]}; index++)); do
    argument=${arguments[index]}
    case "$argument" in
        --dockerfile|--selenium-dockerfile|--build-context)
            index=$((index + 1))
            value=${arguments[index]:-}
            if [[ -n "$value" ]]; then
                value=$(resolve_from_cwd "$value")
                arguments[index]=$value
                add_mount "$value" ro
            fi
            ;;
        --baseline-dir)
            index=$((index + 1))
            value=${arguments[index]:-}
            if [[ -n "$value" ]]; then
                value=$(resolve_from_cwd "$value")
                arguments[index]=$value
                add_mount "$(dirname -- "$value")" ro
            fi
            ;;
        --dockerfile=*|--selenium-dockerfile=*|--build-context=*)
            value=${argument#*=}
            if [[ -n "$value" ]]; then
                value=$(resolve_from_cwd "$value")
                arguments[index]="${argument%%=*}=$value"
                add_mount "$value" ro
            fi
            ;;
        --baseline-dir=*)
            value=${argument#*=}
            if [[ -n "$value" ]]; then
                value=$(resolve_from_cwd "$value")
                arguments[index]="--baseline-dir=$value"
                add_mount "$(dirname -- "$value")" ro
            fi
            ;;
        --config)
            index=$((index + 1))
            value=${arguments[index]:-}
            if [[ -n "$value" ]]; then
                value=$(resolve_from_cwd "$value")
                arguments[index]=$value
                config_arg=$value
                add_mount "$value" ro
            fi
            ;;
        --config=*)
            value=${argument#--config=}
            if [[ -n "$value" ]]; then
                value=$(resolve_from_cwd "$value")
                arguments[index]="--config=$value"
                config_arg=$value
                add_mount "$value" ro
            fi
            ;;
    esac
done

config_path=
if [[ -n "$config_arg" ]]; then
    config_path=$(resolve_from_cwd "$config_arg")
elif [[ -n "$repo_dir" ]]; then
    config_path=$repo_dir/.odoo-testcontainers.yaml
fi

if [[ -n "$repo_dir" && -f "$config_path" ]]; then
    while IFS= read -r configured_path; do
        [[ -n "$configured_path" ]] || continue
        if [[ "$configured_path" = /* ]]; then
            addon_path=$configured_path
        else
            addon_path=$repo_dir/$configured_path
        fi
        add_mount "$addon_path" ro
    done < <(awk '
        function trim(value) {
            sub(/^[[:space:]]+/, "", value)
            sub(/[[:space:]]+$/, "", value)
            return value
        }
        function emit(value) {
            value = trim(value)
            sub(/[[:space:]]+#.*/, "", value)
            value = trim(value)
            if (value ~ /^".*"$/ || value ~ /^\047.*\047$/) value = substr(value, 2, length(value) - 2)
            if (value != "") print value
        }
        /^odoo:[[:space:]]*($|#)/ { in_odoo = 1; in_paths = 0; next }
        /^[^[:space:]#]/ { in_odoo = 0; in_paths = 0 }
        in_odoo && /^[[:space:]]+addons_paths:[[:space:]]*$/ { in_paths = 1; next }
        in_odoo && /^[[:space:]]+addons_paths:[[:space:]]*\[/ {
            value = $0
            sub(/^[^\[]*\[/, "", value)
            sub(/\].*$/, "", value)
            count = split(value, entries, ",")
            for (i = 1; i <= count; i++) emit(entries[i])
            in_paths = 0
            next
        }
        in_paths {
            if ($0 ~ /^[[:space:]]*($|#)/) next
            if ($0 ~ /^[[:space:]]+-[[:space:]]*/) {
                value = $0
                sub(/^[[:space:]]+-[[:space:]]*/, "", value)
                emit(value)
                next
            }
            in_paths = 0
        }
    ' "$config_path")
fi

docker_config_dir=${DOCKER_CONFIG:-${HOME:-}/.docker}
if [[ "$docker_config_dir" != /* ]]; then docker_config_dir=$(resolve_from_cwd "$docker_config_dir"); fi
if [[ -d "$docker_config_dir" ]]; then add_mount "$docker_config_dir" ro; fi
docker_cert_path=${DOCKER_CERT_PATH:-}
if [[ -n "$docker_cert_path" ]]; then
    docker_cert_path=$(resolve_from_cwd "$docker_cert_path")
    if [[ -d "$docker_cert_path" ]]; then add_mount "$docker_cert_path" ro; fi
fi

context=${DOCKER_CONTEXT:-}
if [[ -z "${DOCKER_HOST:-}" ]]; then
    context=${context:-$($docker_bin context show)}
    docker_host=$($docker_bin context inspect "$context" --format '{{ (index .Endpoints "docker").Host }}')
else
    docker_host=$DOCKER_HOST
fi
if [[ "$docker_host" == unix://* ]]; then
    socket_path=${docker_host#unix://}
    [[ -S "$socket_path" ]] || { printf 'Docker socket is unavailable: %s\n' "$socket_path" >&2; exit 2; }
else
    printf 'This launcher requires a local Unix-socket Docker endpoint; current endpoint is %s\n' "$docker_host" >&2
    exit 2
fi

declare -a mount_specs=()
for mount_path in "${!mount_modes[@]}"; do
    depth=$(awk -F/ '{ print NF }' <<<"$mount_path")
    printf -v sort_key '%06d\t%s\t%s' "$depth" "$mount_path" "${mount_modes[$mount_path]}"
    mount_specs+=("$sort_key")
done
if ((${#mount_specs[@]})); then
    mapfile -t mount_specs < <(printf '%s\n' "${mount_specs[@]}" | sort -n -k1,1 -k2,2)
fi

declare -a docker_args=(run --rm --init --interactive --user "$(id -u):$(id -g)" --env HOME=/tmp
    --env DOCKER_HOST=unix:///var/run/docker.sock --env "DOCKER_CONFIG=$docker_config_dir")
if [[ -t 1 ]]; then docker_args+=(--tty); fi
socket_gid=$(stat -c '%g' "$socket_path")
docker_args+=(--group-add "$socket_gid"
    --env "TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE=$socket_path"
    --mount "type=bind,source=$socket_path,target=/var/run/docker.sock")
for variable in DOCKER_TLS_VERIFY DOCKER_CERT_PATH; do
    if [[ "$variable" == DOCKER_CERT_PATH && -n "$docker_cert_path" ]]; then
        docker_args+=(--env "DOCKER_CERT_PATH=$docker_cert_path")
    elif [[ "$variable" == DOCKER_TLS_VERIFY && -n "${DOCKER_TLS_VERIFY:-}" ]]; then
        docker_args+=(--env "DOCKER_TLS_VERIFY=$DOCKER_TLS_VERIFY")
    fi
done

declare -a mounted_paths=() mounted_modes=()
for entry in "${mount_specs[@]}"; do
    IFS=$'\t' read -r _depth mount_path mount_mode <<<"$entry"
    covered=0
    for ((parent_index = 0; parent_index < ${#mounted_paths[@]}; parent_index++)); do
        parent=${mounted_paths[parent_index]}
        parent_mode=${mounted_modes[parent_index]}
        if [[ "$mount_path" == "$parent" || "$mount_path" == "$parent/"* ]]; then
            if [[ "$parent_mode" == rw || "$mount_mode" == ro ]]; then covered=1; break; fi
        fi
    done
    ((covered == 0)) || continue
    mounted_paths+=("$mount_path")
    mounted_modes+=("$mount_mode")
    mount_spec="type=bind,source=$mount_path,target=$mount_path"
    [[ "$mount_mode" == ro ]] && mount_spec+=",readonly"
    docker_args+=(--mount "$mount_spec")
done
if [[ -n "$repo_dir" && "$host_cwd" != / ]]; then docker_args+=(--workdir "$host_cwd"); fi
docker_args+=("$runner_image" "/opt/odoo-testcontainers/scripts/$runner_script" "${arguments[@]}")
exec "$docker_bin" "${docker_args[@]}"
