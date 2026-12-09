#!/usr/bin/env python3
"""
FreeD monitor - see what is actually on the wire.
=================================================
Binds a UDP port, decodes every FreeD packet and prints it. This is how you
settle the axis conventions without guessing, and how you tell "the bridge is
sending nothing" apart from "Unreal is not listening".

    python freed_monitor.py                       # listen on 40000
    python freed_monitor.py --port 40000 --forward 127.0.0.1:40001

`--forward` relays each packet onward after decoding it, so you can sit between
the bridge and Unreal and watch the stream without breaking the live link.
"""

from __future__ import annotations

import argparse
import signal
import socket
import sys
import time

import freed


def parse_endpoint(text: str) -> tuple:
    host, _, port = text.rpartition(":")
    if not host or not port.isdigit():
        raise argparse.ArgumentTypeError(
            f"expected host:port, got {text!r}")
    return (host, int(port))


class _Terminated(Exception):
    """Raised on SIGTERM so a scripted run still prints its summary."""


def _install_sigterm_handler() -> None:
    def handler(signum, frame):
        raise _Terminated()
    try:
        signal.signal(signal.SIGTERM, handler)
    except (ValueError, AttributeError):
        pass  # not the main thread, or a platform without SIGTERM


def main() -> int:
    _install_sigterm_handler()
    parser = argparse.ArgumentParser(
        description="Receive and decode FreeD packets")
    parser.add_argument("--bind", default="0.0.0.0", help="Interface to listen on")
    parser.add_argument("--port", type=int, default=40000, help="Port to listen on")
    parser.add_argument("--forward", type=parse_endpoint, default=None,
                        metavar="HOST:PORT",
                        help="Relay packets onward after decoding")
    parser.add_argument("--hz", type=float, default=5.0,
                        help="Lines printed per second (default: 5)")
    parser.add_argument("--raw", action="store_true",
                        help="Also print the packet as hex")
    args = parser.parse_args()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    if sys.platform != "win32":
        # Deliberately not set on Windows. There SO_REUSEADDR lets a second
        # process bind a port that is already in use, and the two then split
        # the incoming packets unpredictably. Without it, binding a port that
        # Unreal already holds fails loudly, which is what you want.
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind((args.bind, args.port))
    except OSError as exc:
        print(f"ERROR: cannot bind {args.bind}:{args.port}: {exc}")
        print("  Another process may already be listening, such as Unreal itself.")
        return 1

    relay = socket.socket(socket.AF_INET, socket.SOCK_DGRAM) if args.forward else None

    print(f"[Monitor] Listening on {args.bind}:{args.port}")
    if args.forward:
        print(f"[Monitor] Forwarding to {args.forward[0]}:{args.forward[1]}")
    print("[Monitor] Ctrl+C to stop.\n")
    print(f"{'cam':>4} {'pan':>9} {'tilt':>9} {'roll':>9} "
          f"{'b11-13':>11} {'b14-16':>11} {'b17-19':>11}  "
          f"{'zoom':>5} {'focus':>5}")
    print("     (position fields are labelled by byte offset; what each one "
          "carries is the sender's choice)")

    received = 0
    bad_checksums = 0
    malformed = 0
    last_print = 0.0
    interval = 1.0 / args.hz if args.hz > 0 else 0.0
    first = None

    try:
        while True:
            data, sender = sock.recvfrom(2048)
            received += 1
            if first is None:
                first = time.time()

            if relay is not None:
                relay.sendto(data, args.forward)

            try:
                packet = freed.decode(data)
            except ValueError as exc:
                malformed += 1
                print(f"  malformed packet from {sender[0]}: {exc}")
                continue

            if not packet.checksum_ok:
                bad_checksums += 1

            # A corrupt packet always prints. Rate limiting exists to keep the
            # display readable, not to hide the one line you needed to see.
            now = time.time()
            if now - last_print >= interval or not packet.checksum_ok:
                last_print = now
                flag = "" if packet.checksum_ok else "  <- CHECKSUM FAIL"
                print(f"{packet.camera_id:>4} "
                      f"{packet.pan_deg:>+9.3f} {packet.tilt_deg:>+9.3f} "
                      f"{packet.roll_deg:>+9.3f} "
                      f"{packet.position_mm[0]:>+11.2f} "
                      f"{packet.position_mm[1]:>+11.2f} "
                      f"{packet.position_mm[2]:>+11.2f}  "
                      f"{packet.zoom:>5} {packet.focus:>5}{flag}")
                if args.raw:
                    print(f"     {data.hex(' ')}")

    except (KeyboardInterrupt, _Terminated):
        elapsed = (time.time() - first) if first else 0.0
        rate = received / elapsed if elapsed > 0 else 0.0
        print(f"\n[Monitor] {received} packets in {elapsed:.1f}s ({rate:.1f}/s)")
        if bad_checksums:
            print(f"[Monitor] {bad_checksums} failed checksum")
        if malformed:
            print(f"[Monitor] {malformed} malformed")
        if received and not bad_checksums and not malformed:
            print("[Monitor] All packets well formed.")
    finally:
        sock.close()
        if relay is not None:
            relay.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
