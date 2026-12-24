#!/bin/sh
set -eu
skill_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
venv=${1:-"$skill_dir/.venv"}
python3 -m venv "$venv"
"$venv/bin/python" -m pip install "$skill_dir"
printf 'Installed CLI in %s/bin\n' "$venv"
