# Microduck adapter

Connect one local [Microduck simulator](https://github.com/pollen-robotics/microduck/blob/main/docs/robot/simulation.md) to Behavior Studio on Linux. Pollen's `robotd` drives the duck at 50 Hz. The adapter sends motion intents over the simulator's Unix socket and subscribes to robot state. Watch the simulation in the native MuJoCo window and use Studio for controls and the behavior trace. It has no physical robot mode.

## Setup

Use Bash with Rust, Python 3.12, uv and a working OpenGL display. Put this checkout, `microduck` and `microduck_rl` beside one another. The controller can live in a separate worktree. Set `controller` to the absolute path of the checkout with the Microduck profile.

Native expressions use `aplay -D default`. On Ubuntu install the player and PulseAudio plugin with `sudo apt install alsa-utils libasound2-plugins`. On WSLg without a sound card or custom ALSA configuration, `studio.sh` selects the PulseAudio default for the simulator only. If you launch `duck-sim` directly, configure ALSA's default device to reach your speakers.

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

## Camera and automatic soccer

The MuJoCo viewer opens above the living room. Studio shows the simulated head camera, so the view can move even while the feet stay still. Both views use the same simulation.

Companion exposes the head-mounted time-of-flight sensor as `duck.depth` (`tof-grid.v1`). Each reading contains `seq`, `t_ns`, `rows`, `cols`, and 64 row-major values each in `distance_mm` and `status`. Row zero is at the top and column zero on the left. The 8×8 grid has its own field of view and timestamps. It is independent of `camera.rgb`. Motion requires fresh readings and stops on sensor loss.

Both profiles start the simulated duck in the living room with a 70 mm, 15 g purple ball. Use `companion` for voice, expressions, Wander and automatic play. The smaller `soccer` profile runs the camera and stock motion policies without voice or an API key. On Ubuntu 24.04 install the media dependencies and build the Rust WebRTC plugin once. Skip the clone if the checkout already exists.

```bash
sudo apt update
sudo apt install -y pkg-config libssl-dev libgstreamer1.0-dev \
  libgstreamer-plugins-base1.0-dev libgstreamer-plugins-bad1.0-dev \
  gstreamer1.0-tools gstreamer1.0-plugins-{base,good,bad,ugly} gstreamer1.0-nice
export PATH="$HOME/.cargo/bin:$PATH"
git clone --branch 0.15.3 --depth 1 https://gitlab.freedesktop.org/gstreamer/gst-plugins-rs.git ~/gst-plugins-rs
(cd ~/gst-plugins-rs && cargo build --release -j 4 -p gst-plugin-webrtc)
```

In WSL run `bash ~/microduck_adapter/studio.sh soccer --adapter-only`. Once it prints
`READY microduck/soccer`, run `uv run --locked behaviors serve microduck/soccer` in
the Windows controller checkout. For an all-Linux setup run
`bash ~/microduck_adapter/studio.sh soccer` from the controller checkout.

The launcher adds the local plugin directory to `GST_PLUGIN_PATH`, selects the simulated
camera and points `robotd` at `duck-a-frame.sock`. The camera provider publishes upright
BGR frames for Studio and native ball sightings for the encounter detector. Camera
startup failures are logged in `~/.cache/duck-sim/duck-a-media.log`. Use
`DUCK_SIM_VIEWER=0` to keep only the Studio view if the physics loop falls behind.

After 0.35 seconds of visibility, the controller starts an ongoing game. Pollen's soccer mode approaches, kicks and searches for the ball again. Cancel the run in Studio or ask Companion to stop soccer. A committed kick finishes first. Automatic play rearms after three seconds of observed absence following the game. Request Play soccer to start sooner with the ball in view.

The adapter disables autonomous soccer on cancellation, lost camera observations, stale telemetry, missed polling or an approach exceeding 1.25 m of displacement or 20 seconds. A kick attempt does not confirm contact. Supervise play because soccer has no obstacle avoidance. Restart the launcher to reset the ball.

In Companion, request Wander by voice or Studio. It walks short stretches and turns locally using odometry and the shared `duck.depth` stream. When blocked, it keeps turning in one direction to avoid alternating between obstacles. It stops with a failure after 20 seconds without forward progress. It yields to foreground movements and resumes when standing and free. Cancel Wander separately to end exploration. This is local steering with limited visibility. It cannot plan paths through rooms or guarantee avoiding obstacles or stairs.

## Run the voice companion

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

Open [Studio](http://127.0.0.1:8765/) once the controller is ready. The Windows controller connects to the WSL adapter on localhost port 8764. WSLg displays the native window and supplies PulseAudio. Stop the controller with Ctrl+C before stopping the WSL launcher.

### All services on Linux

From the adapter checkout, run

```bash
adapter=$PWD
cd "$controller"
bash "$adapter/studio.sh"
```

Open [Behavior Studio](http://127.0.0.1:8765/) and try **Stand** followed by **Happy hop**. The duck settles for a second, then runs Happy Hop for 2.1 seconds. This simulator lacks the model's one-step action delay, so expect several small hops. **Neutral** stops a walk immediately and waits for a committed hop to finish. Use **Sit** to rest. Ctrl+C stops the local session. Use the default single-duck configuration and backlash scene.

### Talk to the duck

Once ready, try “Can you cheer for me?” or “Show me a little hop.”

The [laptop provider](src/microduck_adapter/audio.py) uses the same 24 kHz PulseAudio implementation as TurtleBot. Use `pactl info` to check the default source and sink. If you only see `auto_null` and its monitor, connect an audio device before launching the companion.

### Scene and telemetry

The furnished apartment with a ball is the default. Use `DUCK_SIM_SCENE=backlash` for the flat training floor. The launcher checks the SHA-256 of [Pollen's archived layout](https://github.com/pollen-robotics/microduck_rl/blob/96a6d9b4b4947d7d96ab5957dfef2029bbb77a73/src/mjlab_microduck/robot/microduck/apartment.xml) before combining its static geometry with the current backlash robot and the soccer ball.

The native MuJoCo window opens by default for both launch modes. Set `DUCK_SIM_VIEWER=0` for a headless run. Closing the native window ends the simulated body. A moving image can show autonomous balance and idle head movements even during telemetry loss. The adapter invalidates the failed session, logs the cause and reconnects with bounded backoff. It never retries a motion on new sockets.

### Expressions and sound

Try **Curious chirp**, **Laugh** and **Cheer**. The simulator plays native calls through the same speaker as the laptop audio provider. The companion profile lets each voiced expression borrow `audio.output` from `voice_session_live`. The session keeps listening and discards speech audio during the loan. Silent movements leave the speaker available for conversation.

Use the matching controller profile. The adapter exposes `happy_hop` and `curious_chirp` in place of the old `excited` and `curious` operations. It sends the original `happy-hop` policy and `curious` timeline names to `robotd`.

All 13 [Pollen expressions](https://github.com/pollen-robotics/microduck/tree/main/robotd/emotions) claim the head, legs and speaker together. **Cheer** uses Pollen's `excited` timeline. **Devastated** ends seated. Expression timing follows the final keyframe in the pinned release because the state stream only reports the underlying balance policy.

### Motion policies

Use the default legged scene. The walking policy supplies standing and recovery. The other stock skills are Sit, Stand, Ground Pick and both kicks. The community policies are [Happy Hop](https://huggingface.co/joanfox/microduck-happy-hop), [Flamingo](https://huggingface.co/RemiFabre/microduck-flamingo-cycle), [Mad Spin](https://huggingface.co/bluepanda/mad-spin), [Moonwalk](https://huggingface.co/fffiloni/microduck-moonwalk-backward-55e6af), [Polite Bow](https://huggingface.co/fffiloni/microduck-polite-bow-b1d864) and [Running](https://huggingface.co/zhoumiaosen/microduck-running). Running uses a short reduced-scale burst because longer, faster trials fell in this scene. Spins and runs can drift.

Skills start with a second of zero commands. The adapter waits for the skill, any braking or lowering phase and the return to the walking policy. Stopping a walk or cancelling a trick during preparation is immediate. Once a native timeline, posture transition or skill starts, the adapter reports `committed`. The controller keeps the run in finalization and holds its claims until the duck settles.

If the controller disconnects during a committed motion, the adapter keeps the outputs busy until the settling interval has passed and fresh telemetry shows the expected policy. A lost dispatch reply gets the same protection. If a stop fails, the next motion request must get a stop acknowledgement first. The adapter never replays the interrupted motion. These checks persist across client reconnects for the lifetime of the adapter process.

### Separate processes

To run the components separately, start `DUCK_SIM_RL="$PWD/../microduck_rl" ../microduck/scripts/duck-sim` from here. Run `.venv/bin/python -m microduck_adapter serve` here and `.venv/bin/behaviors serve microduck/companion` in the controller checkout. Stop the controller and adapter before running `../microduck/scripts/duck-sim down`.

The adapter connects to `~/.cache/duck-sim/duck-a.sock`. The simulator uses port 7801 internally. The adapter and Studio use loopback ports 8764 and 8765 respectively. Restart both if the simulator restarts. Avoid driving the same duck from other clients during Studio runs.

## Verify

From here, run `.venv/bin/python -m unittest discover -s tests`. To refresh the inventory after a change:

```bash
.venv/bin/python -m microduck_adapter check --output "$controller/profiles/microduck/companion.manifest.json"
```
