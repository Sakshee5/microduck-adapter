#!/usr/bin/env bash
# The controller can run separately, for example in Windows with this script in WSL.
set -euo pipefail
profile=${1-companion}
if [[ $# -gt 2 || ! "$profile" =~ ^(companion|soccer)$ || ( $# -eq 2 && "$2" != --adapter-only ) ]]; then
    echo "Usage: studio.sh [companion|soccer [--adapter-only]]" >&2
    exit 1
fi
adapter_only=${2:-}
adapter=$(cd "$(dirname "$0")" && pwd)
python="$adapter/.venv/bin/python"
sim="$adapter/../microduck/scripts/duck-sim"
export DUCK_SIM_RL="$adapter/../microduck_rl"
export DUCK_SIM_VIEWER="${DUCK_SIM_VIEWER:-1}"
export PATH="$HOME/.cargo/bin:$PATH"

if [[ ! -x "$python" || ! -x "$sim" || ! -x "$DUCK_SIM_RL/.venv/bin/python" ]]; then
    echo "Set up the adapter and simulator first. See the adapter README." >&2
    exit 1
fi
if [[ -z "$adapter_only" && ( ! -f profiles/microduck/$profile.yaml || ! -x .venv/bin/behaviors ) ]]; then
    echo "Run from the configured controller checkout. See the adapter README for setup." >&2
    exit 1
fi

if [[ "$profile" == soccer ]]; then
    export GST_PLUGIN_PATH="$HOME/gst-plugins-rs/target/release${GST_PLUGIN_PATH:+:$GST_PLUGIN_PATH}"
    for element in webrtcsink x264enc nice; do
        gst-inspect-1.0 "$element" >/dev/null || { echo "Missing GStreamer $element. See README.md." >&2; exit 1; }
    done
    export DUCK_SIM_CAMERAS=a DUCK_SIM_DUCKS=1
    # WSL can advertise an NVENC encoder that rejects webrtcsink's preset.
    export GST_PLUGIN_FEATURE_RANK="${GST_PLUGIN_FEATURE_RANK:-x264enc:MAX,nvh264enc:NONE}"
    export OPENBLAS_NUM_THREADS=1
    DUCK_SIM_SCENE=$("$python" -m microduck_adapter.scene --soccer)
    export DUCK_SIM_SCENE
elif [[ "${DUCK_SIM_SCENE:-}" == apartment ]]; then
    DUCK_SIM_SCENE=$("$python" -m microduck_adapter.scene)
    export DUCK_SIM_SCENE
fi

# duck-sim up replaces a running simulation. Refuse to take over another session.
ports=(7801 8764)
if [[ "$profile" == soccer ]]; then ports+=(7901 8080 8443); fi
if [[ -z "$adapter_only" ]]; then ports+=(8765); fi
"$python" - "${ports[@]}" <<'PY'
import socket
import sys
for port in map(int, sys.argv[1:]):
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            raise SystemExit(f"Port {port} is busy. Stop the existing service first.")
PY

cleanup() {
    trap '' INT TERM HUP
    if [[ -n "${bridge:-}" ]]; then
        kill "$bridge" 2>/dev/null || true
        wait "$bridge" 2>/dev/null || true
    fi
    # duck-sim checks for containers with sudo before stopping local daemons.
    # This launcher uses local processes only. Never wait for a password on exit.
    setsid --wait "$sim" down </dev/null
}
if [[ -n "$adapter_only" ]]; then
    echo "Starting simulator and adapter only. After READY, start the controller separately."
elif [[ "$profile" == companion ]]; then
    echo "Microduck companion starts voice and streams microphone audio to OpenAI. Press Ctrl+C to stop."
fi
trap cleanup EXIT
# robotd plays native calls with aplay -D default. WSLg exposes PulseAudio
# without a sound card, so use Ubuntu's PulseAudio default for duck-sim only.
(
    pulse_default=/etc/alsa/conf.d/99-pulseaudio-default.conf.example
    if ! command -v aplay >/dev/null; then
        echo "Native duck calls need aplay. On Ubuntu install alsa-utils and libasound2-plugins." >&2
    elif [[ -S /mnt/wslg/PulseServer && ! -d /dev/snd && -z ${ALSA_CONFIG_PATH:-} &&
            ! -e ~/.asoundrc && ! -e /etc/asound.conf && ! -e ${XDG_CONFIG_HOME:-$HOME/.config}/alsa/asoundrc ]]; then
        if [[ -r $pulse_default ]]; then
            export ALSA_CONFIG_PATH="/usr/share/alsa/alsa.conf:$pulse_default"
        else
            echo "Native duck calls need a PulseAudio default. On Ubuntu install libasound2-plugins." >&2
        fi
    fi
    "$sim" up
)
if [[ "$profile" == soccer ]]; then
    # duck-sim regenerates this per-duck params file at every start.
    # robotd hot-reloads [soccer]. Its default socket points at the board.
    state="${DUCK_SIM_STATE:-$HOME/.cache/duck-sim}"
    printf '\n[soccer]\nsocket = "%s/duck-a-frame.sock"\nsearch_vyaw = 0.0\nmax_range_m = 1.5\n' \
        "$state" >> "$state/robotd-duck-a.toml"
fi
if [[ -n "$adapter_only" ]]; then
    "$python" -m microduck_adapter serve --config "$profile"
    exit
fi
"$python" -m microduck_adapter serve --config "$profile" &
bridge=$!
for attempt in {1..1500}; do
    kill -0 "$bridge" 2>/dev/null || exit 1
    if "$python" -c 'import socket; socket.create_connection(("127.0.0.1", 8764), .2).close()' 2>/dev/null; then
        .venv/bin/behaviors serve "microduck/$profile"
        exit
    fi
    sleep .1
done
echo "Timed out waiting for the Microduck adapter" >&2
exit 1
