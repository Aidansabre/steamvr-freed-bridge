"""Config store: validation, atomic updates and presets."""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from config import BridgeConfig, ConfigStore


def test_defaults_are_neutral():
    c = BridgeConfig()
    assert c.nodal_offset_mm == (0.0, 0.0, 0.0)
    assert c.mount_rotation_deg == (0.0, 0.0, 0.0)


def test_partial_update_leaves_other_fields_alone():
    store = ConfigStore()
    store.update({"camera_id": 5})
    store.update({"nodal_offset_mm": [1, 2, 3]})
    assert store.current.camera_id == 5
    assert store.current.nodal_offset_mm == (1.0, 2.0, 3.0)


def test_unknown_key_is_rejected_not_ignored():
    """A typo in the UI should surface at once, not look like a maths bug."""
    with pytest.raises(ValueError, match="unknown setting"):
        ConfigStore().update({"nodal_offest_mm": [1, 2, 3]})


def test_vector_fields_require_three_numbers():
    with pytest.raises(ValueError, match="three numbers"):
        ConfigStore().update({"nodal_offset_mm": [1, 2]})


def test_out_of_range_values_are_clamped():
    store = ConfigStore()
    store.update({"camera_id": 999, "ue_port": 99999, "rate_hz": 0})
    assert store.current.camera_id == 255
    assert store.current.ue_port == 65535
    assert store.current.rate_hz == 1.0


def test_position_map_is_stored_canonically():
    store = ConfigStore()
    store.update({"position_map": [" -Z ", "x", "+Y"]})
    assert store.current.position_map == ("-z", "+x", "+y")


def test_bad_position_map_is_rejected():
    with pytest.raises(ValueError, match="bad axis"):
        ConfigStore().update({"position_map": ["+q", "+y", "+z"]})
    with pytest.raises(ValueError, match="three axis specs"):
        ConfigStore().update({"position_map": ["+x", "+y"]})


def test_config_snapshot_is_immutable():
    store = ConfigStore()
    snapshot = store.current
    store.update({"camera_id": 9})
    assert snapshot.camera_id != 9        # the old reference is unchanged
    with pytest.raises(Exception):
        snapshot.camera_id = 3            # frozen dataclass


def test_preset_round_trip(tmp_path):
    store = ConfigStore()
    store.update({"nodal_offset_mm": [12.5, -4.0, 88.0],
                  "position_map": ["+z", "-x", "+y"],
                  "invert_pan": True, "camera_id": 7})
    store.save_preset("Komodo 18mm", directory=tmp_path)

    assert "Komodo-18mm" in ConfigStore.list_presets(tmp_path)

    other = ConfigStore()
    other.load_preset("Komodo 18mm", directory=tmp_path)
    assert other.current.nodal_offset_mm == (12.5, -4.0, 88.0)
    assert other.current.position_map == ("+z", "-x", "+y")
    assert other.current.invert_pan is True
    # A preset describes a camera, not the stage's wiring.
    assert other.current.camera_id == 1


def test_preset_name_is_sanitised(tmp_path):
    store = ConfigStore()
    path = store.save_preset("../../etc/passwd", directory=tmp_path)
    assert path.parent == tmp_path
    assert "/" not in path.stem


def test_missing_preset_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        ConfigStore().load_preset("nope", directory=tmp_path)


def test_config_file_round_trip(tmp_path):
    path = tmp_path / "bridge_config.json"
    store = ConfigStore()
    store.update({"ue_ip": "10.0.0.5", "nodal_offset_mm": [1, 2, 3]})
    store.save(path)

    other = ConfigStore()
    assert other.load(path) is True
    assert other.current.ue_ip == "10.0.0.5"
    assert other.current.nodal_offset_mm == (1.0, 2.0, 3.0)


def test_load_missing_file_is_not_an_error(tmp_path):
    assert ConfigStore().load(tmp_path / "absent.json") is False
