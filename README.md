# Microduck adapter

Connect one local [Microduck simulator](https://github.com/pollen-robotics/microduck/blob/main/docs/robot/simulation.md) to Behavior Studio on Linux. Pollen's `robotd` drives the duck at 50 Hz. The adapter sends motion intents over the simulator's Unix socket, subscribes to robot state and serves a read-only view of the simulated body. It has no physical robot mode.

## Setup

Use Bash with Rust, Python 3.12, uv and a working OpenGL display. Put this checkout, `microduck` and `microduck_rl` beside one another. The controller can live in a separate worktree. Set `controller` to the absolute path of the checkout with the Microduck profile.

From the adapter checkout, with fresh sibling directories:

```bash
controller=/absolute/path/to/robot-behavior-controllers
git clone https://github.com/pollen-robotics/microduck.git ../microduck
git clone https://github.com/pollen-robotics/microduck_rl.git ../microduck_rl
git -C ../microduck checkout 40f02ee9a4d21d5dd97a4194ff83a688341cf137
git -C ../microduck_rl checkout 5cb94acc14fdaeca0e0e2b20e076b18761db0aaf
(
  cd ../microduck_rl
  uv venv --python 3.12
  uv pip install mujoco==3.10.0 onnxruntime==1.24.4 numpy==2.4.1
  uv pip install --no-deps -e .
)
uv venv --python 3.12
uv pip install -e "$controller/behavior_adapter" -e .
uv pip install --no-deps -e ../microduck_rl
(cd "$controller" && uv sync --locked)
```

The simulator-only install skips the training stack. The adapter uses the upstream joint order and scene files directly. Keep both editable checkouts available. The first launch builds the Rust daemons and downloads the official v12 policies to `~/.cache/duck-sim`. The adapter downloads [Happy Hop by joanfox](https://huggingface.co/joanfox/microduck-happy-hop) once to `~/.cache/microduck-adapter` and checks its SHA-256 before registration. The simulator can tip over while reloading policies. The launcher waits for balance before opening Studio.

## Run

From the adapter checkout:

```bash
adapter=$PWD
cd "$controller"
bash "$adapter/studio.sh"
```

Open [Behavior Studio](http://127.0.0.1:8765/) and try **Stand** followed by **Excited**. The duck settles for a second, then runs Happy Hop for 2.1 seconds. This simulator lacks the model's one-step action delay, so expect several small hops. **Neutral** stops a walk immediately and waits for a committed hop to finish. Use **Sit** to rest. Ctrl+C stops the local session. Set `DUCK_SIM_VIEWER=1` for the additional native window. Use the default single-duck configuration and backlash scene. The embedded view is a reconstruction using the simulated trunk pose and actuator angles, with passive joint play omitted.

To run the components separately, start `DUCK_SIM_RL="$PWD/../microduck_rl" ../microduck/scripts/duck-sim` from here. Run `.venv/bin/python -m microduck_adapter serve` here and `.venv/bin/behaviors serve microduck/sim` in the controller checkout. Use `--no-viewer` on the adapter to skip the embedded view. Stop the controller and adapter before running `../microduck/scripts/duck-sim down`.

The adapter connects to `~/.cache/duck-sim/duck-a.sock`. Only the viewer reads from port 7801. Ports 8764, 8765 and 8766 serve the adapter, Studio and viewer on loopback. Restart all three if the simulator restarts. Avoid driving the same duck from other clients during Studio runs.

## Verify

From here, run `.venv/bin/python -m unittest discover -s tests`. To refresh the inventory after a change:

```bash
.venv/bin/python -m microduck_adapter check --output "$controller/profiles/microduck/sim.manifest.json"
```
