#!/usr/bin/env python3
"""
Live-tunable bridge configuration, with JSON persistence and named presets.
==========================================================================
The send loop runs at 90 Hz while the browser UI writes to the same values.
Rather than lock on every field read, `ConfigStore` swaps a whole immutable
`BridgeConfig` under a lock. The send loop takes one reference per frame and
works from it, so a slider drag can never tear a frame or block the loop.
"""

from __future__ import annotations

import json
import threading
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import freed

PRESET_DIR = Path(__file__).parent / "presets"
CONFIG_PATH = Path(__file__).parent / "bridge_config.json"

# Fields a preset carries. Network and device settings are deliberately
# excluded: a preset describes a camera and lens, not a stage's wiring.
PRESET_FIELDS = (
    "nodal_offset_mm",
    "mount_rotation_deg",
    "position_map",
    "invert_pan", "invert_tilt", "invert_roll",
    "zoom", "focus",
)


@dataclass(frozen=True)
class BridgeConfig:
    """Immutable snapshot of everything the send loop needs."""

    # Network and device
    ue_ip: str = "127.0.0.1"
    ue_port: int = 40000
    rate_hz: float = 90.0
    camera_id: int = 1
    tracker_index: Optional[int] = None

    # Nodal point offset, millimetres in the camera frame.
    # X forward, Y left, Z up.
    nodal_offset_mm: Tuple[float, float, float] = (0.0, 0.0, 0.0)

    # Mounting rotation, degrees. Corrects a tracker not mounted square.
    mount_rotation_deg: Tuple[float, float, float] = (0.0, 0.0, 0.0)

    # Zero point behaviour
    zero_position: bool = True
    zero_height: bool = False
    zero_yaw: bool = True

    # Which signed source axis feeds each position field, in byte order.
    # Any of the six signed axes may feed any field, so this covers every
    # axis order and every combination of flips.
    position_map: Tuple[str, str, str] = freed.DEFAULT_POSITION_MAP

    # Rotation channels are still simple sign flips.
    invert_pan: bool = False
    invert_tilt: bool = False
    invert_roll: bool = False

    # Lens encoders. UE's FreeD source defaults to dynamic auto-ranging, and a
    # constant zero gives it a degenerate range, so these are adjustable.
    zoom: int = 0
    focus: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# Fields that must be coerced to a 3-tuple of floats when they arrive as JSON.
_VECTOR_FIELDS = ("nodal_offset_mm", "mount_rotation_deg")

_FIELD_TYPES = {f: t for f, t in BridgeConfig.__annotations__.items()}


def _coerce(field: str, value: Any) -> Any:
    """Turn a JSON value into the type the dataclass field expects."""
    if field in _VECTOR_FIELDS:
        if not isinstance(value, (list, tuple)) or len(value) != 3:
            raise ValueError(f"{field} must be three numbers")
        return tuple(float(v) for v in value)

    if field == "position_map":
        return freed.normalise_position_map(value)

    if field == "tracker_index":
        return None if value in (None, "", "auto") else int(value)

    annotation = _FIELD_TYPES.get(field, "")
    if annotation == "bool":
        return bool(value)
    if annotation == "int":
        return int(value)
    if annotation == "float":
        return float(value)
    return value


def _validate(config: BridgeConfig) -> BridgeConfig:
    """Clamp values that would otherwise produce nonsense on the wire."""
    return replace(
        config,
        camera_id=max(1, min(255, config.camera_id)),
        rate_hz=max(1.0, min(1000.0, config.rate_hz)),
        ue_port=max(1, min(65535, config.ue_port)),
        zoom=max(0, min(freed.UNSIGNED24_MAX, config.zoom)),
        focus=max(0, min(freed.UNSIGNED24_MAX, config.focus)),
    )


class ConfigStore:
    """Thread-safe holder for the current config."""

    def __init__(self, config: Optional[BridgeConfig] = None):
        self._lock = threading.Lock()
        self._config = _validate(config or BridgeConfig())

    @property
    def current(self) -> BridgeConfig:
        """One atomic read. Safe to call every frame without locking further."""
        with self._lock:
            return self._config

    def update(self, changes: Dict[str, Any]) -> BridgeConfig:
        """
        Apply a partial update atomically.

        Unknown keys raise rather than being silently dropped, so a typo in the
        UI surfaces immediately instead of looking like a maths bug.
        """
        coerced = {}
        for key, value in changes.items():
            if key not in _FIELD_TYPES:
                raise ValueError(f"unknown setting {key!r}")
            coerced[key] = _coerce(key, value)

        with self._lock:
            self._config = _validate(replace(self._config, **coerced))
            return self._config

    # -- persistence --------------------------------------------------------

    def save(self, path: Path = CONFIG_PATH) -> None:
        path.write_text(json.dumps(self.current.to_dict(), indent=2) + "\n",
                        encoding="utf-8")

    def load(self, path: Path = CONFIG_PATH) -> bool:
        if not path.exists():
            return False
        data = json.loads(path.read_text(encoding="utf-8"))
        known = {k: v for k, v in data.items() if k in _FIELD_TYPES}
        self.update(known)
        return True

    # -- presets ------------------------------------------------------------

    @staticmethod
    def list_presets(directory: Path = PRESET_DIR) -> List[str]:
        if not directory.exists():
            return []
        return sorted(p.stem for p in directory.glob("*.json"))

    def save_preset(self, name: str, directory: Path = PRESET_DIR) -> Path:
        safe = _safe_name(name)
        directory.mkdir(parents=True, exist_ok=True)
        config = self.current.to_dict()
        payload = {k: config[k] for k in PRESET_FIELDS}
        path = directory / f"{safe}.json"
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        return path

    def load_preset(self, name: str, directory: Path = PRESET_DIR) -> BridgeConfig:
        path = directory / f"{_safe_name(name)}.json"
        if not path.exists():
            raise FileNotFoundError(f"no preset named {name!r}")
        data = json.loads(path.read_text(encoding="utf-8"))
        return self.update({k: v for k, v in data.items() if k in PRESET_FIELDS})


def _safe_name(name: str) -> str:
    """Reduce a preset name to something safe to use as a filename."""
    cleaned = "".join(c if c.isalnum() or c in "-_ " else "-" for c in name).strip()
    cleaned = cleaned.replace(" ", "-").strip("-")
    if not cleaned:
        raise ValueError("preset name is empty after sanitising")
    return cleaned[:64]
