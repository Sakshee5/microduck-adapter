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
    parser.add_argument("--port", type=int, default=8764)
    parser.add_argument("--output", help="Manifest file for check")
    args = parser.parse_args()
    providers = [DuckProvider(), CameraProvider(), AudioProvider()]
    if args.command == "check":
        write_manifest(args.output, "microduck", "companion", providers)
        return
    from .skills import prepare

    prepare()

    with SimulatorServer("microduck", providers, port=args.port, config="companion") as server:
        print(f"READY microduck/companion on {server.server_address}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
