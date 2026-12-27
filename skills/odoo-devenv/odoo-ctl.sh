#!/bin/bash
# odoo-ctl.sh - lifecycle helper for Odoo worktree stacks in Paseo ADE
# Usage: odoo-ctl.sh setup <13|13.0|...|20|20.0>
#        odoo-ctl.sh start|stop|down|restart|status|init|reset|logs|dbname
#        odoo-ctl.sh install <modules>|upgrade <modules>|update-list
# Run from inside the target worktree; the script selects the caller's worktree.
# The database name is the normalized worktree name (matching the branch slug), e.g. odoo-community-00013.
set -e
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
HELPER="$SCRIPT_DIR/odoo-ctl.sh"
ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || {
  echo "ERROR: cannot find a Git worktree root from the current working directory" >&2
  exit 1
}
ROOT="$(cd "$ROOT" && pwd -P)"
cd "$ROOT"

host_project_path_for_root() {
  local mount_target mount_source host_root relative_path

  if command -v findmnt >/dev/null 2>&1; then
    mount_target="$(findmnt -T "$ROOT" -n -o TARGET 2>/dev/null || true)"
    mount_source="$(findmnt -T "$ROOT" -n -o SOURCE 2>/dev/null || true)"
    if [[ "$mount_source" =~ \[(.*)\]$ ]] && [ -n "$mount_target" ]; then
      host_root="${BASH_REMATCH[1]}"
      relative_path="${ROOT#"$mount_target"}"
      if [ "$relative_path" != "$ROOT" ]; then
        printf '%s%s\n' "${host_root%/}" "$relative_path"
        return
      fi
    fi
  fi

  printf '%s\n' "$ROOT"
}

port_is_listening() {
  local requested_port port_hex tcp_table
  requested_port="$1"
  printf -v port_hex '%04X' "$requested_port"

  for tcp_table in /proc/net/tcp /proc/net/tcp6; do
    if [ -r "$tcp_table" ] && awk -v port="$port_hex" '
      NR > 1 {
        split($2, endpoint, ":")
        if (toupper(endpoint[2]) == port && $4 == "0A") found = 1
      }
      END { exit !found }
    ' "$tcp_table" 2>/dev/null; then
      return 0
    fi
  done

  return 1
}

render_env_compose() {
  local template_file="$1" output_file="$2"
  local worktrees_root env_path key value address line candidate_http_port candidate_lp_port
  local stack_slug stack_name stack_alias stack_alias_candidate stack_suffix stack_hash
  local host_project_path quoted_host_path ip_octet candidate_ip
  local http_port lp_port network_addresses
  local -A used_ips=() used_ports=() used_stack_names=() used_aliases=()

  used_ips[172.18.0.52]=1
  used_ports[18169]=1
  used_ports[18172]=1
  used_stack_names[community-odoo-addons]=1
  used_aliases[community-odoo-addons]=1

  if [ -n "${PASEO_HOME:-}" ]; then
    worktrees_root="$PASEO_HOME/worktrees"
  else
    worktrees_root="$(dirname "$(dirname "$ROOT")")"
  fi

  if [ -d "$worktrees_root" ]; then
    while IFS= read -r env_path; do
      [ "$env_path" = "$ROOT/.env.compose" ] && continue
      while IFS='=' read -r key value; do
        value="${value%$'\r'}"
        case "$value" in
          \"*\") value="${value#\"}"; value="${value%\"}" ;;
          \'*\') value="${value#\'}"; value="${value%\'}" ;;
        esac
        case "$key" in
          STACK_NAME)
            if [ -n "$value" ] && [[ "$value" != REPLACE_WITH_* ]]; then used_stack_names["$value"]=1; fi
            ;;
          STACK_ALIAS)
            if [ -n "$value" ] && [[ "$value" != REPLACE_WITH_* ]]; then used_aliases["$value"]=1; fi
            ;;
          PASEO_IP)
            if [ -n "$value" ] && [[ "$value" != REPLACE_WITH_* ]]; then used_ips["$value"]=1; fi
            ;;
          ODOO_HTTP_PORT|ODOO_LP_PORT)
            if [ -n "$value" ] && [[ "$value" != REPLACE_WITH_* ]]; then used_ports["$value"]=1; fi
            ;;
        esac
      done < "$env_path"
    done < <(find "$worktrees_root" -mindepth 3 -maxdepth 3 -type f -name .env.compose -print 2>/dev/null)
  fi

  if command -v docker >/dev/null 2>&1 && network_addresses="$(docker network inspect --format '{{range .Containers}}{{println .IPv4Address}}{{end}}' paseo_default 2>/dev/null)"; then
    while IFS= read -r address; do
      address="${address%%/*}"
      if [ -n "$address" ]; then used_ips["$address"]=1; fi
    done <<< "$network_addresses"
  fi

  stack_slug="$(basename "$ROOT" | tr '[:upper:]' '[:lower:]' | sed -E 's/[^a-z0-9-]+/-/g; s/^[^a-z0-9]+//; s/-+$//')"
  [ -n "$stack_slug" ] || stack_slug=odoo-worktree
  stack_slug="${stack_slug:0:40}"
  stack_name="$stack_slug"
  stack_alias_candidate="odoo-${stack_name}"
  if [ -n "${used_stack_names[$stack_name]+present}" ] || [ -n "${used_aliases[$stack_alias_candidate]+present}" ]; then
    stack_suffix="$(basename "$(dirname "$ROOT")" | tr '[:upper:]' '[:lower:]' | sed -E 's/[^a-z0-9-]+/-/g; s/^[^a-z0-9]+//; s/-+$//')"
    [ -n "$stack_suffix" ] || stack_suffix=worktree
    stack_name="${stack_slug}-${stack_suffix:0:16}"
    stack_alias_candidate="odoo-${stack_name}"
  fi
  if [ -n "${used_stack_names[$stack_name]+present}" ] || [ -n "${used_aliases[$stack_alias_candidate]+present}" ]; then
    stack_hash="$(printf '%s' "$ROOT" | cksum | awk '{print $1}')"
    stack_name="${stack_slug}-${stack_hash}"
    stack_alias_candidate="odoo-${stack_name}"
  fi
  if [ -n "${used_stack_names[$stack_name]+present}" ] || [ -n "${used_aliases[$stack_alias_candidate]+present}" ]; then
    echo "ERROR: could not choose a unique Compose project name for this worktree." >&2
    return 1
  fi
  stack_alias="odoo-${stack_name}"

  candidate_ip=
  for ((ip_octet = 53; ip_octet <= 254; ip_octet++)); do
    address="172.18.0.$ip_octet"
    if [ -z "${used_ips[$address]+present}" ]; then
      candidate_ip="$address"
      break
    fi
  done
  if [ -z "$candidate_ip" ]; then
    echo "ERROR: no free PASEO_IP was found in 172.18.0.53–172.18.0.254." >&2
    return 1
  fi

  http_port=
  lp_port=
  for ((candidate_http_port = 18269; candidate_http_port <= 65000; candidate_http_port += 100)); do
    candidate_lp_port=$((candidate_http_port + 3))
    if [ -n "${used_ports[$candidate_http_port]+present}" ] || [ -n "${used_ports[$candidate_lp_port]+present}" ]; then
      continue
    fi
    if port_is_listening "$candidate_http_port" || port_is_listening "$candidate_lp_port"; then
      continue
    fi
    http_port="$candidate_http_port"
    lp_port="$candidate_lp_port"
    break
  done
  if [ -z "$http_port" ]; then
    echo "ERROR: no free Odoo HTTP/live-polling port pair was found." >&2
    return 1
  fi

  host_project_path="$(host_project_path_for_root)"
  quoted_host_path="${host_project_path//\\/\\\\}"
  quoted_host_path="${quoted_host_path//\"/\\\"}"

  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in
      STACK_NAME=*) printf 'STACK_NAME=%s\n' "$stack_name" ;;
      STACK_ALIAS=*) printf 'STACK_ALIAS=%s\n' "$stack_alias" ;;
      PASEO_IP=*) printf 'PASEO_IP=%s\n' "$candidate_ip" ;;
      ODOO_HTTP_PORT=*) printf 'ODOO_HTTP_PORT=%s\n' "$http_port" ;;
      ODOO_LP_PORT=*) printf 'ODOO_LP_PORT=%s\n' "$lp_port" ;;
      HOST_PROJECT_PATH=*) printf 'HOST_PROJECT_PATH="%s"\n' "$quoted_host_path" ;;
      *) printf '%s\n' "$line" ;;
    esac
  done < "$template_file" > "$output_file"

  if grep -q 'REPLACE_WITH_' "$output_file"; then
    echo "ERROR: generated .env.compose still contains placeholders." >&2
    return 1
  fi
}

setup_template() {
  local requested="$1" major template_dir file answer
  local -a files=(Dockerfile compose.yaml odoo.conf requirements.txt .env.compose)
  local -a existing=()

  case "$requested" in
    13|13.0) major=13 ;;
    14|14.0) major=14 ;;
    15|15.0) major=15 ;;
    16|16.0) major=16 ;;
    17|17.0) major=17 ;;
    18|18.0) major=18 ;;
    19|19.0) major=19 ;;
    20|20.0) major=20 ;;
    *)
      echo "ERROR: setup supports Odoo versions 13 through 20 (for example: 16 or 16.0)" >&2
      return 1
      ;;
  esac

  template_dir="$SCRIPT_DIR/templates/$major"
  for file in "${files[@]}"; do
    if [ ! -f "$template_dir/$file" ]; then
      echo "ERROR: template file is missing: $SCRIPT_DIR/templates/$major/$file" >&2
      return 1
    fi
  done

  for file in "${files[@]}"; do
    if [ -e "$ROOT/$file" ] || [ -L "$ROOT/$file" ]; then
      if [ ! -f "$ROOT/$file" ] || [ -L "$ROOT/$file" ]; then
        echo "ERROR: refusing to replace non-regular target: $file" >&2
        return 1
      fi
      existing+=("$file")
    fi
  done

  if [ "${#existing[@]}" -gt 0 ]; then
    echo "Files already present in the worktree root:"
    printf '  %s\n' "${existing[@]}"
    if [ ! -t 0 ]; then
      echo "No changes made: setup needs an interactive overwrite confirmation." >&2
      return 1
    fi
    if ! read -r -p 'Overwrite all? [y/N] ' answer; then
      echo "No changes made." >&2
      return 1
    fi
    case "$answer" in
      y|Y|yes|YES|Yes) ;;
      *)
        echo "No changes made."
        return 1
        ;;
    esac
  fi

  temp_dir="$(mktemp -d "$ROOT/.odoo-devenv-setup.XXXXXX")"
  trap 'rm -rf "$temp_dir"' EXIT
  for file in "${files[@]}"; do
    if [ "$file" != ".env.compose" ]; then
      cp "$template_dir/$file" "$temp_dir/$file"
    fi
  done
  render_env_compose "$template_dir/.env.compose" "$temp_dir/.env.compose"
  if [ ! -f "$temp_dir/.env.compose" ]; then
    echo "ERROR: setup did not generate .env.compose." >&2
    return 1
  fi
  chmod 600 "$temp_dir/.env.compose"
  for file in "${files[@]}"; do
    mv -f "$temp_dir/$file" "$ROOT/$file"
  done
  echo "Created Odoo $major scaffold in $ROOT with worktree-specific .env.compose values."
}

if [ "${1:-}" = "setup" ]; then
  if [ "$#" -ne 2 ]; then
    echo "Usage: $HELPER setup <13|13.0|...|20|20.0>" >&2
    exit 1
  fi
  setup_template "$2"
  exit $?
fi

if [ ! -f .env.compose ]; then
  echo "ERROR: .env.compose is missing. Run setup <version> first." >&2
  exit 1
fi
for file in compose.yaml odoo.conf; do
  if [ ! -f "$file" ]; then
    echo "ERROR: $file is missing. Run setup <version> first." >&2
    exit 1
  fi
done

# Load .env.compose into the shell:
set -a
. <(grep -E '^[A-Za-z_][A-Za-z0-9_]*=' .env.compose)
set +a

for key in STACK_NAME STACK_ALIAS PASEO_IP ODOO_HTTP_PORT ODOO_LP_PORT HOST_PROJECT_PATH; do
  value="${!key}"
  case "$value" in
    ""|REPLACE_WITH_*)
      echo "ERROR: set $key in .env.compose before running stack commands." >&2
      exit 1
      ;;
  esac
done

ENV="--env-file .env.compose"
WORKTREE_NAME="$(basename "$ROOT")"
DB_NAME="$WORKTREE_NAME"
DB_USER="${DB_USER:-odoo}"
DB_PASS="${DB_PASSWORD:-odoo}"
ALIAS="${STACK_ALIAS:-odoo-$WORKTREE_NAME}"
PORT="${ODOO_HTTP_PORT:-18269}"
IP="${PASEO_IP:-}"
URL="http://$ALIAS:8069"          # primary URL from within ADE
LOCAL="http://127.0.0.1:$PORT"    # Windows browser access through an SSH tunnel
URLIP="http://$IP:8069"           # Windows browser access over the VPS/VPN network

sync_addon_repositories() {
  local major names_output repo_name repo_dir addon_dir addon_name staging addons_dir dependency_root repos_root path requirements_file requirements_staging repository_requirements
  local -a repo_names=()

  major="$(sed -nE 's/^(ARG ODOO_BASE_IMAGE=)?(FROM )?odoo:([0-9]+)\.0.*$/\3/p' Dockerfile | head -n 1)"
  [[ "$major" =~ ^(13|14|15|16|17|18|19|20)$ ]] || {
    echo "ERROR: cannot determine the Odoo major version from Dockerfile." >&2
    return 1
  }

  dependency_root="$ROOT/.runtime/oca-dependencies"
  repos_root="$dependency_root/repos"
  addons_dir="$dependency_root/addons"
  for path in "$ROOT/.runtime" "$dependency_root" "$repos_root" "$addons_dir"; do
    [ ! -L "$path" ] || {
      echo "ERROR: managed dependency path is a symlink: $path" >&2
      return 1
    }
  done

  if ! names_output="$(bash "$SCRIPT_DIR/scripts/sync_oca_dependencies.sh" "$ROOT" "$major")"; then
    return 1
  fi
  if [ -n "$names_output" ]; then
    while IFS= read -r repo_name; do
      [ -n "$repo_name" ] && repo_names+=("$repo_name")
    done <<< "$names_output"
  fi

  mkdir -p "$repos_root"
  requirements_file="$dependency_root/requirements.txt"
  [ ! -L "$requirements_file" ] || {
    echo "ERROR: managed requirements path is a symlink: $requirements_file" >&2
    return 1
  }
  requirements_staging="$(mktemp "$dependency_root/.requirements.next.XXXXXX")"
  for repo_name in "${repo_names[@]}"; do
    repository_requirements="$repos_root/$repo_name/requirements.txt"
    [ -e "$repository_requirements" ] || continue
    [ -f "$repository_requirements" ] && [ ! -L "$repository_requirements" ] || {
      echo "ERROR: repository requirements must be a regular file: $repository_requirements" >&2
      rm -f -- "$requirements_staging"
      return 1
    }
    cat "$repository_requirements" >> "$requirements_staging"
    printf '\n' >> "$requirements_staging"
  done
  mv -f -- "$requirements_staging" "$requirements_file"

  staging="$(mktemp -d "$dependency_root/.addons.next.XXXXXX")"
  for repo_name in "${repo_names[@]}"; do
    repo_dir="$repos_root/$repo_name"
    [ -d "$repo_dir" ] && [ ! -L "$repo_dir" ] || {
      echo "ERROR: synced addon repository is missing: $repo_name" >&2
      rm -rf -- "$staging"
      return 1
    }
    for addon_dir in "$repo_dir"/*; do
      [ -d "$addon_dir" ] || continue
      if [ -f "$addon_dir/__manifest__.py" ] || [ -f "$addon_dir/__openerp__.py" ]; then
        [ ! -L "$addon_dir" ] || {
          echo "ERROR: addon directory is a symlink: $addon_dir" >&2
          rm -rf -- "$staging"
          return 1
        }
        addon_name="$(basename "$addon_dir")"
        [[ "$addon_name" =~ ^[a-z][a-z0-9_]*$ ]] || continue
        if [ -e "$staging/$addon_name" ] || [ -L "$staging/$addon_name" ]; then
          echo "ERROR: duplicate addon $addon_name in dependency repositories." >&2
          rm -rf -- "$staging"
          return 1
        fi
        ln -s "../repos/$repo_name/$addon_name" "$staging/$addon_name"
      fi
    done
  done

  if [ -e "$addons_dir" ]; then
    [ -d "$addons_dir" ] || {
      echo "ERROR: managed addon path is not a directory: $addons_dir" >&2
      rm -rf -- "$staging"
      return 1
    }
    if [ -n "$(find "$addons_dir" -mindepth 1 -maxdepth 1 ! -type l -print -quit)" ]; then
      echo "ERROR: managed addon path contains user files: $addons_dir" >&2
      rm -rf -- "$staging"
      return 1
    fi
    shopt -s dotglob nullglob
    for addon_dir in "$addons_dir"/*; do
      [ -L "$addon_dir" ] && rm -- "$addon_dir"
    done
    shopt -u dotglob nullglob
    rmdir "$addons_dir"
  fi
  mv "$staging" "$addons_dir"
  if [ "${#repo_names[@]}" -gt 0 ]; then
    echo "Synced addon repositories: ${repo_names[*]}"
  fi
}

# Run Odoo CLI commands inside the service container, starting it if needed.
# Use compose exec to avoid port and static IP conflicts from compose run.

ensure_odoo_up() {
  local was_running=true
  if ! docker compose $ENV ps --status running --services 2>/dev/null | grep -qx odoo; then
    was_running=false
  fi
  docker compose $ENV up -d --build odoo >/dev/null 2>&1
  [ "$was_running" = true ] || sleep 3
}
odoo_cli() {
  sync_addon_repositories
  ensure_odoo_up
  docker compose $ENV exec -T odoo \
    odoo -c /etc/odoo/odoo.conf --db_host=db --db_user=$DB_USER --db_password=$DB_PASS \
    -d $DB_NAME "$@"
}

banner() {
  echo "        db : $DB_NAME"
  [ -n "$IP" ] && echo "        ip : $IP (internal VPS saja)"
  [ -n "$IP" ] && echo "        ip url : $URLIP  (bisa diklik bila kamu berada di jaringan VPS/VPN)"
  echo "        browser client (Windows): jalankan SSH tunnel"
  echo "          ssh -N -L $PORT:127.0.0.1:$PORT <user>@<vps>"
  echo "          lalu buka $LOCAL"
}

case "$1" in
  dbname)
    echo "$DB_NAME"
    ;;
  start)
    sync_addon_repositories
    docker compose $ENV up -d --build
    echo "UP  -> $URL"
    banner
    ;;
  stop)   # Stop without removing data; start the stack again later.
    docker compose $ENV stop
    echo "STOPPED (data tersimpan)"
    ;;
  down)   # Stop the stack and remove the database volume to reduce RAM usage.
    docker compose $ENV down -v
    echo "DOWN (volume DB dihapus)"
    ;;
  restart)
    sync_addon_repositories
    docker compose $ENV up -d --build --force-recreate odoo
    ;;
  status)
    docker compose $ENV ps
    ;;
  init)   # Initialize the development database before first use.
    docker compose $ENV up -d db
    sleep 5
    odoo_cli -i base,web --without-demo=all --stop-after-init
    docker compose $ENV up -d
    echo "INIT OK -> $URL"
    banner
    ;;
  install)  # install addons: odoo-ctl.sh install module1,module2
    [ -z "$2" ] && { echo "Usage: $HELPER install <module1,module2,...>"; exit 1; }
    odoo_cli -i "$2" --stop-after-init
    docker compose $ENV up -d
    echo "INSTALLED '$2' -> $URL"
    ;;
  upgrade)  # upgrade addons: odoo-ctl.sh upgrade module1,module2  |  upgrade all
    [ -z "$2" ] && { echo "Usage: $HELPER upgrade <module1,module2,...|all>"; exit 1; }
    [ "$2" = "all" ] && MODS="all" || MODS="$2"
    odoo_cli -u "$MODS" --stop-after-init
    docker compose $ENV up -d
    echo "UPGRADED '$MODS' -> $URL"
    ;;
  update-list)  # Refresh the Apps list after adding an addon to the addons path.
    odoo_cli -u base --stop-after-init
    docker compose $ENV up -d
    echo "APPS LIST UPDATED -> $URL"
    ;;
  reset)  # Delete the database and volume, then initialize from scratch.
    docker compose $ENV down -v
    "$HELPER" init
    ;;
  logs)
    docker compose $ENV logs -f --tail=100 odoo
    ;;
  *)
    echo "Usage: $HELPER setup <13|13.0|...|20|20.0>"
    echo "       $HELPER start|stop|down|restart|status|init|reset|logs|dbname"
    echo "       $HELPER install <module1,module2>   # install addons"
    echo "       $HELPER upgrade <module1,module2|all>  # upgrade addons"
    echo "       $HELPER update-list                 # refresh the Apps list"
    echo "  URL: $URL | db: $DB_NAME"
    ;;
esac
