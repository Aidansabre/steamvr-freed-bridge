#!/usr/bin/env python3
"""
SteamVR Vive Tracker -> Unreal Engine bridge (FreeD protocol).
==============================================================
Reads tracker poses from SteamVR and streams them to Unreal Engine's built-in
Live Link FreeD source over UDP. No custom UE plugin required.

    python bridge.py                 # stream, with the browser UI on :8765
    python bridge.py --list          # show SteamVR devices and exit
    python bridge.py --no-ui         # stream only, no web server

Open http://127.0.0.1:8765 to set the nodal point offset, mounting rotation and
zero point live, and to watch what is actually going on the wire.
"""

from __future__ import annotations

import argparse
import socket
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import freed
import steamvr
import tracking
from config import BridgeConfig, ConfigStore


def _enable_high_resolution_timer() -> bool:
    """
    Ask Windows for 1 ms timer granularity.

    Without this the scheduler's default period is about 15.6 ms, so a 90 Hz
    loop (11.1 ms) cannot hold its rate no matter how the sleep is written.
    Returns False anywhere that is not Windows.
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        ctypes.windll.winmm.timeBeginPeriod(1)
        return True
    except Exception:
        return False


def _disable_high_resolution_timer() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.winmm.timeEndPeriod(1)
    except Exception:
        pass


@dataclass
class BridgeState:
    """
    Everything the browser UI reads. Guarded by its own lock.

    Kept separate from BridgeConfig because this is observed output, whereas
    the config is user input. They change on different threads for different
    reasons and conflating them makes the locking harder to reason about.
    """
    lock: threading.Lock = field(default_factory=threading.Lock)

    connected: bool = False
    status: str = "starting"
    tracker_index: Optional[int] = None
    tracker_serial: str = ""
    devices: List[Dict[str, Any]] = field(default_factory=list)

    pose: Optional[tracking.PoseResult] = None
    tracking_ok: bool = False

    packets_sent: int = 0
    frames_dropped: int = 0
    actual_hz: float = 0.0
    last_error: str = ""

    zero: Optional[tracking.ZeroPose] = None

    def snapshot(self) -> Dict[str, Any]:
        with self.lock:
            pose = self.pose
            return {
                "connected": self.connected,
                "status": self.status,
                "tracker_index": self.tracker_index,
                "tracker_serial": self.tracker_serial,
                "devices": list(self.devices),
                "tracking_ok": self.tracking_ok,
                "packets_sent": self.packets_sent,
                "frames_dropped": self.frames_dropped,
                "actual_hz": round(self.actual_hz, 1),
                "last_error": self.last_error,
                "zeroed": self.zero is not None,
                "raw_position_mm": list(pose.raw_position_mm) if pose else None,
                "raw_angles_deg": list(pose.raw_angles_deg) if pose else None,
                "position_mm": list(pose.position_mm) if pose else None,
                "angles_deg": list(pose.angles_deg) if pose else None,
            }


def apply_rotation_inversions(config: BridgeConfig, angles):
    """
    Flip the sign of any rotation channel that reads backwards in Unreal.

    Translation has no equivalent here: its signs live in `position_map`,
    which picks a signed source axis for each position field.
    """
    pan, tilt, roll = angles
    return (
        -pan if config.invert_pan else pan,
        -tilt if config.invert_tilt else tilt,
        -roll if config.invert_roll else roll,
    )


class Bridge:
    """Owns the SteamVR connection, the send loop and the shared state."""

    def __init__(self, store: ConfigStore, simulate: bool = False):
        self.store = store
        self.state = BridgeState()
        self.simulate = simulate
        self.steamvr = (steamvr.SimulatedInterface() if simulate
                        else steamvr.SteamVRInterface())
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.running = False
        self._last_pose = None
        # One pending slot rather than two flags, so the most recent request
        # wins. With separate events, a clear and a re-zero arriving inside the
        # same frame were applied in a fixed order and the clear was silently
        # overridden.
        self._pending_lock = threading.Lock()
        self._pending_zero_action = None      # None | "capture" | "clear"

    # -- control surface used by the web UI ---------------------------------

    def request_rezero(self) -> None:
        with self._pending_lock:
            self._pending_zero_action = "capture"

    def request_clear_zero(self) -> None:
        with self._pending_lock:
            self._pending_zero_action = "clear"

    def _take_pending_zero_action(self):
        with self._pending_lock:
            action = self._pending_zero_action
            self._pending_zero_action = None
            return action

    # -- lifecycle ----------------------------------------------------------

    def connect(self) -> None:
        self.steamvr.connect()
        devices = self.steamvr.list_devices()

        config = self.store.current
        index = config.tracker_index
        if index is None:
            trackers = self.steamvr.get_trackers()
            if not trackers:
                raise RuntimeError(
                    "no Vive Trackers found. Check they are powered on and "
                    "showing green in SteamVR, or pass --tracker-id to use "
                    "another device such as a controller."
                )
            index = trackers[0]["index"]
        elif index not in {d["index"] for d in devices}:
            raise RuntimeError(f"device index {index} not found in SteamVR")

        serial = next(
            (d["serial"] for d in devices if d["index"] == index), "unknown"
        )

        with self.state.lock:
            self.state.connected = True
            self.state.status = "tracking"
            self.state.devices = devices
            self.state.tracker_index = index
            self.state.tracker_serial = serial

    def run(self) -> None:
        self.running = True
        hires = _enable_high_resolution_timer()
        if hires:
            print("[Timing] Windows timer resolution set to 1 ms.")

        try:
            self._loop()
        finally:
            _disable_high_resolution_timer()
            self.stop()

    def _loop(self) -> None:
        next_frame = time.perf_counter()
        window_start = next_frame
        window_frames = 0

        while self.running:
            config = self.store.current
            interval = 1.0 / config.rate_hz

            self._tick(config)

            # Rate accounting over a one second window.
            window_frames += 1
            now = time.perf_counter()
            if now - window_start >= 1.0:
                with self.state.lock:
                    self.state.actual_hz = window_frames / (now - window_start)
                window_start = now
                window_frames = 0

            # Deadline pacing. Advancing an absolute deadline rather than
            # sleeping for a computed remainder stops the loop drifting late
            # by however long each frame's work took.
            next_frame += interval
            slack = next_frame - time.perf_counter()
            if slack > 0:
                time.sleep(slack)
            elif slack < -interval:
                # Fell more than a whole frame behind; resynchronise instead of
                # trying to catch up with a burst of packets.
                next_frame = time.perf_counter()

    def _tick(self, config: BridgeConfig) -> None:
        index = self.state.tracker_index
        if index is None:
            return

        self.steamvr.update_poses()
        raw = self.steamvr.get_pose(index)

        if raw is None:
            with self.state.lock:
                self.state.tracking_ok = False
                self.state.frames_dropped += 1
                self.state.status = "tracking lost"
            # Hold the last good pose rather than sending zeros, which would
            # snap the virtual camera to the origin every time the tracker is
            # briefly occluded.
            if self._last_pose is None:
                return
            rotation, translation = self._last_pose
        else:
            rotation, translation = raw
            self._last_pose = raw
            with self.state.lock:
                self.state.tracking_ok = True
                self.state.status = "tracking"

        action = self._take_pending_zero_action()
        if action == "clear":
            with self.state.lock:
                self.state.zero = None
        elif action == "capture":
            captured = tracking.capture_zero(
                rotation, translation,
                nodal_offset_mm=config.nodal_offset_mm,
                mount_rotation_deg=config.mount_rotation_deg,
            )
            with self.state.lock:
                self.state.zero = captured

        with self.state.lock:
            zero = self.state.zero

        pose = tracking.process_pose(
            rotation, translation,
            nodal_offset_mm=config.nodal_offset_mm,
            mount_rotation_deg=config.mount_rotation_deg,
            zero=zero,
            zero_position=config.zero_position,
            zero_height=config.zero_height,
            zero_yaw=config.zero_yaw,
        )

        angles = apply_rotation_inversions(config, pose.angles_deg)
        position = pose.position_mm

        packet = freed.encode(
            camera_id=config.camera_id,
            pan_deg=angles[0], tilt_deg=angles[1], roll_deg=angles[2],
            x_mm=position[0], y_mm=position[1], z_mm=position[2],
            zoom=config.zoom, focus=config.focus,
            position_map=config.position_map,
        )

        try:
            self.sock.sendto(packet, (config.ue_ip, config.ue_port))
            sent = True
            error = ""
        except OSError as exc:
            sent = False
            error = str(exc)

        with self.state.lock:
            self.state.pose = pose
            if sent:
                self.state.packets_sent += 1
            else:
                self.state.last_error = error

    def stop(self) -> None:
        self.running = False
        try:
            self.sock.close()
        except OSError:
            pass
        self.steamvr.shutdown()
        with self.state.lock:
            self.state.connected = False
            self.state.status = "stopped"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="SteamVR Vive Tracker -> Unreal Engine FreeD bridge",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Unreal Engine setup (no extra plugin needed):
  1. Enable the "Live Link" and "Live Link FreeD" plugins, restart the editor
  2. Window -> Live Link -> + Source -> FreeD
  3. IP 0.0.0.0, port 40000
  4. A subject named "Camera <id>" appears once data flows
  5. Add a Live Link Controller component to your actor and set the subject
""",
    )
    parser.add_argument("--ue-ip", default="127.0.0.1", help="UE machine IP")
    parser.add_argument("--ue-port", type=int, default=40000, help="UDP port for FreeD")
    parser.add_argument("--hz", type=float, default=90.0, help="Update rate")
    parser.add_argument("--camera-id", type=int, default=1, help="FreeD camera ID, 1-255")
    parser.add_argument("--tracker-id", type=int, default=None, help="SteamVR device index")
    parser.add_argument("--list", action="store_true", help="List devices and exit")
    parser.add_argument(
        "--simulate", action="store_true",
        help="Drive from a simulated orbiting tracker instead of SteamVR. "
             "Lets you set up Unreal and tune the UI with no hardware.")
    parser.add_argument("--no-ui", action="store_true", help="Do not start the web UI")
    parser.add_argument("--web-port", type=int, default=8765, help="Browser UI port")
    parser.add_argument(
        "--web-bind", default="127.0.0.1",
        help="Interface for the browser UI. Defaults to loopback only; pass "
             "0.0.0.0 to reach it from a tablet on the stage network.")
    parser.add_argument(
        "--config", default=None,
        help="Load settings from a JSON file written by the UI")
    return parser


def main() -> int:
    args = build_parser().parse_args()

    if args.list:
        if args.simulate:
            print(steamvr.format_device_table(
                steamvr.SimulatedInterface().list_devices()))
            return 0
        if not steamvr.available():
            print(f"ERROR: {steamvr.import_error()}")
            return 1
        interface = steamvr.SteamVRInterface()
        try:
            interface.connect()
        except steamvr.OpenVRUnavailable as exc:
            print(f"ERROR: {exc}")
            return 1
        print(steamvr.format_device_table(interface.list_devices()))
        interface.shutdown()
        return 0

    store = ConfigStore(BridgeConfig(
        ue_ip=args.ue_ip,
        ue_port=args.ue_port,
        rate_hz=args.hz,
        camera_id=args.camera_id,
        tracker_index=args.tracker_id,
    ))

    if args.config:
        from pathlib import Path
        if store.load(Path(args.config)):
            print(f"[Config] Loaded {args.config}")

    bridge = Bridge(store, simulate=args.simulate)
    if args.simulate:
        print("[Mode]   Simulated tracker. No SteamVR connection.")

    try:
        bridge.connect()
    except (steamvr.OpenVRUnavailable, RuntimeError) as exc:
        print(f"ERROR: {exc}")
        return 1

    devices = bridge.state.devices
    print(steamvr.format_device_table(devices))
    print()

    config = store.current
    print(f"[Config] Tracker index {bridge.state.tracker_index} "
          f"({bridge.state.tracker_serial})")
    print(f"[Config] FreeD camera ID {config.camera_id} "
          f"-> {config.ue_ip}:{config.ue_port} at {config.rate_hz:g} Hz")

    if not args.no_ui:
        import web_ui
        try:
            server = web_ui.start(bridge, args.web_bind, args.web_port)
        except web_ui.PortInUse as exc:
            # Do not take the stream down with the UI. A bridge with no control
            # page still feeds Unreal; a bridge that exited feeds nothing.
            print(f"[UI]     NOT STARTED: {exc}")
            print("[UI]     Continuing to stream without the control page.")
        else:
            host = ("127.0.0.1" if args.web_bind in ("127.0.0.1", "localhost")
                    else args.web_bind)
            print(f"[UI]     http://{host}:{server.server_address[1]}")
            if args.web_bind not in ("127.0.0.1", "localhost"):
                print("[UI]     Reachable from the network. This control "
                      "surface has no authentication.")

    print("\n[Bridge] Streaming. Ctrl+C to stop.\n")

    try:
        bridge.run()
    except KeyboardInterrupt:
        print("\n[Bridge] Stopped by user.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
