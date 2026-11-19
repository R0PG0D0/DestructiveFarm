#!/bin/sh

# Run from any working directory using the project's isolated environment.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$ROOT"
export TZ="${TZ:-Asia/Shanghai}"
exec "$ROOT/.venv/bin/python" -m flask --app server.standalone run \
    --host "${HOST:-127.0.0.1}" --port "${PORT:-5000}" --with-threads "$@"
