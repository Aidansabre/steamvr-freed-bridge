#!/usr/bin/env python3
"""
Pose maths and the SteamVR interface.
=====================================
Everything here works in plain Python floats. There is no numpy dependency;
the matrices are 3x3 and the loop runs at 90 Hz, so the cost is irrelevant and
the install stays small.

COORDINATE FRAMES
    SteamVR is right-handed and Y-up:  X right, Y up, Z toward the user (back).
    FreeD is right-handed and Z-up:    X forward, Y left, Z up.

    The FreeD frame puts forward on X because that is what the intrinsic Z-Y-X
    (pan, tilt, roll) extraction assumes. Put forward on Y instead and tilt and
    roll swap channels.

    One basis change converts between them, and every later step happens in the
    Z-up frame. That matters: the original code extracted Euler angles with the
    standard Z-Y-X formulas while still in SteamVR's Y-up frame, which silently
    permuted pan, tilt and roll. Rotating about the up axis came out as tilt.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

Vec3 = Tuple[float, float, float]
Mat3 = List[List[float]]

# Basis change from SteamVR (Y-up) to FreeD (Z-up).
#   freed_x = -svr_z   (forward; SteamVR's Z points backward)
#   freed_y = -svr_x   (left;    SteamVR's X points right)
#   freed_z =  svr_y   (up)
# Determinant is +1, so handedness is preserved.
#
# Verified by construction: feeding this a pure rotation about SteamVR's up
# axis yields pan alone, about its right axis yields tilt alone, and about its
# forward axis yields roll alone.
SVR_TO_ZUP: Mat3 = [
    [0.0, 0.0, -1.0],
    [-1.0, 0.0, 0.0],
    [0.0, 1.0, 0.0],
]


# ---------------------------------------------------------------------------
# 3x3 matrix helpers
# ---------------------------------------------------------------------------

def mat3_identity() -> Mat3:
    return [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]


def mat3_mul(a: Mat3, b: Mat3) -> Mat3:
    return [
        [sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)]
        for i in range(3)
    ]


def mat3_transpose(m: Mat3) -> Mat3:
    return [[m[j][i] for j in range(3)] for i in range(3)]


def mat3_apply(m: Mat3, v: Sequence[float]) -> Vec3:
    return (
        m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2],
        m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
        m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2],
    )


def euler_to_mat3(pan_deg: float, tilt_deg: float, roll_deg: float) -> Mat3:
    """
    Build a rotation matrix from pan/tilt/roll in the Z-up frame.

    Convention is intrinsic Z-Y-X: pan about Z (up), then tilt about the new Y,
    then roll about the new X. This is the exact inverse of
    `extract_pan_tilt_roll`, so the two round-trip.
    """
    cp, sp = math.cos(math.radians(pan_deg)), math.sin(math.radians(pan_deg))
    ct, st = math.cos(math.radians(tilt_deg)), math.sin(math.radians(tilt_deg))
    cr, sr = math.cos(math.radians(roll_deg)), math.sin(math.radians(roll_deg))
    return [
        [cp * ct, cp * st * sr - sp * cr, cp * st * cr + sp * sr],
        [sp * ct, sp * st * sr + cp * cr, sp * st * cr - cp * sr],
        [-st, ct * sr, ct * cr],
    ]


def extract_pan_tilt_roll(m: Mat3) -> Tuple[float, float, float]:
    """
    Extract pan, tilt and roll in degrees from a Z-up rotation matrix.

    Pan is rotation about Z (the up axis), tilt about Y, roll about X. The
    caller must already have converted into the Z-up frame; applying this to a
    Y-up matrix is precisely the bug this rewrite fixes.
    """
    cos_tilt = math.sqrt(m[0][0] * m[0][0] + m[1][0] * m[1][0])

    if cos_tilt < 1e-6:
        # Gimbal lock: pointing straight up or straight down. Roll and pan
        # become degenerate, so pin roll to zero and put it all in pan.
        pan = math.atan2(-m[0][1], m[1][1])
        tilt = math.atan2(-m[2][0], cos_tilt)
        roll = 0.0
    else:
        pan = math.atan2(m[1][0], m[0][0])
        tilt = math.atan2(-m[2][0], cos_tilt)
        roll = math.atan2(m[2][1], m[2][2])

    return math.degrees(pan), math.degrees(tilt), math.degrees(roll)


def openvr_matrix_to_pose(mat) -> Tuple[Mat3, Vec3]:
    """Split an OpenVR HmdMatrix34_t into a rotation matrix and a translation."""
    rotation = [[float(mat[i][j]) for j in range(3)] for i in range(3)]
    translation = (float(mat[0][3]), float(mat[1][3]), float(mat[2][3]))
    return rotation, translation


def yaw_only(m: Mat3) -> Mat3:
    """
    Reduce a Z-up rotation to its pan component.

    Used when capturing a zero pose: you want the stage's heading defined by
    where the camera was pointing, but you do not want a camera that happened
    to be tilted at capture time to redefine which way is level.
    """
    pan, _, _ = extract_pan_tilt_roll(m)
    return euler_to_mat3(pan, 0.0, 0.0)


# ---------------------------------------------------------------------------
# The pose pipeline
# ---------------------------------------------------------------------------

@dataclass
class ZeroPose:
    """A captured origin, stored in the Z-up frame."""
    position_m: Vec3 = (0.0, 0.0, 0.0)
    rotation: Mat3 = field(default_factory=mat3_identity)


@dataclass
class PoseResult:
    """Everything the UI and the encoder need for one frame."""
    raw_position_mm: Vec3        # after basis change, before any offset
    raw_angles_deg: Vec3         # pan, tilt, roll before any offset
    position_mm: Vec3            # final, after mount/nodal/zero
    angles_deg: Vec3             # final pan, tilt, roll


def process_pose(
    rotation_svr: Mat3,
    translation_svr: Vec3,
    nodal_offset_mm: Vec3 = (0.0, 0.0, 0.0),
    mount_rotation_deg: Vec3 = (0.0, 0.0, 0.0),
    zero: Optional[ZeroPose] = None,
    zero_position: bool = True,
    zero_height: bool = False,
    zero_yaw: bool = True,
) -> PoseResult:
    """
    Turn a raw SteamVR pose into the values that go on the wire.

    The order of operations is deliberate:

      1. Basis change into the Z-up FreeD frame.
      2. Mounting rotation, correcting a tracker not mounted square to the
         camera body. Applied on the right, so it is a rotation in the
         tracker's own frame.
      3. Nodal point offset, rotated into world space by the corrected
         orientation. This moves the reported point from the tracker's origin
         to the camera's entrance pupil, which is what stops the virtual
         camera swinging around the wrong pivot during a pan.
      4. Zero point, subtracting the captured origin.

    The nodal offset must come after the mounting rotation. Applying it first
    would push the sensor along the tracker's skewed axes rather than the
    camera's, which is the whole error it exists to remove.
    """
    basis = SVR_TO_ZUP
    basis_t = mat3_transpose(basis)

    # 1. Into the Z-up frame.
    rotation = mat3_mul(mat3_mul(basis, rotation_svr), basis_t)
    position = mat3_apply(basis, translation_svr)

    raw_position_mm = tuple(v * 1000.0 for v in position)
    raw_angles_deg = extract_pan_tilt_roll(rotation)

    # 2. Mounting rotation.
    if any(mount_rotation_deg):
        rotation = mat3_mul(rotation, euler_to_mat3(*mount_rotation_deg))

    # 3. Nodal point offset, expressed in metres in the camera's frame.
    if any(nodal_offset_mm):
        offset_m = tuple(v / 1000.0 for v in nodal_offset_mm)
        shifted = mat3_apply(rotation, offset_m)
        position = (
            position[0] + shifted[0],
            position[1] + shifted[1],
            position[2] + shifted[2],
        )

    # 4. Zero point.
    if zero is not None:
        if zero_yaw:
            inverse = mat3_transpose(zero.rotation)
            position = mat3_apply(inverse, position)
            origin = mat3_apply(inverse, zero.position_m)
            rotation = mat3_mul(inverse, rotation)
        else:
            origin = zero.position_m

        position = (
            position[0] - (origin[0] if zero_position else 0.0),
            position[1] - (origin[1] if zero_position else 0.0),
            position[2] - (origin[2] if zero_height else 0.0),
        )

    return PoseResult(
        raw_position_mm=raw_position_mm,
        raw_angles_deg=raw_angles_deg,
        position_mm=tuple(v * 1000.0 for v in position),
        angles_deg=extract_pan_tilt_roll(rotation),
    )


def capture_zero(
    rotation_svr: Mat3,
    translation_svr: Vec3,
    nodal_offset_mm: Vec3 = (0.0, 0.0, 0.0),
    mount_rotation_deg: Vec3 = (0.0, 0.0, 0.0),
) -> ZeroPose:
    """
    Capture the current pose as the origin.

    The offsets are applied first, so the origin lands on the camera's sensor
    rather than on the tracker puck. Only the yaw component of the orientation
    is kept, so a camera that was tilted when you pressed the button does not
    redefine level.
    """
    basis = SVR_TO_ZUP
    rotation = mat3_mul(mat3_mul(basis, rotation_svr), mat3_transpose(basis))
    position = mat3_apply(basis, translation_svr)

    if any(mount_rotation_deg):
        rotation = mat3_mul(rotation, euler_to_mat3(*mount_rotation_deg))

    if any(nodal_offset_mm):
        offset_m = tuple(v / 1000.0 for v in nodal_offset_mm)
        shifted = mat3_apply(rotation, offset_m)
        position = (
            position[0] + shifted[0],
            position[1] + shifted[1],
            position[2] + shifted[2],
        )

    return ZeroPose(position_m=position, rotation=yaw_only(rotation))
