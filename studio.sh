#!/usr/bin/env bash
# Run from a controller checkout. Own only processes this invocation starts.
set -euo pipefail
profile=${1:-sim}
if [[ "$profile" != sim && "$profile" != companion ]] || (( $# > 1 )); then
    echo "Usage: studio.sh [sim|companion]" >&2
    exit 1
fi
adapter=$(cd "$(dirname "$0")" && pwd)
sim="$adapter/../microduck/scripts/duck-sim"
export DUCK_SIM_RL="$adapter/../microduck_rl"
export DUCK_SIM_VIEWER="${DUCK_SIM_VIEWER:-0}"

if [[ ! -f profiles/microduck/$profile.yaml || ! -x .venv/bin/behaviors || ! -x "$adapter/.venv/bin/python" ]]; then
    echo "Run from the configured controller checkout. See the adapter README for setup." >&2
    exit 1
fi

if [[ "${DUCK_SIM_SCENE:-}" == apartment ]]; then
    DUCK_SIM_SCENE=$("$adapter/.venv/bin/python" -m microduck_adapter.scene)
    export DUCK_SIM_SCENE
fi

# duck-sim up replaces a running simulation. Refuse to take over another session.
.venv/bin/python - "$profile" <<'PY'
import socket
import sys
ports = [7801, 8764, 8765, 8766]
if sys.argv[1] == "companion":
    ports.append(8767)
for port in ports:
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            raise SystemExit(f"Port {port} is busy. Stop the existing service first.")
PY

cleanup() {
    if [[ -n "${bridge:-}" ]]; then
        kill "$bridge" 2>/dev/null || true
        wait "$bridge" 2>/dev/null || true
    fi
    "$sim" down
}
trap cleanup EXIT
"$sim" up
"$adapter/.venv/bin/python" -m microduck_adapter serve --config "$profile" &
bridge=$!
for attempt in {1..1500}; do
    kill -0 "$bridge" 2>/dev/null || exit 1
    if .venv/bin/python -c 'import socket; socket.create_connection(("127.0.0.1", 8764), .2).close()' 2>/dev/null; then
        .venv/bin/behaviors serve "microduck/$profile"
        exit
    fi
    sleep .1
done
echo "Timed out waiting for the Microduck adapter" >&2
exit 1
