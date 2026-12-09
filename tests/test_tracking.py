"""Pose maths: the axis fix, the nodal offset and the zero point."""

import math
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tracking


def rot_x(deg):
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return [[1, 0, 0], [0, c, -s], [0, s, c]]


def rot_y(deg):
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return [[c, 0, s], [0, 1, 0], [-s, 0, c]]


def rot_z(deg):
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return [[c, -s, 0], [s, c, 0], [0, 0, 1]]


IDENTITY = tracking.mat3_identity()


# -- the mislabelled rotation bug -------------------------------------------

def test_each_physical_rotation_lands_on_exactly_one_channel():
    """
    Regression test for the cyclic mislabelling.

    Previously a rotation about SteamVR's up axis came out as tilt, about its
    depth axis as pan, and about its right axis as roll, so panning the real
    camera tilted the virtual one.
    """
    cases = [
        ("up axis is pan", rot_y(30), 0),
        ("right axis is tilt", rot_x(30), 1),
        ("forward axis is roll", rot_z(30), 2),
    ]
    for label, rotation, expected_channel in cases:
        angles = tracking.process_pose(rotation, (0, 0, 0)).angles_deg
        moved = [i for i, v in enumerate(angles) if abs(v) > 1e-6]
        assert moved == [expected_channel], f"{label}: got {angles}"
        assert abs(angles[expected_channel]) == pytest.approx(30.0, abs=1e-6)


def test_euler_round_trips_through_the_matrix():
    for angles in [(0, 0, 0), (30, 0, 0), (0, 20, 0), (0, 0, -45),
                   (120, -35, 80), (-179, 12, 3)]:
        matrix = tracking.euler_to_mat3(*angles)
        recovered = tracking.extract_pan_tilt_roll(matrix)
        for got, want in zip(recovered, angles):
            assert got == pytest.approx(want, abs=1e-6)


def test_gimbal_lock_does_not_produce_nan():
    for tilt in (90.0, -90.0):
        angles = tracking.extract_pan_tilt_roll(tracking.euler_to_mat3(0, tilt, 0))
        assert all(math.isfinite(v) for v in angles)
        assert angles[1] == pytest.approx(tilt, abs=1e-4)


def test_basis_change_maps_position_axes():
    """SteamVR right/up/back becomes FreeD forward/left/up."""
    result = tracking.process_pose(IDENTITY, (1.0, 2.0, 3.0))
    forward, left, up = result.position_mm
    assert forward == pytest.approx(-3000.0)   # 3m back is 3m of negative forward
    assert left == pytest.approx(-1000.0)      # 1m right is 1m of negative left
    assert up == pytest.approx(2000.0)


# -- nodal point offset -----------------------------------------------------

def test_offset_is_applied_in_the_cameras_frame():
    """With the camera panned 90 degrees, a forward offset points left."""
    result = tracking.process_pose(rot_y(90), (0, 0, 0),
                                   nodal_offset_mm=(100.0, 0.0, 0.0))
    forward, left, up = result.position_mm
    assert forward == pytest.approx(0.0, abs=1e-6)
    assert left == pytest.approx(100.0, abs=1e-6)
    assert up == pytest.approx(0.0, abs=1e-6)


def test_offset_removes_parallax_when_panning_about_the_sensor():
    """
    The property the whole feature exists for.

    A rig panning about its sensor swings the tracker through an arc. With the
    offset set correctly the reported sensor position must not move at all.
    """
    radius_m = 0.100
    offset_mm = (100.0, 0.0, 0.0)

    drift = 0.0
    for pan in range(0, 360, 15):
        a = math.radians(pan)
        tracker = (radius_m * math.sin(a), 0.0, radius_m * math.cos(a))
        result = tracking.process_pose(rot_y(pan), tracker,
                                       nodal_offset_mm=offset_mm)
        drift = max(drift, math.dist(result.position_mm, (0.0, 0.0, 0.0)))
        # The raw tracker really is sweeping a 100mm-radius arc, so a pass
        # here is not the trivial consequence of nothing moving.
        raw_radius = math.dist(result.raw_position_mm, (0.0, 0.0, 0.0))
        assert raw_radius == pytest.approx(100.0, abs=1e-6)

    assert drift < 1e-9, f"sensor drifted {drift} mm across the pan"


def test_zero_offset_changes_nothing():
    result = tracking.process_pose(rot_y(37), (0.4, 1.2, -0.8))
    assert result.position_mm == pytest.approx(result.raw_position_mm)
    assert result.angles_deg == pytest.approx(result.raw_angles_deg)


# -- mounting rotation ------------------------------------------------------

def test_mount_rotation_cancels_a_skewed_tracker():
    """A tracker mounted 10 degrees off can be corrected back to square."""
    skewed = tracking.mat3_mul(rot_y(45), rot_z(10))
    uncorrected = tracking.process_pose(skewed, (0, 0, 0)).angles_deg
    assert abs(uncorrected[2]) > 1.0     # roll is visibly wrong

    corrected = tracking.process_pose(
        skewed, (0, 0, 0), mount_rotation_deg=(0.0, 0.0, 10.0)).angles_deg
    assert corrected[0] == pytest.approx(45.0, abs=1e-6)
    assert corrected[2] == pytest.approx(0.0, abs=1e-6)


def test_offset_follows_the_mount_correction():
    """
    The offset must be applied after the mounting rotation, along the camera's
    corrected axes rather than the tracker's skewed ones.
    """
    skew = (0.0, 0.0, 0.0)
    straight = tracking.process_pose(
        rot_y(90), (0, 0, 0), nodal_offset_mm=(100.0, 0, 0),
        mount_rotation_deg=skew).position_mm
    turned = tracking.process_pose(
        rot_y(90), (0, 0, 0), nodal_offset_mm=(100.0, 0, 0),
        mount_rotation_deg=(90.0, 0.0, 0.0)).position_mm
    assert straight != pytest.approx(turned)


# -- zero point -------------------------------------------------------------

def test_rezero_puts_the_camera_at_the_origin():
    rotation, translation = rot_y(37), (1.5, 1.2, -0.8)
    zero = tracking.capture_zero(rotation, translation)
    result = tracking.process_pose(rotation, translation, zero=zero,
                                   zero_position=True, zero_height=True)
    assert result.position_mm == pytest.approx((0.0, 0.0, 0.0), abs=1e-9)
    assert result.angles_deg[0] == pytest.approx(0.0, abs=1e-9)


def test_rezero_keeps_height_by_default():
    """Floor level normally comes from SteamVR room setup, not the capture."""
    rotation, translation = IDENTITY, (1.0, 1.6, -2.0)
    zero = tracking.capture_zero(rotation, translation)
    result = tracking.process_pose(rotation, translation, zero=zero)
    assert result.position_mm[2] == pytest.approx(1600.0)


def test_rezero_captures_heading_only_not_tilt():
    """
    A camera that happened to be tilted when the button was pressed must not
    redefine which way is level.
    """
    tilted = tracking.mat3_mul(rot_y(20), rot_x(15))
    zero = tracking.capture_zero(tilted, (0, 0, 0))
    result = tracking.process_pose(tilted, (0, 0, 0), zero=zero)
    pan, tilt, roll = result.angles_deg
    assert pan == pytest.approx(0.0, abs=1e-9)      # heading zeroed
    assert abs(tilt) + abs(roll) > 1.0              # tilt survives


def test_rezero_shifts_a_later_pose_correctly():
    zero = tracking.capture_zero(IDENTITY, (1.0, 0.0, 0.0))
    moved = tracking.process_pose(IDENTITY, (1.5, 0.0, 0.0), zero=zero)
    # Half a metre further right is half a metre of negative "left".
    assert moved.position_mm[1] == pytest.approx(-500.0, abs=1e-6)


def test_zero_capture_accounts_for_the_nodal_offset():
    """The origin should land on the sensor, not on the tracker puck."""
    offset = (100.0, 0.0, 0.0)
    zero = tracking.capture_zero(IDENTITY, (0, 0, 0), nodal_offset_mm=offset)
    result = tracking.process_pose(IDENTITY, (0, 0, 0), nodal_offset_mm=offset,
                                   zero=zero, zero_position=True, zero_height=True)
    assert result.position_mm == pytest.approx((0.0, 0.0, 0.0), abs=1e-9)
