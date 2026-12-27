#!/usr/bin/env bash
set -euo pipefail

usage() {
  echo "Usage: sync_oca_dependencies.sh <repository-root> <odoo-major>" >&2
  exit 2
}

fail() {
  echo "ERROR: $*" >&2
  exit 1
}

[ "$#" -eq 2 ] || usage
root="$(cd -- "$1" && pwd -P)"
major="$2"
[[ "$major" =~ ^(13|14|15|16|17|18|19|20)$ ]] || usage
if [ ! -e "$root/oca_dependencies.txt" ] && [ ! -e "$root/dependencies.txt" ]; then
  dependency_root="$root/.runtime/oca-dependencies"
  requirements_file="$dependency_root/requirements.txt"
  for path in "$root/.runtime" "$dependency_root"; do
    [ ! -L "$path" ] || fail "managed dependency path is a symlink: $path"
  done
  if [ -e "$requirements_file" ] || [ -L "$requirements_file" ]; then
    [ -f "$requirements_file" ] && [ ! -L "$requirements_file" ] || fail "managed requirements path is not a regular file: $requirements_file"
    rm -- "$requirements_file"
  fi
  exit 0
fi

runtime="$root/.runtime"
dependency_root="$runtime/oca-dependencies"
repos_root="$dependency_root/repos"
for path in "$runtime" "$dependency_root" "$repos_root"; do
  [ ! -L "$path" ] || fail "managed dependency path is a symlink: $path"
done
mkdir -p "$repos_root"

names=()
specs=()
for manifest in "$root/oca_dependencies.txt" "$root/dependencies.txt"; do
  [ -e "$manifest" ] || continue
  [ -f "$manifest" ] && [ ! -L "$manifest" ] || fail "dependency file must be a regular file: $manifest"
  while IFS= read -r raw || [ -n "$raw" ]; do
    line="${raw%%#*}"
    line="${line%$'\r'}"
    read -r -a fields <<< "$line"
    [ "${#fields[@]}" -gt 0 ] || continue
    [ "${#fields[@]}" -le 4 ] || fail "invalid dependency entry in $manifest: $raw"

    name="${fields[0]}"
    [[ "$name" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*$ ]] || fail "invalid repository name in $manifest: $name"
    url="${fields[1]:-https://github.com/OCA/$name.git}"
    branch="${fields[2]:-${major}.0}"
    commit="${fields[3]:-}"
    [[ "$url" =~ ^https://[^[:space:]]+$|^ssh://[^[:space:]]+$|^git@[^[:space:]]+$ ]] || fail "invalid repository URL in $manifest: $url"
    [[ "$branch" =~ ^[A-Za-z0-9][A-Za-z0-9._/-]*$ && "$branch" != *..* ]] || fail "invalid repository branch in $manifest: $branch"
    if [ -n "$commit" ]; then
      [[ "$commit" =~ ^[0-9a-fA-F]{7,64}$ ]] || fail "invalid repository commit in $manifest: $commit"
    fi
    spec="$url|$branch|$commit"
    duplicate=false
    for index in "${!names[@]}"; do
      if [ "${names[$index]}" = "$name" ]; then
        [ "${specs[$index]}" = "$spec" ] || fail "conflicting entries for repository $name"
        duplicate=true
        break
      fi
    done
    [ "$duplicate" = false ] || continue
    names+=("$name")
    specs+=("$spec")

    destination="$repos_root/$name"
    if [ -e "$destination" ] || [ -L "$destination" ]; then
      [ -d "$destination/.git" ] && [ ! -L "$destination" ] || fail "managed checkout is not a Git repository: $destination"
      origin="$(git -C "$destination" remote get-url origin)" || fail "cannot read repository origin: $destination"
      [ "$origin" = "$url" ] || fail "repository origin differs from $manifest for $name"
      [ -z "$(git -C "$destination" status --porcelain --untracked-files=normal)" ] || fail "dependency checkout has local changes: $destination"
    else
      git clone --quiet --filter=blob:none --no-checkout --branch "$branch" --single-branch "$url" "$destination" || fail "cannot clone repository $name"
    fi

    git -C "$destination" fetch --quiet --prune origin "$branch" || fail "cannot fetch $name branch $branch"
    if [ -n "$commit" ]; then
      if ! git -C "$destination" cat-file -e "$commit^{commit}" 2>/dev/null; then
        git -C "$destination" fetch --quiet --no-tags origin "$commit" || fail "cannot fetch $name commit $commit"
      fi
      git -C "$destination" checkout --quiet --detach "$commit" || fail "cannot check out $name commit $commit"
    else
      git -C "$destination" checkout --quiet --detach FETCH_HEAD || fail "cannot check out $name branch $branch"
    fi
    printf '%s\n' "$name"
  done < "$manifest"
done

requirements_file="$dependency_root/requirements.txt"
[ ! -L "$requirements_file" ] || fail "managed requirements path is a symlink: $requirements_file"
requirements_staging="$(mktemp "$dependency_root/.requirements.next.XXXXXX")"
for name in "${names[@]}"; do
  repository_requirements="$repos_root/$name/requirements.txt"
  [ -e "$repository_requirements" ] || continue
  [ -f "$repository_requirements" ] && [ ! -L "$repository_requirements" ] || fail "repository requirements must be a regular file: $repository_requirements"
  cat "$repository_requirements" >> "$requirements_staging"
  printf '\n' >> "$requirements_staging"
done
mv -f -- "$requirements_staging" "$requirements_file"
