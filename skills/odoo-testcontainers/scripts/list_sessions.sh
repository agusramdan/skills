#!/bin/sh
set -eu
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
exec bash "$script_dir/run_cli.sh" list_sessions.mjs "$@"
