"""Protocol encoder and decoder."""

import math
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import freed


def test_packet_is_29_bytes_with_d1_header():
    packet = freed.encode(1, 0, 0, 0, 0, 0, 0)
    assert len(packet) == freed.PACKET_SIZE
    assert packet[0] == 0xD1
    assert packet[1] == 1


def test_checksum_matches_spec():
    packet = freed.encode(7, 12.5, -30.0, 4.0, 100.0, -250.0, 1800.0)
    expected = (0x40 - sum(packet[0:28])) & 0xFF
    assert packet[28] == expected
    assert freed.decode(packet).checksum_ok


def test_corrupted_packet_fails_checksum():
    packet = bytearray(freed.encode(1, 10.0, 0, 0, 0, 0, 0))
    packet[3] ^= 0xFF
    assert not freed.decode(bytes(packet)).checksum_ok


def test_round_trip_through_decoder():
    values = dict(camera_id=42, pan_deg=91.125, tilt_deg=-12.5, roll_deg=3.25,
                  x_mm=1234.5, y_mm=-6789.25, z_mm=1500.0, zoom=2048, focus=1024)
    decoded = freed.decode(freed.encode(**values))

    assert decoded.camera_id == 42
    assert decoded.pan_deg == pytest.approx(91.125, abs=1e-4)
    assert decoded.tilt_deg == pytest.approx(-12.5, abs=1e-4)
    assert decoded.roll_deg == pytest.approx(3.25, abs=1e-4)
    assert decoded.position_mm == pytest.approx((1234.5, -6789.25, 1500.0), abs=0.02)
    assert decoded.zoom == 2048
    assert decoded.focus == 1024


# -- free translation mapping ------------------------------------------------

SOURCE = dict(camera_id=1, pan_deg=0, tilt_deg=0, roll_deg=0,
              x_mm=100.0, y_mm=200.0, z_mm=300.0)


def sent_with(position_map):
    return freed.decode(freed.encode(position_map=position_map, **SOURCE)).position_mm


def test_identity_map_passes_axes_straight_through():
    assert sent_with(("+x", "+y", "+z")) == pytest.approx((100.0, 200.0, 300.0))


def test_map_can_reorder_fields():
    assert sent_with(("+z", "+x", "+y")) == pytest.approx((300.0, 100.0, 200.0))


def test_map_can_negate_any_field():
    assert sent_with(("-x", "-y", "-z")) == pytest.approx((-100.0, -200.0, -300.0))


def test_map_can_reorder_and_negate_together():
    assert sent_with(("+z", "-x", "+y")) == pytest.approx((300.0, -100.0, 200.0))


@pytest.mark.parametrize("spec,expected", [
    ("+x", 100.0), ("-x", -100.0),
    ("+y", 200.0), ("-y", -200.0),
    ("+z", 300.0), ("-z", -300.0),
])
def test_every_signed_axis_can_feed_any_field(spec, expected):
    """All six choices must work in all three fields."""
    for field in range(3):
        position_map = ["+x", "+y", "+z"]
        position_map[field] = spec
        assert sent_with(tuple(position_map))[field] == pytest.approx(expected)


def test_same_axis_may_feed_more_than_one_field():
    """The mapping is free, not restricted to permutations."""
    assert sent_with(("+x", "+x", "-x")) == pytest.approx((100.0, 100.0, -100.0))


def test_all_signed_axis_choices_are_accepted():
    for choice in freed.AXIS_CHOICES:
        freed.encode(1, 0, 0, 0, 1.0, 2.0, 3.0,
                     position_map=(choice, "+y", "+z"))


def test_bare_axis_names_mean_positive():
    assert freed.normalise_position_map(["z", "y", "x"]) == ("+z", "+y", "+x")
    assert sent_with(("z", "y", "x")) == pytest.approx((300.0, 200.0, 100.0))


def test_map_is_canonicalised_for_storage():
    assert freed.normalise_position_map([" -Z ", "+X", "y"]) == ("-z", "+x", "+y")


@pytest.mark.parametrize("bad", ["+q", "w", "xx", "", "++x", "+"])
def test_rejects_bad_axis_spec(bad):
    with pytest.raises(ValueError, match="bad axis"):
        freed.encode(1, 0, 0, 0, 0, 0, 0, position_map=(bad, "+y", "+z"))


@pytest.mark.parametrize("bad", [("+x", "+y"), ("+x", "+y", "+z", "+x"), "xyz", None])
def test_rejects_wrong_length_map(bad):
    with pytest.raises(ValueError):
        freed.encode(1, 0, 0, 0, 0, 0, 0, position_map=bad)


# -- the overflow bug -------------------------------------------------------

def test_wrap_deg_folds_into_signed_range():
    assert freed.wrap_deg(0.0) == 0.0
    assert freed.wrap_deg(190.0) == pytest.approx(-170.0)
    assert freed.wrap_deg(360.0) == pytest.approx(0.0)
    assert freed.wrap_deg(-190.0) == pytest.approx(170.0)


def test_unbounded_pan_no_longer_overflows():
    """
    Regression test for the test sender's 2.1 second glitch.

    An angle past ~256 degrees used to saturate the signed 24-bit field and
    decode as a large negative number, snapping the camera around.
    """
    for degrees in (0.0, 180.0, 252.0, 270.0, 540.0, 3600.0, -3600.0):
        decoded = freed.decode(freed.encode(1, degrees, 0, 0, 0, 0, 0))
        assert decoded.pan_deg == pytest.approx(freed.wrap_deg(degrees), abs=1e-4)
        assert abs(decoded.pan_deg) <= 180.0


def test_orbit_pan_is_continuous_across_a_full_revolution():
    """No jump larger than a step, anywhere in a full orbit."""
    previous = None
    max_step = 0.0
    for i in range(721):
        raw = i * 0.5 + 180.0
        pan = freed.decode(freed.encode(1, raw, 0, 0, 0, 0, 0)).pan_deg
        if previous is not None:
            step = abs(freed.wrap_deg(pan - previous))
            max_step = max(max_step, step)
        previous = pan
    assert max_step < 1.0, f"discontinuity of {max_step} degrees in the orbit"


def test_position_clamps_rather_than_wrapping():
    """
    A wrapped position would teleport the camera across the stage, which is a
    far worse failure than saturating at the edge of the tracking volume.
    """
    huge = freed.POSITION_LIMIT_MM * 10
    decoded = freed.decode(freed.encode(1, 0, 0, 0, huge, -huge, 0))
    assert decoded.position_mm[0] == pytest.approx(freed.POSITION_LIMIT_MM, abs=0.02)
    assert decoded.position_mm[1] < 0


def test_decode_rejects_wrong_size_and_type():
    with pytest.raises(ValueError, match="29 bytes"):
        freed.decode(b"\x00" * 10)
    with pytest.raises(ValueError, match="not a D1"):
        freed.decode(b"\x00" * 29)
