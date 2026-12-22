"""Run from the adapter checkout with python -m microduck_adapter."""

import argparse
from contextlib import nullcontext

from behavior_adapter import RobotServer, write_manifest

from .audio import BrowserAudio
from .provider import DuckProvider


class SimulatorServer(RobotServer):
    # A fast relaunch can leave the previous controller connection in TIME_WAIT.
    allow_reuse_address = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("serve", "check"))
    parser.add_argument("--config", choices=("sim", "companion"), default="sim")
    parser.add_argument("--port", type=int, default=8764)
    parser.add_argument("--viewer-port", type=int, default=8766)
    parser.add_argument("--no-viewer", action="store_true")
    parser.add_argument("--output", help="Manifest file for check")
    args = parser.parse_args()
    port = None if args.no_viewer or args.command == "check" else args.viewer_port
    provider = DuckProvider(port)
    providers = [provider]
    audio = None
    if args.config == "companion":
        audio = BrowserAudio()
        providers.append(audio)
    if args.command == "check":
        write_manifest(args.output, "microduck", args.config, providers)
        return
    from .skills import prepare
    from .viewer import viewer

    prepare()

    with SimulatorServer("microduck", providers, port=args.port, config=args.config) as server, \
            (audio.serve() if audio else nullcontext()), \
            (viewer(port, provider.voice) if port else nullcontext()):
        print(f"READY microduck/{args.config} on {server.server_address}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
