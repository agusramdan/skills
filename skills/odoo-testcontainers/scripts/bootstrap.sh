#!/bin/sh
set -eu
skill_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
docker_bin=${DOCKER:-docker}
runner_image=${ODOO_TESTCONTAINERS_RUNNER_IMAGE:-odoo-testcontainers/runner:0.1.0}

if ! command -v "$docker_bin" >/dev/null 2>&1; then
    printf '%s\n' 'Docker CLI is required to build the odoo-testcontainers runner image.' >&2
    exit 127
fi

"$docker_bin" build \
    --file "$skill_dir/Dockerfile.cli" \
    --tag "$runner_image" \
    "$skill_dir"

printf 'Built %s from %s\n' "$runner_image" "$skill_dir"
