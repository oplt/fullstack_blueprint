"""Fail early if development HTTP ports are already in use."""

import socket
import sys


def main() -> int:
    for raw_port in sys.argv[1:]:
        port = int(raw_port)
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.bind(("127.0.0.1", port))
        except OSError as exc:
            print(f"Development port {port} is unavailable: {exc}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
