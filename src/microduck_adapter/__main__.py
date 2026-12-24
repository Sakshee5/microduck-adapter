"""Run from the adapter checkout with python -m microduck_adapter."""

import argparse

from behavior_adapter import RobotServer, write_manifest

from .audio import AudioProvider
from .camera import CameraProvider
from .provider import DuckProvider


class SimulatorServer(RobotServer):
    # A fast relaunch can leave the previous controller connection in TIME_WAIT.
    allow_reuse_address = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("serve", "check"))
    parser.add_argument("--config", choices=("companion", "soccer"), default="companion")
    parser.add_argument("--port", type=int, default=8764)
    parser.add_argument("--output", help="Manifest file for check")
    args = parser.parse_args()
    soccer = args.config == "soccer"
    providers = [DuckProvider(soccer=soccer), CameraProvider()]
    if not soccer:
        providers.append(AudioProvider())
    if args.command == "check":
        write_manifest(args.output, "microduck", args.config, providers)
        return
    from .skills import prepare

    if not soccer:
        prepare()

    with SimulatorServer("microduck", providers, port=args.port, config=args.config) as server:
        print(f"READY microduck/{args.config} on {server.server_address}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
