#!/usr/bin/env python3
"""
FreeD D1 protocol - encoder and decoder.
========================================
Single source of truth for the wire format. Both the bridge and the test
sender import from here so the two can never drift apart.

Packet is 29 bytes, big-endian:

    Byte 0      Message type (0xD1)
    Byte 1      Camera ID (1-255)
    Bytes 2-4   Pan  (yaw)   signed 24-bit, degrees * 32768
    Bytes 5-7   Tilt (pitch) signed 24-bit, degrees * 32768
    Bytes 8-10  Roll         signed 24-bit, degrees * 32768
    Bytes 11-13 position field 1  signed 24-bit, mm * 64
    Bytes 14-16 position field 2  signed 24-bit, mm * 64
    Bytes 17-19 position field 3  signed 24-bit, mm * 64
    Bytes 20-22 Zoom         unsigned 24-bit
    Bytes 23-25 Focus        unsigned 24-bit
    Bytes 26-27 Spare / user defined
    Byte 28     Checksum = (0x40 - sum(bytes 0..27)) & 0xFF

POSITION MAPPING
    The three position fields are addressed by their byte offset, and you
    choose what goes in each one. A `position_map` is three axis specs, one per
    field, each naming a source axis and a sign:

        ("+x", "+y", "+z")   straight through
        ("+z", "+x", "-y")   field 1 gets X, field 2 gets Y, field 3 gets -Z
        ("-y", "+x", "+z")   swapped and mirrored

    Any of the six signed axes may feed any field, so this covers every axis
    order and every combination of flips.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Tuple

PACKET_SIZE = 29
MSG_TYPE_D1 = 0xD1

ANGLE_SCALE = 32768.0      # counts per degree
POSITION_SCALE = 64.0      # counts per millimetre

SIGNED24_MIN = -(1 << 23)
SIGNED24_MAX = (1 << 23) - 1
UNSIGNED24_MAX = (1 << 24) - 1

# Saturation limits implied by the 24-bit fields.
ANGLE_LIMIT_DEG = SIGNED24_MAX / ANGLE_SCALE       # ~255.99997 degrees
POSITION_LIMIT_MM = SIGNED24_MAX / POSITION_SCALE  # ~131071 mm (131 m)

# Byte offsets that every source agrees on.
OFF_PAN, OFF_TILT, OFF_ROLL = 2, 5, 8
OFF_POS_A, OFF_POS_B, OFF_POS_C = 11, 14, 17
OFF_ZOOM, OFF_FOCUS = 20, 23
OFF_SPARE, OFF_CHECKSUM = 26, 28

# The six signed source axes that may feed a position field.
AXIS_CHOICES: Tuple[str, ...] = ("+x", "-x", "+y", "-y", "+z", "-z")

# One spec per position field, in byte order.
PositionMap = Tuple[str, str, str]
DEFAULT_POSITION_MAP: PositionMap = ("+x", "+y", "+z")

# Human labels for the three fields, by byte offset.
POSITION_FIELD_LABELS = ("bytes 11-13", "bytes 14-16", "bytes 17-19")


def parse_axis(spec: str) -> Tuple[float, str]:
    """
    Turn an axis spec such as "-z" into (sign, axis).

    A bare "z" is accepted and means "+z". Anything else raises, so a typo in
    a config file or the UI surfaces immediately rather than silently sending
    the wrong axis to Unreal.
    """
    text = str(spec).strip().lower()
    if len(text) == 1:
        text = "+" + text
    if len(text) != 2 or text[0] not in "+-" or text[1] not in "xyz":
        raise ValueError(
            f"bad axis {spec!r}; expected one of {', '.join(AXIS_CHOICES)}"
        )
    return (-1.0 if text[0] == "-" else 1.0), text[1]


def normalise_axis(spec: str) -> str:
    """Canonical "+x" form, for storage and display."""
    sign, axis = parse_axis(spec)
    return ("-" if sign < 0 else "+") + axis


def normalise_position_map(position_map) -> PositionMap:
    """Validate and canonicalise a three-field position map."""
    if not isinstance(position_map, (list, tuple)) or len(position_map) != 3:
        raise ValueError("position_map must be three axis specs")
    return tuple(normalise_axis(spec) for spec in position_map)


def wrap_deg(degrees: float) -> float:
    """Wrap an angle into [-180, 180). Keeps angles inside the 24-bit field."""
    return (degrees + 180.0) % 360.0 - 180.0


def _encode_signed_24(value: int) -> bytes:
    value = max(SIGNED24_MIN, min(SIGNED24_MAX, int(value)))
    if value < 0:
        value += 1 << 24
    return bytes(((value >> 16) & 0xFF, (value >> 8) & 0xFF, value & 0xFF))


def _decode_signed_24(raw: bytes) -> int:
    value = (raw[0] << 16) | (raw[1] << 8) | raw[2]
    if value & 0x800000:
        value -= 1 << 24
    return value


def _encode_unsigned_24(value: int) -> bytes:
    value = max(0, min(UNSIGNED24_MAX, int(value)))
    return bytes(((value >> 16) & 0xFF, (value >> 8) & 0xFF, value & 0xFF))


def _decode_unsigned_24(raw: bytes) -> int:
    return (raw[0] << 16) | (raw[1] << 8) | raw[2]


def checksum(packet: bytes) -> int:
    """FreeD checksum: 0x40 minus the sum of every preceding byte."""
    return (0x40 - sum(packet[0:OFF_CHECKSUM])) & 0xFF


@dataclass
class FreeDPacket:
    """
    A decoded D1 packet, in degrees and millimetres.

    `position_mm` holds the three position fields in byte order. They are not
    named x/y/z because what each one carries is the sender's choice; see
    POSITION MAPPING above.
    """
    camera_id: int
    pan_deg: float
    tilt_deg: float
    roll_deg: float
    position_mm: Tuple[float, float, float]
    zoom: int
    focus: int
    checksum_ok: bool


def encode(
    camera_id: int,
    pan_deg: float,
    tilt_deg: float,
    roll_deg: float,
    x_mm: float,
    y_mm: float,
    z_mm: float,
    zoom: int = 0,
    focus: int = 0,
    position_map: PositionMap = DEFAULT_POSITION_MAP,
) -> bytes:
    """
    Build a 29-byte FreeD D1 packet.

    `position_map` chooses which signed source axis feeds each of the three
    position fields, in byte order.

    Angles are wrapped to +/-180 before encoding, so a caller that lets an
    angle grow without bound cannot silently overflow the field. Positions are
    clamped at the 24-bit limit rather than wrapping, because a wrapped
    position would teleport the camera across the stage.
    """
    order = normalise_position_map(position_map)

    packet = bytearray(PACKET_SIZE)
    packet[0] = MSG_TYPE_D1
    packet[1] = camera_id & 0xFF

    for offset, angle in (
        (OFF_PAN, pan_deg),
        (OFF_TILT, tilt_deg),
        (OFF_ROLL, roll_deg),
    ):
        counts = round(wrap_deg(angle) * ANGLE_SCALE)
        packet[offset:offset + 3] = _encode_signed_24(counts)

    source = {"x": x_mm, "y": y_mm, "z": z_mm}
    for offset, spec in zip((OFF_POS_A, OFF_POS_B, OFF_POS_C), order):
        sign, axis = parse_axis(spec)
        counts = round(sign * source[axis] * POSITION_SCALE)
        packet[offset:offset + 3] = _encode_signed_24(counts)

    packet[OFF_ZOOM:OFF_ZOOM + 3] = _encode_unsigned_24(zoom)
    packet[OFF_FOCUS:OFF_FOCUS + 3] = _encode_unsigned_24(focus)
    packet[OFF_SPARE] = 0x00
    packet[OFF_SPARE + 1] = 0x00
    packet[OFF_CHECKSUM] = checksum(packet)

    return bytes(packet)


def decode(packet: bytes) -> FreeDPacket:
    """
    Decode a 29-byte D1 packet into degrees and millimetres.

    The three position fields are returned in byte order. Decoding needs no
    position map: what each field means is the sender's choice, and inventing
    axis names here would only re-introduce the guesswork the map removes.
    """
    if len(packet) != PACKET_SIZE:
        raise ValueError(f"expected {PACKET_SIZE} bytes, got {len(packet)}")
    if packet[0] != MSG_TYPE_D1:
        raise ValueError(f"not a D1 message (byte 0 is 0x{packet[0]:02X})")

    angles = []
    for offset in (OFF_PAN, OFF_TILT, OFF_ROLL):
        angles.append(_decode_signed_24(packet[offset:offset + 3]) / ANGLE_SCALE)

    position = tuple(
        _decode_signed_24(packet[offset:offset + 3]) / POSITION_SCALE
        for offset in (OFF_POS_A, OFF_POS_B, OFF_POS_C)
    )

    return FreeDPacket(
        camera_id=packet[1],
        pan_deg=angles[0],
        tilt_deg=angles[1],
        roll_deg=angles[2],
        position_mm=position,
        zoom=_decode_unsigned_24(packet[OFF_ZOOM:OFF_ZOOM + 3]),
        focus=_decode_unsigned_24(packet[OFF_FOCUS:OFF_FOCUS + 3]),
        checksum_ok=packet[OFF_CHECKSUM] == checksum(packet),
    )
