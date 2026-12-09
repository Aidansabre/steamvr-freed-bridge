"""Bridge control surface and inversion handling."""

import os
import sys
import threading

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bridge
from config import BridgeConfig, ConfigStore


def make_bridge():
    return bridge.Bridge(ConfigStore(), simulate=True)


def test_rotation_inversions_default_to_no_change():
    assert bridge.apply_rotation_inversions(
        BridgeConfig(), (10.0, 20.0, 30.0)) == (10.0, 20.0, 30.0)


def test_each_rotation_inversion_flips_only_its_own_channel():
    for i, flag in enumerate(["invert_pan", "invert_tilt", "invert_roll"]):
        got = bridge.apply_rotation_inversions(
            BridgeConfig(**{flag: True}), (1.0, 2.0, 3.0))
        expected = [1.0, 2.0, 3.0]
        expected[i] = -expected[i]
        assert list(got) == expected, f"{flag} affected the wrong channel"


def test_configured_map_reaches_the_wire():
    """A map set in config must actually change the bytes the bridge sends."""
    import freed
    b = make_bridge()
    b.state.tracker_index = 0
    b.store.update({"position_map": ["+z", "-x", "+y"],
                    "nodal_offset_mm": [0, 0, 0]})

    class StubSocket:
        def __init__(self): self.sent = []
        def sendto(self, data, addr): self.sent.append(data)
        def close(self): pass

    stub = StubSocket()
    b.sock = stub
    b._tick(b.store.current)
    sent = stub.sent

    wire = freed.decode(sent[0]).position_mm
    source = b.state.pose.position_mm
    assert wire[0] == pytest.approx(source[2], abs=0.02)
    assert wire[1] == pytest.approx(-source[0], abs=0.02)
    assert wire[2] == pytest.approx(source[1], abs=0.02)


def test_last_zero_request_wins():
    """
    Regression test for a same-frame race.

    Re-zero and clear used to be independent flags applied in a fixed order,
    so a clear arriving in the same frame as a re-zero was silently overridden.
    """
    b = make_bridge()

    b.request_rezero()
    b.request_clear_zero()
    assert b._take_pending_zero_action() == "clear"

    b.request_clear_zero()
    b.request_rezero()
    assert b._take_pending_zero_action() == "capture"


def test_pending_action_is_consumed_once():
    b = make_bridge()
    b.request_rezero()
    assert b._take_pending_zero_action() == "capture"
    assert b._take_pending_zero_action() is None


def test_zero_capture_and_clear_round_trip():
    b = make_bridge()
    b.state.tracker_index = 0
    config = b.store.current

    b.request_rezero()
    b._tick(config)
    assert b.state.zero is not None

    b.request_clear_zero()
    b._tick(config)
    assert b.state.zero is None


def test_tick_holds_last_pose_when_tracking_drops():
    """
    A brief occlusion must not snap the camera to the origin.

    The bridge holds the last good pose and counts the drop instead.
    """
    b = make_bridge()
    b.state.tracker_index = 0
    config = b.store.current

    b._tick(config)
    good = b.state.pose
    assert good is not None

    b.steamvr.get_pose = lambda index: None      # simulate losing the tracker
    b._tick(config)

    assert b.state.tracking_ok is False
    assert b.state.frames_dropped == 1
    assert b.state.pose.position_mm == good.position_mm
    assert b.state.packets_sent >= 2              # still streaming


def test_state_snapshot_is_json_safe():
    import json
    b = make_bridge()
    b.state.tracker_index = 0
    b._tick(b.store.current)
    json.dumps(b.state.snapshot())     # must not raise


def test_busy_ui_port_raises_a_clear_error_not_oserror():
    """
    Regression test: a second bridge instance used to die with a raw traceback
    after it had already connected to SteamVR.
    """
    import web_ui

    b = make_bridge()
    first = web_ui.start(b, "127.0.0.1", 0)          # port 0 picks a free one
    port = first.server_address[1]
    try:
        with pytest.raises(web_ui.PortInUse, match="--web-port"):
            web_ui.start(b, "127.0.0.1", port)
    finally:
        first.shutdown()
        first.server_close()
