#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

if [[ ${1:-} != --inside-stress-scope ]]; then
    if (( $# == 0 )); then
        set -- --small
    fi
    exec systemd-run --user --scope --quiet -p MemoryHigh=1536M -p MemoryMax=2560M \
        -- "$BASH" "$PWD/scripts/run-local-stress.sh" --inside-stress-scope "$@"
fi
shift

python=.venv/bin/python
pg_bin=${PG_BIN:-}
if [[ -z "$pg_bin" ]] && command -v pg_config >/dev/null; then
    pg_bin=$(pg_config --bindir)
fi
if [[ ! -x "$python" || -z "$pg_bin" || ! -x "$pg_bin/initdb" || ! -x "$pg_bin/pg_ctl" ]]; then
    printf 'Run make setup and set PG_BIN to the PostgreSQL server bin directory.\n' >&2
    exit 1
fi

scratch_root="$HOME/.t3/scratch"
mkdir -p -- "$scratch_root"
case $(stat -f -c %T -- "$scratch_root") in
    tmpfs|ramfs)
        printf 'The benchmark scratch directory must be on disk: %s\n' "$scratch_root" >&2
        exit 1
        ;;
esac

scratch=$(mktemp -d "$scratch_root/charter-scale-stress.XXXXXX")
socket_dir=
web_pid=
index_pid=
cleanup() {
    local status=$?
    local log
    trap - EXIT INT TERM
    if [[ -n "$web_pid" ]]; then
        kill "$web_pid" 2>/dev/null || true
        wait "$web_pid" 2>/dev/null || true
    fi
    if [[ -n "$index_pid" ]]; then
        kill "$index_pid" 2>/dev/null || true
        wait "$index_pid" 2>/dev/null || true
    fi
    if [[ -f "$scratch/db/postmaster.pid" ]] && ! "$pg_bin/pg_ctl" -D "$scratch/db" -m fast -w stop >/dev/null; then
        printf 'PostgreSQL did not stop. Its data remains in %s\n' "$scratch" >&2
        exit 1
    fi
    if (( status != 0 )); then
        for log in postgres web indexer; do
            if [[ -f "$scratch/$log.log" ]]; then
                tail -n 12 -- "$scratch/$log.log" >&2
            fi
        done
    fi
    if [[ -n "$socket_dir" ]]; then
        rm -rf -- "$socket_dir"
    fi
    rm -rf -- "$scratch"
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

socket_dir=$(mktemp -d "${XDG_RUNTIME_DIR:?A systemd user session is required}/charter-pg.XXXXXX")

export FILESYSTEM_DATA="$scratch/data" FILESYSTEM_S3_BUCKET= TMPDIR="$scratch"
export POSTGRES_HOST="$socket_dir" POSTGRES_PORT=5432 POSTGRES_DB=postgres POSTGRES_USER=workspace
"$pg_bin/initdb" -D "$scratch/db" -U "$POSTGRES_USER" -A trust --no-locale -E UTF8 >/dev/null
"$pg_bin/pg_ctl" -D "$scratch/db" -l "$scratch/postgres.log" \
    -o "-c listen_addresses='' -k '$socket_dir'" -w start >/dev/null
"$python" manage.py migrate --noinput >&2
"$python" manage.py seed_demo >&2
"$python" - "$scratch/web.port" >"$scratch/web.log" 2>&1 <<'PY' &
import os
import socket
import sys
from pathlib import Path

with socket.socket() as listener:
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    listener.set_inheritable(True)
    Path(sys.argv[1]).write_text(f"{listener.getsockname()[1]}\n")
    os.execv(sys.executable, [
        sys.executable, "-m", "gunicorn", "filesystem.wsgi:application",
        "--bind", f"fd://{listener.fileno()}", "--workers", "2", "--threads", "4", "--timeout", "300",
        "--no-control-socket",
    ])
PY
web_pid=$!
"$python" manage.py run_indexers >"$scratch/indexer.log" 2>&1 &
index_pid=$!

for (( attempt=0; attempt<60; attempt++ )); do
    kill -0 "$web_pid" "$index_pid"
    if [[ -s "$scratch/web.port" ]] && read -r port < "$scratch/web.port"; then
        url="http://127.0.0.1:$port"
        if curl --fail --silent --max-time 1 "$url/health/" >/dev/null; then
            "$python" scripts/stress.py "$@" --url "$url"
            exit
        fi
    fi
    sleep 0.5
done
printf 'The benchmark web server did not become ready.\n' >&2
exit 1
