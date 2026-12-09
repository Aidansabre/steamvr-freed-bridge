#!/usr/bin/env python3
"""
FreeD test sender - verify an Unreal setup with no hardware.
============================================================
Sends an orbiting virtual camera so you can confirm the Live Link FreeD
connection works before involving SteamVR or a tracker.

    python freed_test_sender.py                 # orbit, to localhost:40000
    python freed_test_sender.py --ip 192.168.1.100

The encoder lives in `freed.py`. This file used to carry its own copy, which
meant a protocol fix in one place silently missed the other.
"""

from __future__ import annotations

import argparse
import math
import socket
import sys
import time

import freed


def main() -> int:
    parser = argparse.ArgumentParser(
        description="FreeD test sender - orbiting virtual camera")
    parser.add_argument("--ip", default="127.0.0.1", help="UE machine IP")
    parser.add_argument("--port", type=int, default=40000, help="UE port")
    parser.add_argument("--hz", type=float, default=30.0, help="Send rate")
    parser.add_argument("--camera-id", type=int, default=1, help="FreeD camera ID")
    parser.add_argument("--radius", type=float, default=2000.0, help="Orbit radius, mm")
    parser.add_argument("--height", type=float, default=1500.0, help="Height, mm")
    parser.add_argument("--speed", type=float, default=0.1, help="Orbit, rev/sec")
    parser.add_argument(
        "--map", default=",".join(freed.DEFAULT_POSITION_MAP), dest="position_map",
        help="Which signed axis feeds each position field, comma separated, "
             "e.g. '+z,+x,-y' (default: +x,+y,+z)")
    args = parser.parse_args()

    if args.hz <= 0:
        print("ERROR: --hz must be greater than zero")
        return 1

    try:
        position_map = freed.normalise_position_map(args.position_map.split(","))
    except ValueError as exc:
        print(f"ERROR: --map {exc}")
        return 1

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    interval = 1.0 / args.hz
    # Print roughly twice a second regardless of send rate. The old code used a
    # modulo of int(hz * 2), which divided by zero below 0.5 Hz.
    print_interval = 0.5

    print(f"[Test] Sending to {args.ip}:{args.port} at {args.hz:g} Hz")
    print(f"[Test] Camera ID {args.camera_id}, map {','.join(position_map)}")
    print(f"[Test] Orbit radius {args.radius:g}mm, height {args.height:g}mm, "
          f"{args.speed:g} rev/s")
    print("[Test] Ctrl+C to stop.\n")

    start = time.perf_counter()
    next_frame = start
    last_print = 0.0
    count = 0

    try:
        while True:
            elapsed = time.perf_counter() - start
            angle = elapsed * args.speed * 2.0 * math.pi

            x_mm = args.radius * math.cos(angle)
            y_mm = args.radius * math.sin(angle)
            z_mm = args.height

            # Face the centre of the orbit. wrap_deg keeps this inside the
            # signed 24-bit angle field; without it the value saturated past
            # 256 degrees and the camera snapped around after ~2 seconds.
            pan_deg = freed.wrap_deg(math.degrees(angle) + 180.0)
            tilt_deg = -15.0
            roll_deg = 0.0

            sock.sendto(
                freed.encode(
                    camera_id=args.camera_id,
                    pan_deg=pan_deg, tilt_deg=tilt_deg, roll_deg=roll_deg,
                    x_mm=x_mm, y_mm=y_mm, z_mm=z_mm,
                    position_map=position_map,
                ),
                (args.ip, args.port),
            )
            count += 1

            if elapsed - last_print >= print_interval:
                last_print = elapsed
                print(f"  pan={pan_deg:+8.2f} tilt={tilt_deg:+7.2f}  "
                      f"X={x_mm:+9.1f} Y={y_mm:+9.1f} Z={z_mm:+9.1f} mm  "
                      f"({count} sent)")

            next_frame += interval
            slack = next_frame - time.perf_counter()
            if slack > 0:
                time.sleep(slack)
            elif slack < -interval:
                next_frame = time.perf_counter()

    except KeyboardInterrupt:
        print(f"\n[Test] Done. Sent {count} packets.")
    finally:
        sock.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
