#!/bin/bash
# odoo-ctl.sh - lifecycle helper for Odoo worktree stacks in Paseo ADE
# Usage: odoo-ctl.sh setup <13|13.0|...|20|20.0>
#        odoo-ctl.sh testcontainers-config <13|13.0|...|20|20.0>
#        odoo-ctl.sh testcontainers-config update <13|13.0|...|20|20.0>
#        odoo-ctl.sh acceptance-config [update [--postgres-version <10..18>]]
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
        relative_path="${relative_path#/}"
        if [ -n "$relative_path" ]; then
          host_root="${host_root%/}/$relative_path"
        fi
        printf '%s\n' "$host_root"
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

normalize_odoo_version() {
  case "$1" in
    13|13.0) printf '13\n' ;;
    14|14.0) printf '14\n' ;;
    15|15.0) printf '15\n' ;;
    16|16.0) printf '16\n' ;;
    17|17.0) printf '17\n' ;;
    18|18.0) printf '18\n' ;;
    19|19.0) printf '19\n' ;;
    20|20.0) printf '20\n' ;;
    *) return 1 ;;
  esac
}

testcontainers_host_repo_path() {
  local host_path="$1"
  case "$host_path" in
    /*) ;;
    *) echo "ERROR: Docker host repository path must be absolute." >&2; return 1 ;;
  esac
  case "$host_path" in
    *','*|*$'\n'*|*$'\r'*|*$'\t'*)
      echo "ERROR: Docker host repository path cannot contain commas or control whitespace." >&2
      return 1
      ;;
  esac
  printf '%s\n' "$host_path"
}

yaml_single_quote() {
  local value="$1"
  value="${value//\'/\'\'}"
  printf "'%s'" "$value"
}

testcontainers_config_values() {
  local requested="$1" major host_path postgres_version yaml_host_path
  major="$(normalize_odoo_version "$requested")" || {
    echo "ERROR: config supports Odoo versions 13 through 20 (for example: 20 or 20.0)." >&2
    return 1
  }
  host_path="$(testcontainers_host_repo_path "$(host_project_path_for_root)")" || return 1
  postgres_version=$((major - 2))
  yaml_host_path="$(yaml_single_quote "$host_path")"
  printf 'odoo:\n  version: "%s"\npostgres:\n  version: "%s"\ndocker:\n  host_repo_path: %s\n' \
    "$major" "$postgres_version" "$yaml_host_path"
}

create_testcontainers_config() {
  local requested="$1" config_path="$ROOT/.odoo-testcontainers.yaml" temp_file
  if [ -e "$config_path" ] || [ -L "$config_path" ]; then
    echo "ERROR: $config_path already exists; no changes made." >&2
    echo "Use 'testcontainers-config update <version>' to choose managed values to replace." >&2
    return 1
  fi
  temp_file="$(mktemp "$ROOT/.odoo-testcontainers.yaml.XXXXXX")" || {
    echo "ERROR: could not prepare Testcontainers config." >&2
    return 1
  }
  if ! testcontainers_config_values "$requested" > "$temp_file"; then
    rm -f -- "$temp_file"
    return 1
  fi
  chmod 600 "$temp_file"
  if ! ln -- "$temp_file" "$config_path" 2>/dev/null; then
    rm -f -- "$temp_file"
    echo "ERROR: $config_path already exists; no changes made." >&2
    return 1
  fi
  rm -f -- "$temp_file"
  echo "Created $config_path with the Docker-visible path for $ROOT."
}

testcontainers_config_key_state() {
  local config_path="$1" section="$2" key="$3"
  awk -v wanted_section="$section" -v wanted_key="$key" '
    function trim(value) {
      sub(/^[[:space:]]+/, "", value)
      sub(/[[:space:]]+$/, "", value)
      return value
    }
    /^[^[:space:]#]/ {
      current = ""
      colon = index($0, ":")
      if (!colon) next
      name = substr($0, 1, colon - 1)
      rest = trim(substr($0, colon + 1))
      if (name !~ /^[A-Za-z0-9_-]+$/) next
      if (name == wanted_section) {
        sections++
        if (rest != "" && rest !~ /^#/) unsupported = 1
        current = name
      } else if (rest == "" || rest ~ /^#/) {
        current = name
      }
      next
    }
    current == wanted_section && substr($0, 1, 2) == "  " && substr($0, 3, 1) !~ /[[:space:]]/ {
      line = substr($0, 3)
      colon = index(line, ":")
      if (!colon) next
      name = trim(substr(line, 1, colon - 1))
      if (name == wanted_key) {
        count++
        value = trim(substr(line, colon + 1))
      }
    }
    END {
      if (unsupported || sections > 1 || count > 1) exit 2
      if (count) printf "present\t%s\n", value
      else print "missing"
    }
  ' "$config_path"
}

write_testcontainers_config_update() {
  local config_path="$1" updates_file="$2" output_file="$3"
  awk -F '\t' -v updates_file="$updates_file" '
    function trim(value) {
      sub(/^[[:space:]]+/, "", value)
      sub(/[[:space:]]+$/, "", value)
      return value
    }
    BEGIN {
      section_order[1] = "odoo"; key_order[1] = "version"
      section_order[2] = "postgres"; key_order[2] = "version"
      section_order[3] = "docker"; key_order[3] = "host_repo_path"
      while ((getline row < updates_file) > 0) {
        count = split(row, fields, "\t")
        if (count == 3) update[fields[1] SUBSEP fields[2]] = fields[3]
      }
      close(updates_file)
    }
    function flush(section, i, key, id) {
      if (section == "") return
      for (i = 1; i <= 3; i++) {
        if (section_order[i] != section) continue
        key = key_order[i]
        id = section SUBSEP key
        if ((id in update) && !(id in written)) {
          print "  " key ": " update[id]
          written[id] = 1
        }
      }
    }
    /^[^[:space:]#]/ {
      current = ""
      colon = index($0, ":")
      name = colon ? substr($0, 1, colon - 1) : ""
      rest = colon ? substr($0, colon + 1) : ""
      if (name ~ /^[A-Za-z0-9_-]+$/ && (rest ~ /^[[:space:]]*$/ || rest ~ /^[[:space:]]*#/)) {
        flush(current)
        current = name
        sections[name] = 1
        print
        next
      }
    }
    current != "" && substr($0, 1, 2) == "  " && substr($0, 3, 1) !~ /[[:space:]]/ {
      line = substr($0, 3)
      colon = index(line, ":")
      key = colon ? trim(substr(line, 1, colon - 1)) : ""
      id = current SUBSEP key
      if (id in update) {
        print "  " key ": " update[id]
        written[id] = 1
        next
      }
    }
    { print }
    END {
      flush(current)
      previous = ""
      for (i = 1; i <= 3; i++) {
        section = section_order[i]
        key = key_order[i]
        id = section SUBSEP key
        if ((id in update) && !(id in written)) {
          if (!sections[section] && previous != section) print section ":"
          print "  " key ": " update[id]
          written[id] = 1
          previous = section
        } else if (sections[section]) {
          previous = section
        }
      }
    }
  ' "$config_path" > "$output_file"
}

update_testcontainers_config() {
  local requested="$1" config_path="$ROOT/.odoo-testcontainers.yaml"
  local major postgres_version host_path yaml_host_path temp_dir temp_updates temp_output
  local section key value state current answer selected=0 config_mode
  local index
  local -a sections=(odoo postgres docker) keys=(version version host_repo_path) values=() selected_keys=()

  if [ ! -f "$config_path" ] || [ -L "$config_path" ]; then
    echo "ERROR: $config_path must be a regular file before it can be updated." >&2
    return 1
  fi
  if [ ! -t 0 ]; then
    echo "ERROR: config updates need an interactive terminal; no changes made." >&2
    return 1
  fi
  major="$(normalize_odoo_version "$requested")" || {
    echo "ERROR: config supports Odoo versions 13 through 20 (for example: 20 or 20.0)." >&2
    return 1
  }
  postgres_version=$((major - 2))
  host_path="$(testcontainers_host_repo_path "$(host_project_path_for_root)")" || return 1
  yaml_host_path="$(yaml_single_quote "$host_path")"
  values=("\"$major\"" "\"$postgres_version\"" "$yaml_host_path")
  selected_keys=(0 0 0)

  for index in 0 1 2; do
    section="${sections[$index]}"
    key="${keys[$index]}"
    if ! state="$(testcontainers_config_key_state "$config_path" "$section" "$key")"; then
      echo "ERROR: config has a duplicate or unsupported $section section; no changes made." >&2
      return 1
    fi
    current="${state#*$'\t'}"
    if [[ "$state" == missing ]]; then
      printf 'Add %s.%s = %s? [y/N] ' "$section" "$key" "${values[$index]}" >&2
    else
      printf 'Replace %s.%s (%s) with %s? [y/N] ' "$section" "$key" "$current" "${values[$index]}" >&2
    fi
    answer=
    if ! IFS= read -r answer; then
      printf '\nNo changes made.\n' >&2
      return 1
    fi
    case "$answer" in
      y|Y|yes|YES|Yes) ;;
      *) continue ;;
    esac
    selected=$((selected + 1))
    selected_keys[$index]=1
  done

  if [ "$selected" -eq 0 ]; then
    echo "No changes made."
    return 0
  fi

  temp_dir="$(mktemp -d "$ROOT/.odoo-testcontainers-update.XXXXXX")" || {
    echo "ERROR: could not prepare config update." >&2
    return 1
  }
  temp_updates="$temp_dir/updates"
  temp_output="$temp_dir/config"
  : > "$temp_updates"
  for index in 0 1 2; do
    section="${sections[$index]}"
    key="${keys[$index]}"
    if [ "${selected_keys[$index]}" -eq 1 ]; then
      printf '%s\t%s\t%s\n' "$section" "$key" "${values[$index]}" >> "$temp_updates"
    fi
  done
  if ! write_testcontainers_config_update "$config_path" "$temp_updates" "$temp_output"; then
    rm -rf -- "$temp_dir"
    echo "ERROR: could not prepare config update; no changes made." >&2
    return 1
  fi
  config_mode="$(stat -c '%a' "$config_path")"
  chmod "$config_mode" "$temp_output"
  if ! mv -f -- "$temp_output" "$config_path"; then
    rm -rf -- "$temp_dir"
    echo "ERROR: could not replace $config_path; no changes made." >&2
    return 1
  fi
  rm -rf -- "$temp_dir"
  echo "Updated selected values in $config_path."
}

testcontainers_config_command() {
  local first="${1:-}" second="${2:-}"
  if [ "$first" = update ]; then
    if [ "$#" -ne 2 ]; then
      echo "Usage: $HELPER testcontainers-config update <13|13.0|...|20|20.0>" >&2
      return 1
    fi
    update_testcontainers_config "$second"
  else
    if [ "$#" -ne 1 ]; then
      echo "Usage: $HELPER testcontainers-config <13|13.0|...|20|20.0>" >&2
      return 1
    fi
    create_testcontainers_config "$first"
  fi
}

acceptance_config_values() {
  cat <<'EOF'
odoo:
  addons_paths: []
testing:
  timeout_seconds: 900
  capture_logs: false
  keep_on_failure: false
  check_cleanup: true
reports:
  directory: .runtime/test-results
EOF
}

create_acceptance_config() {
  local config_path="$ROOT/.odoo-acceptance.yaml" temp_file
  if [ -e "$config_path" ] || [ -L "$config_path" ]; then
    echo "ERROR: $config_path already exists; no changes made." >&2
    echo "Use 'acceptance-config update' to choose managed values to replace." >&2
    return 1
  fi
  temp_file="$(mktemp "$ROOT/.odoo-acceptance.yaml.XXXXXX")" || {
    echo "ERROR: could not prepare acceptance config." >&2
    return 1
  }
  if ! acceptance_config_values > "$temp_file"; then
    rm -f -- "$temp_file"
    echo "ERROR: could not prepare acceptance config." >&2
    return 1
  fi
  chmod 600 "$temp_file"
  if ! ln -- "$temp_file" "$config_path" 2>/dev/null; then
    rm -f -- "$temp_file"
    echo "ERROR: $config_path already exists; no changes made." >&2
    return 1
  fi
  rm -f -- "$temp_file"
  echo "Created $config_path."
}

normalize_postgres_version() {
  case "$1" in
    10|11|12|13|14|15|16|17|18) printf '%s\n' "$1" ;;
    *) echo "ERROR: PostgreSQL version must be between 10 and 18." >&2; return 1 ;;
  esac
}

write_acceptance_config_update() {
  local config_path="$1" updates_file="$2" output_file="$3"
  awk -F '\t' -v updates_file="$updates_file" '
    function trim(value) {
      sub(/^[[:space:]]+/, "", value)
      sub(/[[:space:]]+$/, "", value)
      return value
    }
    BEGIN {
      while ((getline row < updates_file) > 0) {
        count = split(row, fields, "\t")
        if (count == 3) {
          id = fields[1] SUBSEP fields[2]
          update[id] = fields[3]
          order[++update_count] = id
          section_for[id] = fields[1]
          key_for[id] = fields[2]
        }
      }
      close(updates_file)
    }
    function flush(section, i, id) {
      if (section == "") return
      for (i = 1; i <= update_count; i++) {
        id = order[i]
        if (section_for[id] != section || id in written) continue
        print "  " key_for[id] ": " update[id]
        written[id] = 1
      }
    }
    skip_children && /^ {4}/ { next }
    skip_children { skip_children = 0 }
    /^[^[:space:]#]/ {
      colon = index($0, ":")
      name = colon ? substr($0, 1, colon - 1) : ""
      rest = colon ? substr($0, colon + 1) : ""
      if (name ~ /^[A-Za-z0-9_-]+$/ && (rest ~ /^[[:space:]]*$/ || rest ~ /^[[:space:]]*#/)) {
        flush(current)
        current = name
        sections[name] = 1
        print
        next
      }
      current = ""
    }
    current != "" && substr($0, 1, 2) == "  " && substr($0, 3, 1) !~ /[[:space:]]/ {
      line = substr($0, 3)
      colon = index(line, ":")
      key = colon ? trim(substr(line, 1, colon - 1)) : ""
      id = current SUBSEP key
      if (id in update) {
        print "  " key ": " update[id]
        written[id] = 1
        if (key == "addons_paths") skip_children = 1
        next
      }
    }
    { print }
    END {
      flush(current)
      previous = ""
      for (i = 1; i <= update_count; i++) {
        id = order[i]
        if (id in written) continue
        section = section_for[id]
        key = key_for[id]
        if (!sections[section] && previous != section) print section ":"
        print "  " key ": " update[id]
        written[id] = 1
        previous = section
      }
    }
  ' "$config_path" > "$output_file"
}

update_acceptance_config() {
  local config_path="$ROOT/.odoo-acceptance.yaml" postgres_override=""
  local section key value state current answer temp_dir temp_updates temp_output config_mode selected=0
  local index arg
  local -a sections=(odoo testing testing testing testing reports)
  local -a keys=(addons_paths timeout_seconds capture_logs keep_on_failure check_cleanup directory)
  local -a values=('[]' 900 false false true "'.runtime/test-results'")
  local -a selected_keys=(0 0 0 0 0 0)

  while [ "$#" -gt 0 ]; do
    arg="$1"
    case "$arg" in
      --postgres-version)
        [ "$#" -ge 2 ] || { echo "ERROR: --postgres-version needs a value." >&2; return 1; }
        postgres_override="$(normalize_postgres_version "$2")" || return 1
        shift 2
        ;;
      --postgres-version=*)
        postgres_override="$(normalize_postgres_version "${arg#*=}")" || return 1
        shift
        ;;
      *) echo "ERROR: unknown acceptance-config update option: $arg" >&2; return 1 ;;
    esac
  done
  if [ ! -f "$config_path" ] || [ -L "$config_path" ]; then
    echo "ERROR: $config_path must be a regular file before it can be updated." >&2
    return 1
  fi
  if [ ! -t 0 ]; then
    echo "ERROR: config updates need an interactive terminal; no changes made." >&2
    return 1
  fi
  if [ -n "$postgres_override" ]; then
    sections+=(postgres)
    keys+=(version)
    values+=("\"$postgres_override\"")
    selected_keys+=(0)
  fi

  for index in "${!sections[@]}"; do
    section="${sections[$index]}"
    key="${keys[$index]}"
    if ! state="$(testcontainers_config_key_state "$config_path" "$section" "$key")"; then
      echo "ERROR: config has a duplicate or unsupported $section section; no changes made." >&2
      return 1
    fi
    current="${state#*$'\t'}"
    if [[ "$state" == missing ]]; then
      printf 'Add %s.%s = %s? [y/N] ' "$section" "$key" "${values[$index]}" >&2
    else
      printf 'Replace %s.%s (%s) with %s? [y/N] ' "$section" "$key" "$current" "${values[$index]}" >&2
    fi
    answer=
    if ! IFS= read -r answer; then
      printf '\nNo changes made.\n' >&2
      return 1
    fi
    case "$answer" in
      y|Y|yes|YES|Yes) selected=$((selected + 1)); selected_keys[$index]=1 ;;
      *) ;;
    esac
  done
  if [ "$selected" -eq 0 ]; then echo "No changes made."; return 0; fi

  temp_dir="$(mktemp -d "$ROOT/.odoo-acceptance-update.XXXXXX")" || return 1
  temp_updates="$temp_dir/updates"
  temp_output="$temp_dir/config"
  : > "$temp_updates"
  for index in "${!sections[@]}"; do
    [ "${selected_keys[$index]}" -eq 1 ] || continue
    printf '%s\t%s\t%s\n' "${sections[$index]}" "${keys[$index]}" "${values[$index]}" >> "$temp_updates"
  done
  if ! write_acceptance_config_update "$config_path" "$temp_updates" "$temp_output"; then
    rm -rf -- "$temp_dir"
    echo "ERROR: could not prepare config update; no changes made." >&2
    return 1
  fi
  config_mode="$(stat -c '%a' "$config_path")"
  chmod "$config_mode" "$temp_output"
  if ! mv -f -- "$temp_output" "$config_path"; then
    rm -rf -- "$temp_dir"
    echo "ERROR: could not replace $config_path; no changes made." >&2
    return 1
  fi
  rm -rf -- "$temp_dir"
  echo "Updated selected values in $config_path."
}

acceptance_config_command() {
  if [ "${1:-}" = update ]; then
    shift
    update_acceptance_config "$@"
  elif [ "$#" -eq 0 ]; then
    create_acceptance_config
  else
    echo "Usage: $HELPER acceptance-config [update [--postgres-version 10|11|12|13|14|15|16|17|18]]" >&2
    return 1
  fi
}

if [ "${1:-}" = "setup" ]; then
  if [ "$#" -ne 2 ]; then
    echo "Usage: $HELPER setup <13|13.0|...|20|20.0>" >&2
    exit 1
  fi
  setup_template "$2"
  exit $?
fi

if [ "${1:-}" = "testcontainers-config" ]; then
  shift
  testcontainers_config_command "$@"
  exit $?
fi

if [ "${1:-}" = "acceptance-config" ]; then
  shift
  acceptance_config_command "$@"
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
