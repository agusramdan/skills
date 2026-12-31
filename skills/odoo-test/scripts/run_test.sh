#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: run_test.sh --module NAME [options]

Options:
  --repo DIR                 Repository/worktree root (default: .)
  --module NAME              Addon to install and test (required)
  --copy-addon NAME          Additional local addon to copy; repeatable
  --addons-path DIR          Addon root to search; repeatable (default: repo root)
  --odoo-version VERSION     Odoo major version 13 through 20 (default: 20)
  --postgres-version VERSION PostgreSQL image version (default: Odoo major version minus 2)
  --test-tags SELECTOR       Odoo test selector (default: */<module>)
  -h, --help                 Show this help

Uses the Docker CLI directly. The selected Odoo and PostgreSQL images must already exist locally.
EOF
}

fail() {
  printf 'odoo-test: %s\n' "$*" >&2
  exit 2
}

repo_input=.
module=
odoo_version=20
postgres_version=
test_tags=
addon_root_inputs=()
copy_addons=()

while (($#)); do
  case "$1" in
    --repo)
      [[ $# -ge 2 ]] || fail '--repo requires a directory'
      repo_input=$2
      shift 2
      ;;
    --module)
      [[ $# -ge 2 ]] || fail '--module requires a name'
      module=$2
      shift 2
      ;;
    --copy-addon)
      [[ $# -ge 2 ]] || fail '--copy-addon requires a name'
      copy_addons+=("$2")
      shift 2
      ;;
    --addons-path)
      [[ $# -ge 2 ]] || fail '--addons-path requires a directory'
      addon_root_inputs+=("$2")
      shift 2
      ;;
    --odoo-version)
      [[ $# -ge 2 ]] || fail '--odoo-version requires a version'
      odoo_version=$2
      shift 2
      ;;
    --postgres-version)
      [[ $# -ge 2 ]] || fail '--postgres-version requires a version'
      postgres_version=$2
      shift 2
      ;;
    --test-tags)
      [[ $# -ge 2 ]] || fail '--test-tags requires a selector'
      test_tags=$2
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *) fail "unknown option: $1" ;;
  esac
done

[[ -n "$module" ]] || fail '--module is required'
case "$odoo_version" in
  13|14|15|16|17|18|19|20) ;;
  *) fail 'Odoo version must be from 13 through 20' ;;
esac
if [[ -z "$postgres_version" ]]; then
  postgres_version=$((odoo_version - 2))
fi
case "$postgres_version" in
  10|11|12|13|14|15|16|17|18) ;;
  *) fail 'PostgreSQL version must be from 10 through 18' ;;
esac

[[ "$module" =~ ^[A-Za-z0-9_]+$ ]] || fail "invalid addon name: $module"
if ((${#copy_addons[@]})); then
  for addon_name in "${copy_addons[@]}"; do
    [[ "$addon_name" =~ ^[A-Za-z0-9_]+$ ]] || fail "invalid addon name: $addon_name"
  done
fi

if [[ "$repo_input" = /* ]]; then
  repo_candidate=$repo_input
else
  repo_candidate=$PWD/$repo_input
fi
repo_dir=$(CDPATH= cd -- "$repo_candidate" 2>/dev/null && pwd -P) || fail "repository directory does not exist: $repo_input"
[[ "$repo_dir" != / ]] || fail 'repository root cannot be /'
repo_name=${repo_dir##*/}
repo_slug=$(printf '%s' "$repo_name" | LC_ALL=C tr '[:upper:]' '[:lower:]' | sed -E 's/[^a-z0-9_.-]+/-/g; s/^[^a-z0-9]+//; s/[^a-z0-9]+$//')
repo_slug=${repo_slug:0:32}
[[ -n "$repo_slug" ]] || repo_slug=repo

addon_roots=("$repo_dir")
declare -A seen_roots=(["$repo_dir"]=1)
if ((${#addon_root_inputs[@]})); then
  for root_input in "${addon_root_inputs[@]}"; do
    if [[ "$root_input" = /* ]]; then
      root_candidate=$root_input
    else
      root_candidate=$repo_dir/$root_input
    fi
    root_dir=$(CDPATH= cd -- "$root_candidate" 2>/dev/null && pwd -P) || fail "addon root does not exist: $root_input"
    if [[ -z "${seen_roots[$root_dir]+present}" ]]; then
      addon_roots+=("$root_dir")
      seen_roots["$root_dir"]=1
    fi
  done
fi

module_names=("$module")
declare -A seen_modules=( ["$module"]=1 )
if ((${#copy_addons[@]})); then
  for addon_name in "${copy_addons[@]}"; do
    if [[ -z "${seen_modules[$addon_name]+present}" ]]; then
      module_names+=("$addon_name")
      seen_modules["$addon_name"]=1
    fi
  done
fi

addon_dirs=()
for addon_name in "${module_names[@]}"; do
  matches=()
  for root_dir in "${addon_roots[@]}"; do
    candidate=$root_dir/$addon_name
    if [[ -f "$candidate/__manifest__.py" ]]; then matches+=("$candidate"); fi
  done
  if ((${#matches[@]} == 0)); then
    fail "addon '$addon_name' was not found under: ${addon_roots[*]}"
  elif ((${#matches[@]} > 1)); then
    fail "addon '$addon_name' appears in more than one addon root"
  fi
  addon_dirs+=("${matches[0]}")
done

if [[ -z "$test_tags" ]]; then test_tags="*/$module"; fi
run_id="$$-$RANDOM"
resource_prefix="${repo_slug}-${run_id}"
network_name="${resource_prefix}-internal"
postgres_name="${resource_prefix}-postgres"
odoo_name="${resource_prefix}-odoo"
database_slug=${repo_slug//-/_}
database_slug=${database_slug//./_}
database_name="${database_slug}_test_${run_id//-/_}"

command -v docker >/dev/null 2>&1 || fail 'Docker CLI was not found'
docker info >/dev/null 2>&1 || fail 'cannot connect to the Docker daemon'
for image in "odoo:$odoo_version.0" "postgres:$postgres_version"; do
  docker image inspect "$image" >/dev/null 2>&1 || fail "required local image is missing: $image; run 'docker pull $image' before testing"
done

network_created=0
postgres_created=0
odoo_created=0
odoo_output_file=
cleanup() {
  exit_status=$?
  trap - EXIT INT TERM
  cleanup_failed=0
  if ((odoo_created || postgres_created || network_created)); then
    if ! docker info >/dev/null 2>&1; then
      printf 'Cleanup: FAILED (Docker daemon is unavailable)\n' >&2
      cleanup_failed=1
    else
      if ((odoo_created)) && docker container inspect "$odoo_name" >/dev/null 2>&1; then
        if ! docker container rm -f "$odoo_name" >/dev/null 2>&1; then
          printf 'Cleanup: could not remove Odoo container %s\n' "$odoo_name" >&2
          cleanup_failed=1
        fi
      fi
      if ((postgres_created)) && docker container inspect "$postgres_name" >/dev/null 2>&1; then
        if ! docker container rm -f "$postgres_name" >/dev/null 2>&1; then
          printf 'Cleanup: could not remove PostgreSQL container %s\n' "$postgres_name" >&2
          cleanup_failed=1
        fi
      fi
      if ((network_created)) && docker network inspect "$network_name" >/dev/null 2>&1; then
        if ! docker network rm "$network_name" >/dev/null 2>&1; then
          printf 'Cleanup: could not remove network %s\n' "$network_name" >&2
          cleanup_failed=1
        fi
      fi
    fi
  fi
  if ((cleanup_failed)); then
    ((exit_status != 0)) || exit_status=1
  else
    printf 'Cleanup: complete (containers and network removed)\n'
  fi
  if [[ -n "$odoo_output_file" ]]; then
    rm -f -- "$odoo_output_file"
  fi
  exit "$exit_status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

printf 'Repository: %s\n' "$repo_dir"
printf 'Docker resources: %s-*\n' "$resource_prefix"
printf 'Database: %s\n' "$database_name"
printf 'Images: odoo:%s.0, postgres:%s\n' "$odoo_version" "$postgres_version"

docker network create --internal \
  --label "odoo-test.repository=$repo_slug" \
  --label "odoo-test.run=$run_id" \
  "$network_name"
network_created=1

docker run --pull=never -d --rm \
  --network "$network_name" --network-alias db --name "$postgres_name" \
  --label "odoo-test.repository=$repo_slug" --label "odoo-test.run=$run_id" \
  -e POSTGRES_USER=odoo -e POSTGRES_PASSWORD=odoo -e POSTGRES_DB=postgres \
  "postgres:$postgres_version"
postgres_created=1

docker run --pull=never -d --rm \
  --network "$network_name" --name "$odoo_name" \
  --label "odoo-test.repository=$repo_slug" --label "odoo-test.run=$run_id" \
  --entrypoint sleep "odoo:$odoo_version.0" infinity
odoo_created=1

for addon_dir in "${addon_dirs[@]}"; do
  docker cp "$addon_dir" "$odoo_name:/mnt/extra-addons/"
done

attempt=0
until docker exec "$postgres_name" pg_isready -U odoo >/dev/null 2>&1; do
  attempt=$((attempt + 1))
  if ((attempt >= 30)); then
    printf 'PostgreSQL did not become ready after 30 seconds.\n' >&2
    exit 1
  fi
  sleep 1
done

odoo_output_file=$(mktemp)
if docker exec "$odoo_name" odoo \
  --db_host=db --db_user=odoo --db_password=odoo \
  --addons-path=/mnt/extra-addons,/usr/lib/python3/dist-packages/odoo/addons \
  -d "$database_name" --without-demo --stop-after-init \
  -i "$module" --test-tags "$test_tags" --log-level=test 2>&1 | tee "$odoo_output_file"; then
  :
else
  odoo_exit_status=$?
  exit "$odoo_exit_status"
fi

module_state=$(docker exec "$postgres_name" psql -U odoo -d "$database_name" \
  -Atq -c "SELECT state FROM ir_module_module WHERE name = '$module'")
if [[ "$module_state" != installed ]]; then
  fail "Odoo did not install addon '$module' (state: ${module_state:-not found})"
fi

odoo_test_count=$(awk '
  /odoo[.]tests[.]result:/ {
    for (field = 1; field <= NF; field++) {
      if ($field == "of" && $(field + 2) == "tests") test_count = $(field + 1)
    }
  }
  END { if (test_count != "") print test_count }
' "$odoo_output_file")
if [[ -z "$odoo_test_count" ]]; then
  fail 'could not verify that Odoo ran tests; no test summary was found'
fi
if [[ "$odoo_test_count" == 0 ]]; then
  fail "Odoo ran zero tests for selector '$test_tags'"
fi
printf 'Odoo tests executed: %s\n' "$odoo_test_count"
