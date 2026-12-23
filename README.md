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
```

For a Linux controller, also run `(cd "$controller" && uv sync --locked)`. For a Windows controller, set `controller` above to its mounted path under `/mnt/c/` so the adapter can install the shared `behavior_adapter` library. Keep the adapter and both Pollen checkouts in Linux. Run controller commands from Windows.

If you installed the adapter before the move to `src/microduck_adapter/`, refresh the editable install from the adapter checkout with `uv pip install --no-deps --reinstall -e .`.

The simulator-only install skips the training stack. The adapter uses the upstream joint order and scene files directly. Keep both editable checkouts available. The first launch builds the Rust daemons and downloads the official v12 policies to `~/.cache/duck-sim`. The adapter caches six community ONNX policies in `~/.cache/microduck-adapter` and checks each SHA-256 before registration. The [model list](src/microduck_adapter/skills.py) pins the authors, revisions, commands and timing. The simulator can tip over while reloading policies. The launcher waits for balance before opening Studio.

## Run

Set `OPENAI_API_KEY` in the controller environment or its local `.env` file. Select the laptop microphone and speakers in PulseAudio. The companion profile starts `voice_session_live` automatically and streams the default microphone to OpenAI. API charges can apply. Closing Studio leaves voice running. Stop the launcher with Ctrl+C to release audio.

### WSL adapter and Windows controller

From the adapter checkout in WSL, run

```bash
bash studio.sh companion --adapter-only
```

Leave the process running after `READY microduck/companion`. In PowerShell, from the Windows controller checkout, run

```powershell
uv run --locked behaviors serve microduck/companion
```

Open [Studio](http://127.0.0.1:8765/) once the controller is ready. The Windows controller connects to the WSL adapter on localhost port 8764. The browser accesses the WSL viewer on port 8766. WSLg supplies PulseAudio. Stop the controller with Ctrl+C before stopping the WSL launcher. To use the apartment, prefix the WSL command with `DUCK_SIM_SCENE=apartment`.

### All services on Linux

From the adapter checkout, run

```bash
adapter=$PWD
cd "$controller"
bash "$adapter/studio.sh"
```

Open [Behavior Studio](http://127.0.0.1:8765/) and try **Stand** followed by **Happy hop**. The duck settles for a second, then runs Happy Hop for 2.1 seconds. This simulator lacks the model's one-step action delay, so expect several small hops. **Neutral** stops a walk immediately and waits for a committed hop to finish. Use **Sit** to rest. Ctrl+C stops the local session. Set `DUCK_SIM_VIEWER=1` for the additional native window. Use the default single-duck configuration and backlash scene. The embedded view is a reconstruction using the simulated trunk pose and actuator angles, with passive joint play omitted.

### Talk to the duck

Once ready, try “Can you cheer for me?” or “Show me a little hop.”

The [laptop provider](src/microduck_adapter/audio.py) uses the same 24 kHz PulseAudio implementation as TurtleBot. Use `pactl info` to check the default source and sink. If you only see `auto_null` and its monitor, connect an audio device before launching the companion.

### Scene and telemetry

Run `DUCK_SIM_SCENE=apartment bash "$adapter/studio.sh"` from the controller checkout to use the furnished world. Leave the variable unset for the flat training floor. The launcher checks the SHA-256 of [Pollen's archived layout](https://github.com/pollen-robotics/microduck_rl/blob/96a6d9b4b4947d7d96ab5957dfef2029bbb77a73/src/mjlab_microduck/robot/microduck/apartment.xml) before creating a combined XML in the adapter cache. It uses the current backlash robot and keyframes, replaces the flat ground with the apartment floors and excludes movable props that the body socket cannot report.

The viewer can follow the duck, show a floor plan, reconstruct an upright head view or display the simulated time-of-flight grid. These read-only views are independent of the control subscription. A moving image can show autonomous balance and idle head movements even during telemetry loss. The adapter invalidates the failed session, logs the cause and reconnects with bounded backoff. It never retries a motion on new sockets.

### Expressions and sound

Choose **Sound off** in the viewer to turn on browser playback. Try **Curious chirp**, **Laugh** and **Cheer**. The viewer plays the WAV that `robotd` generated for this duck, starting at the current point in the animation. Leave browser playback off if the simulator is already audible through the system speakers. The switch controls only the viewer. Voice conversation uses the laptop audio devices independently.

Use the matching controller profile. The adapter exposes `happy_hop` and `curious_chirp` in place of the old `excited` and `curious` operations. It sends the original `happy-hop` policy and `curious` timeline names to `robotd`.

All 13 [Pollen expressions](https://github.com/pollen-robotics/microduck/tree/main/robotd/emotions) claim the head, legs and voice together. **Cheer** uses Pollen's `excited` timeline. **Devastated** ends seated. Expression timing follows the final keyframe in the pinned release because the state stream only reports the underlying balance policy.

### Motion policies

Use the default legged scene. The walking policy supplies standing and recovery. The other stock skills are Sit, Stand, Ground Pick and both kicks. The community policies are [Happy Hop](https://huggingface.co/joanfox/microduck-happy-hop), [Flamingo](https://huggingface.co/RemiFabre/microduck-flamingo-cycle), [Mad Spin](https://huggingface.co/bluepanda/mad-spin), [Moonwalk](https://huggingface.co/fffiloni/microduck-moonwalk-backward-55e6af), [Polite Bow](https://huggingface.co/fffiloni/microduck-polite-bow-b1d864) and [Running](https://huggingface.co/zhoumiaosen/microduck-running). Running uses a short reduced-scale burst because longer, faster trials fell in this scene. Spins and runs can drift.

Skills start with a second of zero commands. The adapter waits for the skill, any braking or lowering phase and the return to the walking policy. Stopping a walk or cancelling a trick during preparation is immediate. Once a native timeline, posture transition or skill starts, the adapter reports `committed`. The controller keeps the run in finalization and holds its claims until the duck settles.

If the controller disconnects during a committed motion, the adapter keeps the outputs busy until the settling interval has passed and fresh telemetry shows the expected policy. A lost dispatch reply gets the same protection. If a stop fails, the next motion request must get a stop acknowledgement first. The adapter never replays the interrupted motion. These checks persist across client reconnects for the lifetime of the adapter process.

### Separate processes

To run the components separately, start `DUCK_SIM_RL="$PWD/../microduck_rl" ../microduck/scripts/duck-sim` from here. Run `.venv/bin/python -m microduck_adapter serve` here and `.venv/bin/behaviors serve microduck/companion` in the controller checkout. Use `--no-viewer` on the adapter to skip the embedded view. Stop the controller and adapter before running `../microduck/scripts/duck-sim down`.

The adapter connects to `~/.cache/duck-sim/duck-a.sock`. Only the viewer reads from port 7801. Ports 8764, 8765 and 8766 serve the adapter, Studio and viewer on loopback. Restart all three if the simulator restarts. Avoid driving the same duck from other clients during Studio runs.

## Verify

From here, run `.venv/bin/python -m unittest discover -s tests`. To refresh the inventory after a change:

```bash
.venv/bin/python -m microduck_adapter check --output "$controller/profiles/microduck/companion.manifest.json"
```
