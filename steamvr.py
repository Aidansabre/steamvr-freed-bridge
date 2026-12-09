#!/usr/bin/env python3
"""
SteamVR / OpenVR device interface.
==================================
Kept apart from `tracking.py` on purpose: the pose maths must import and be
testable on a machine with no OpenVR installed, which includes CI and any Mac.
Only this module touches the `openvr` package.
"""

from __future__ import annotations

import math as _math
import time as _time
from typing import Dict, List, Optional, Tuple

import tracking

# Catch every exception, not just ImportError. A present-but-broken openvr
# raises OSError from ctypes when the native library will not load: wrong
# architecture, missing Visual C++ runtime, or a partial install. That should
# degrade to a clear message, not a traceback on startup.
try:
    import openvr
    _IMPORT_ERROR = None
except Exception as exc:  # pragma: no cover - depends on the host
    openvr = None
    _IMPORT_ERROR = exc


class OpenVRUnavailable(RuntimeError):
    """Raised when the openvr package is missing or SteamVR will not start."""


def available() -> bool:
    return openvr is not None


def import_error() -> str:
    """Why openvr is unusable, for display in the CLI and the browser UI."""
    if _IMPORT_ERROR is None:
        return ""
    if isinstance(_IMPORT_ERROR, ImportError):
        return "the 'openvr' package is not installed (pip install openvr)"
    return f"the 'openvr' package failed to load: {_IMPORT_ERROR}"


class SteamVRInterface:
    """Connects to SteamVR and reads tracked device poses."""

    def __init__(self) -> None:
        self.vr_system = None
        self._poses = None

    def connect(self) -> None:
        if openvr is None:
            raise OpenVRUnavailable(import_error())
        try:
            self.vr_system = openvr.init(openvr.VRApplication_Other)
        except Exception as exc:  # openvr raises several unrelated types
            raise OpenVRUnavailable(
                f"could not connect to SteamVR: {exc}\n"
                "  Make sure SteamVR is running."
            ) from exc

    def shutdown(self) -> None:
        if self.vr_system is not None:
            openvr.shutdown()
            self.vr_system = None

    # -- device enumeration -------------------------------------------------

    def _class_name(self, device_class: int) -> str:
        names = {
            openvr.TrackedDeviceClass_HMD: "HMD",
            openvr.TrackedDeviceClass_Controller: "Controller",
            openvr.TrackedDeviceClass_GenericTracker: "Tracker",
            openvr.TrackedDeviceClass_TrackingReference: "Base Station",
            openvr.TrackedDeviceClass_DisplayRedirect: "Display Redirect",
        }
        return names.get(device_class, f"Unknown({device_class})")

    def _string_property(self, index: int, prop) -> str:
        try:
            return self.vr_system.getStringTrackedDeviceProperty(index, prop)
        except Exception:
            return "Unknown"

    def list_devices(self) -> List[Dict]:
        devices = []
        for i in range(openvr.k_unMaxTrackedDeviceCount):
            device_class = self.vr_system.getTrackedDeviceClass(i)
            if device_class == openvr.TrackedDeviceClass_Invalid:
                continue
            devices.append({
                "index": i,
                "class": self._class_name(device_class),
                "class_id": int(device_class),
                "serial": self._string_property(i, openvr.Prop_SerialNumber_String),
                "model": self._string_property(i, openvr.Prop_ModelNumber_String),
                "is_tracker": device_class == openvr.TrackedDeviceClass_GenericTracker,
            })
        return devices

    def get_trackers(self) -> List[Dict]:
        return [d for d in self.list_devices() if d["is_tracker"]]

    # -- poses --------------------------------------------------------------

    def update_poses(self) -> None:
        self._poses = self.vr_system.getDeviceToAbsoluteTrackingPose(
            openvr.TrackingUniverseStanding, 0, openvr.k_unMaxTrackedDeviceCount
        )

    def get_pose(self, device_index: int) -> Optional[Tuple[tracking.Mat3, tracking.Vec3]]:
        """
        Return (rotation, translation) in SteamVR space, or None.

        None means the pose is not currently usable: the device may be out of
        line of sight, asleep, or still initialising. Callers should hold the
        last good frame rather than sending zeros, which would snap the camera
        to the origin.
        """
        if self._poses is None:
            self.update_poses()

        pose = self._poses[device_index]
        if not pose.bPoseIsValid:
            return None
        if not pose.bDeviceIsConnected:
            return None
        if pose.eTrackingResult != openvr.TrackingResult_Running_OK:
            return None

        return tracking.openvr_matrix_to_pose(pose.mDeviceToAbsoluteTracking)


def format_device_table(devices: List[Dict]) -> str:
    """Render the device list as an aligned table."""
    lines = [
        f"{'Idx':<5} {'Class':<16} {'Serial':<26} {'Model'}",
        f"{'-' * 5} {'-' * 16} {'-' * 26} {'-' * 30}",
    ]
    for d in devices:
        marker = "  <- TRACKER" if d["is_tracker"] else ""
        lines.append(
            f"{d['index']:<5} {d['class']:<16} {d['serial']:<26} {d['model']}{marker}"
        )
    return "\n".join(lines)


class SimulatedInterface:
    """
    A stand-in tracker for working without hardware.

    Presents the same surface as SteamVRInterface, driving a slow orbit with a
    gentle tilt so every axis moves. Use it to lay out an Unreal scene, or to
    exercise the browser UI, on a machine that has no SteamVR.
    """

    def __init__(self, period_s: float = 20.0, radius_m: float = 1.5):
        self.period_s = period_s
        self.radius_m = radius_m
        self._start = _time.perf_counter()

    def connect(self) -> None:
        pass

    def shutdown(self) -> None:
        pass

    def list_devices(self) -> List[Dict]:
        return [{
            "index": 0, "class": "Tracker", "class_id": 3,
            "serial": "SIMULATED", "model": "Simulated Tracker",
            "is_tracker": True,
        }]

    def get_trackers(self) -> List[Dict]:
        return self.list_devices()

    def update_poses(self) -> None:
        pass

    def get_pose(self, device_index: int):
        t = _time.perf_counter() - self._start
        angle = 2.0 * _math.pi * (t / self.period_s)

        # Orbit in SteamVR's horizontal plane (X right, Z back), rising and
        # falling slightly so height is not constant either.
        x = self.radius_m * _math.sin(angle)
        z = self.radius_m * _math.cos(angle)
        y = 1.4 + 0.1 * _math.sin(angle * 3.0)

        # Face the centre, with a slow tilt so pan and tilt are separable.
        yaw = angle + _math.pi
        tilt = _math.radians(10.0 * _math.sin(angle * 2.0))

        cy, sy = _math.cos(yaw), _math.sin(yaw)
        ct, st = _math.cos(tilt), _math.sin(tilt)
        rot_yaw = [[cy, 0.0, sy], [0.0, 1.0, 0.0], [-sy, 0.0, cy]]
        rot_tilt = [[1.0, 0.0, 0.0], [0.0, ct, -st], [0.0, st, ct]]

        return tracking.mat3_mul(rot_yaw, rot_tilt), (x, y, z)
