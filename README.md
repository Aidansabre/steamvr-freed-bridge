# SteamVR FreeD Bridge

[![Python 3.8+](https://img.shields.io/badge/python-3.8%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Platform: Windows](https://img.shields.io/badge/platform-Windows-lightgrey.svg)](#requirements)

Stream a Vive Tracker's position and rotation from SteamVR into **Unreal Engine**
using the **FreeD** camera-tracking protocol. Calibrate the nodal point offset,
mounting rotation, axis mapping and zero point live from a browser, and watch the
result in your Unreal viewport as you adjust.

Unreal supports FreeD natively through its built-in **Live Link FreeD** plugin,
so there is **no custom Unreal plugin to install or maintain**. It is the same
protocol that commercial camera-tracking systems and PTZ cameras use.

```
 Vive Tracker ──► SteamVR ──► bridge.py ──── FreeD over UDP ────► Unreal Engine
                                  ▲                               Live Link FreeD
                                  │
                       control panel in your browser
                     (offsets, axis mapping, re-zero, presets)
```

---

## Contents

- [Features](#features)
- [Requirements](#requirements)
- [Installation](#installation)
- [Quick start](#quick-start)
- [Setting up Unreal Engine](#setting-up-unreal-engine)
- [The control panel](#the-control-panel)
- [Calibrating a camera](#calibrating-a-camera)
- [Command-line reference](#command-line-reference)
- [Included tools](#included-tools)
- [Running several trackers](#running-several-trackers)
- [Troubleshooting](#troubleshooting)
- [Technical reference](#technical-reference)
- [Development](#development)
- [Project status](#project-status)
- [License](#license)

---

## Features

- **No Unreal plugin to build.** Uses UE's built-in Live Link FreeD source.
- **Live calibration in a browser.** Change values and see the effect in Unreal
  immediately, with no restart. Works from a phone or tablet at the camera.
- **Nodal point offset.** Moves the reported camera position from the tracker
  puck to the lens, which stops the background sliding against the foreground
  when you pan.
- **Mounting rotation.** Corrects a tracker that is not mounted square to the
  camera body.
- **Free axis mapping.** Send any source axis, in either direction, to any FreeD
  position field. Match whatever convention your Unreal setup expects.
- **One-key zero point.** Press the spacebar to make the camera's current spot
  the stage origin.
- **Presets.** Save the calibration per camera and lens, and reload it in one
  click.
- **Built-in diagnostics.** A packet monitor that decodes exactly what is on the
  wire, a test signal generator, and a simulated tracker for working without
  hardware.
- **Minimal dependencies.** Only the `openvr` package. Everything else, including
  the web control panel, is the Python standard library.

---

## Requirements

| | |
|---|---|
| **Operating system** | Windows 10 or 11. SteamVR does not run on macOS. |
| **Tracking hardware** | A Vive Tracker or other SteamVR tracked device, plus base stations. |
| **SteamVR** | Installed through Steam, with your tracker paired and tracking. |
| **Python** | 3.8 or newer. |
| **Unreal Engine** | 4.27 or any 5.x, with the **Live Link** and **Live Link FreeD** plugins. |

The bridge and Unreal can run on the same PC or on two machines on the same
network.

---

## Installation

These steps are for the Windows PC connected to your trackers.

### 1. Install Python

Download Python 3.8 or newer from [python.org](https://www.python.org/downloads/).
In the installer, **tick "Add python.exe to PATH"** before clicking Install.

Check it worked by opening a new PowerShell or Command Prompt window:

```powershell
python --version
```

### 2. Get the code

With Git:

```powershell
git clone https://github.com/Aidansabre/steamvr-freed-bridge.git
cd steamvr-freed-bridge
```

Without Git, click the green **Code** button on this page, choose
**Download ZIP**, extract it, and open a terminal in the extracted folder.

### 3. Create a virtual environment (recommended)

This keeps the bridge's dependency separate from any other Python projects.

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
```

If PowerShell refuses to run the activation script, use Command Prompt instead
and run `.venv\Scripts\activate.bat`. Your prompt shows `(.venv)` when it is
active. Activate it again each time you open a new terminal.

### 4. Install the dependency

```powershell
pip install -r requirements.txt
```

This installs `openvr`, which includes the SteamVR runtime library. No separate
SDK is needed.

### 5. Check the SteamVR connection

Start SteamVR, make sure your tracker shows as tracking, then run:

```powershell
python bridge.py --list
```

You should see your devices, with trackers marked:

```
Idx   Class            Serial                     Model
----- ---------------- -------------------------- ------------------------------
0     HMD              LHR-XXXXXXXX               ...
3     Tracker          LHR-XXXXXXXX               VIVE Tracker 3.0  <- TRACKER
```

If your tracker appears, installation is complete.

---

## Quick start

```powershell
python bridge.py
```

The bridge finds the first tracker, starts sending FreeD to `127.0.0.1:40000` at
90 Hz, and serves the control panel at **http://127.0.0.1:8765**. Open that
address in a browser.

On first launch Windows may ask whether to allow Python through the firewall.
Allow it on **private networks**.

**No tracker yet?** Run with a simulated tracker that orbits slowly, so you can
set up Unreal and explore the control panel without hardware:

```powershell
python bridge.py --simulate
```

---

## Setting up Unreal Engine

You only need to do this once per project.

1. **Enable the plugins.** Edit → Plugins, search for "Live Link", enable both
   **Live Link** and **Live Link FreeD**, then restart the editor.
2. **Add a FreeD source.** Window → Virtual Production → **Live Link** (on older
   versions, Window → Live Link). Click **+ Source** → **FreeD**, enter IP
   address `0.0.0.0` and port `40000`, and click OK.
3. **Check data is arriving.** With the bridge running, a subject appears in the
   Live Link panel with a green indicator. It is named after the FreeD camera ID.
4. **Drive a camera.** Select a CineCameraActor, click **Add Component**, add a
   **Live Link Controller**, and set its **Subject Representation** to the new
   subject. The camera now follows your tracker.

If Unreal runs on a different PC, start the bridge with that PC's address:

```powershell
python bridge.py --ue-ip 192.168.1.50
```

---

## The control panel

Open **http://127.0.0.1:8765** in any browser while the bridge is running.

| Section | What it does |
|---|---|
| **Status bar** | Tracking state, tracker serial, destination, achieved rate and packet count. |
| **Zero point** | Capture the current position as the stage origin. The spacebar does the same. |
| **Nodal point offset** | Shift the reported position from the tracker to the lens, in millimetres. |
| **Mounting rotation** | Correct a tracker mounted at an angle to the camera, in degrees. |
| **Live output** | The raw tracker pose next to the corrected camera pose, updating live. |
| **Translation mapping** | Which axis, and which direction, feeds each FreeD position field. |
| **Rotation** | Invert pan, tilt or roll if one turns the wrong way in Unreal. |
| **Lens encoders** | Zoom and focus values sent with each packet. |
| **Output** | Unreal's address and port, the FreeD camera ID, and the send rate. |
| **Presets** | Save and load a camera-and-lens calibration. |

### Using it from a tablet or another computer

By default the panel only accepts connections from the same PC. To reach it from
a tablet at the camera, start the bridge with:

```powershell
python bridge.py --web-bind 0.0.0.0
```

Then browse to `http://<bridge-pc-ip>:8765` from the tablet.

> **Security note.** The control panel has no password, and it controls a live
> camera. Only open it to a network you trust, such as an isolated stage
> network.

---

## Calibrating a camera

Work through these in order. Each step relies on the one before it.

### 1. Match the axes to Unreal

Different setups expect the position axes in different orders and directions,
so the mapping is fully adjustable.

The bridge works in the camera's own axes: **X forward** out of the lens,
**Y left**, **Z up**. In the **Translation mapping** panel, each of the three
FreeD position fields gets one of these axes, positive or negative:

```
field 1  (bytes 11-13)   +x
field 2  (bytes 14-16)   +y
field 3  (bytes 17-19)   +z
```

To work out the right mapping:

1. Move the tracker about a metre straight forward. Note which way the camera
   moves in Unreal.
2. If it moves along the wrong axis, change the dropdown for the field that is
   moving until the correct axis responds. If it moves the right axis but
   backwards, pick the negative variant.
3. Repeat for left and up.
4. Pan, tilt and roll the tracker one at a time. Tick the matching
   **invert** box under Rotation for any that turn the wrong way.

The **Live output** panel and the [packet monitor](#freed_monitorpy--see-what-is-on-the-wire)
let you check most of this without watching Unreal.

### 2. Correct the mounting rotation

If the tracker is not mounted perfectly square to the camera body, the virtual
horizon tilts or the camera points slightly off. Adjust **pan**, **tilt** and
**roll** under Mounting rotation until the virtual camera lines up with the
real one.

Do this before the nodal offset. The offset is applied along these corrected
axes, so changing the rotation afterwards invalidates the offset.

### 3. Set the nodal point offset

The tracker sits some distance from the point the lens actually rotates
around. Without correcting for that, the virtual camera swings around the
tracker instead of the lens, and backgrounds slide against foregrounds when you
pan.

1. Measure roughly from the tracker to the lens, along the camera body. Enter it
   under Nodal point offset: X is forward, Y is left, Z is up, in millimetres.
2. Pan the real camera slowly while watching Unreal.
3. Adjust the values until a distant object stays locked to a near one through
   the pan.

The correct point is the lens's no-parallax point (its entrance pupil), which
moves as a zoom lens changes focal length. For zoom lenses, save a preset per
focal length you shoot at.

### 4. Set the zero point

Place the camera where the stage origin should be and press the **spacebar** in
the control panel, or click **Re-zero**.

- Only the camera's **heading** is captured, never its tilt, so a tilted camera
  cannot redefine which way is level.
- **Height** is left alone by default, so the floor stays where SteamVR room
  setup put it. Tick *Zero height* to change that.

Re-zero after changing the mounting rotation or nodal offset, because the zero
point is captured with the offsets in effect at that moment.

### 5. Save a preset

Type a name such as `komodo 18mm` under Presets and click **Save**. A preset
stores the offsets, axis mapping, rotation inverts and lens values for one
camera and lens. It deliberately does not store network settings, so loading a
preset never changes where data is sent.

Presets are plain JSON files in the `presets` folder, so you can copy them
between machines.

**Save as startup default** writes every setting, network settings included, to
`bridge_config.json`. To start with those settings, run:

```powershell
python bridge.py --config bridge_config.json
```

---

## Command-line reference

### `bridge.py`

| Option | Default | Description |
|---|---|---|
| `--ue-ip` | `127.0.0.1` | IP address of the PC running Unreal. |
| `--ue-port` | `40000` | UDP port of the Live Link FreeD source. |
| `--hz` | `90` | Packets sent per second. |
| `--camera-id` | `1` | FreeD camera ID, 1 to 255. |
| `--tracker-id` | first tracker | SteamVR device index to stream. Find it with `--list`. |
| `--list` | | List SteamVR devices and exit. |
| `--simulate` | | Use a simulated tracker instead of SteamVR. |
| `--web-port` | `8765` | Port for the control panel. |
| `--web-bind` | `127.0.0.1` | Interface for the control panel. `0.0.0.0` allows other devices. |
| `--no-ui` | | Stream without starting the control panel. |
| `--config` | | Load settings from a JSON file saved by the control panel. |

---

## Included tools

### `freed_monitor.py` — see what is on the wire

Receives FreeD packets, decodes them, checks every checksum and reports the
rate. Use it to tell "the bridge is not sending" apart from "Unreal is not
receiving".

```powershell
python freed_monitor.py --port 40000
```

To watch the stream without interrupting Unreal, send the bridge to a spare port
and let the monitor forward everything on:

```powershell
python bridge.py --ue-port 40001
python freed_monitor.py --port 40001 --forward 127.0.0.1:40000
```

| Option | Default | Description |
|---|---|---|
| `--port` | `40000` | Port to listen on. |
| `--bind` | `0.0.0.0` | Interface to listen on. |
| `--forward` | | Relay each packet on to `host:port`. |
| `--hz` | `5` | Lines printed per second. Corrupt packets are always printed. |
| `--raw` | | Also print each packet as hex. |

### `freed_test_sender.py` — test Unreal without hardware

Sends a virtual camera orbiting the origin, so you can confirm your Unreal setup
before involving SteamVR at all.

```powershell
python freed_test_sender.py
```

| Option | Default | Description |
|---|---|---|
| `--ip` | `127.0.0.1` | Unreal PC address. |
| `--port` | `40000` | Unreal FreeD port. |
| `--hz` | `30` | Packets per second. |
| `--camera-id` | `1` | FreeD camera ID. |
| `--radius` | `2000` | Orbit radius in millimetres. |
| `--height` | `1500` | Camera height in millimetres. |
| `--speed` | `0.1` | Orbit speed in revolutions per second. |
| `--map` | `+x,+y,+z` | Axis mapping, in the same form as the control panel. |

---

## Running several trackers

Run one bridge per tracker. Give each its own tracker, FreeD camera ID, Unreal
port and control-panel port:

```powershell
python bridge.py --tracker-id 3 --camera-id 1 --ue-port 40000 --web-port 8765
python bridge.py --tracker-id 5 --camera-id 2 --ue-port 40001 --web-port 8766
```

In Unreal, add one FreeD source per port. If two bridges are started with the
same control-panel port, the second keeps streaming but runs without a panel.

---

## Troubleshooting

**`python` is not recognised.** Python is not on your PATH. Reinstall it with
"Add python.exe to PATH" ticked, or use the `py` launcher instead of `python`.

**`--list` shows no trackers.** Check the tracker is powered on and shows as
tracking in SteamVR. You can also stream another device, such as a controller,
with `--tracker-id`.

**`openvr` fails to load, or `--list` cannot connect.** Make sure SteamVR is
installed and has been started at least once, since that is when it registers
itself for other programs to find. Then reinstall the package with
`pip install --force-reinstall openvr`.

**No subject appears in Live Link.** Run `freed_monitor.py` on the same port to
check packets are being sent. Confirm the FreeD source uses the same port as
`--ue-port` and IP `0.0.0.0`, and that Windows Firewall is not blocking UDP on
that port.

**The subject appears but the camera does not move.** Make sure the camera has a
**Live Link Controller** component, not just the plugin enabled, and that its
subject is set.

**The camera moves along the wrong axis or backwards.** Adjust the
[axis mapping](#1-match-the-axes-to-unreal).

**The horizon is tilted.** Set the
[mounting rotation](#2-correct-the-mounting-rotation).

**The background slides when you pan.** Set the
[nodal point offset](#3-set-the-nodal-point-offset).

**The control panel says "NOT STARTED".** Another program, usually a second
bridge, is using port 8765. Pick another with `--web-port`.

**The camera freezes briefly.** When the tracker loses tracking, for example
when a base station's view is blocked, the bridge holds the last good pose
rather than sending the camera to the origin. The status bar shows
"tracking lost" and counts dropped frames.

**The achieved rate is below `--hz`.** The bridge asks Windows for 1 ms timer
resolution on startup. Close other heavy programs, or lower `--hz`.

---

## Technical reference

<details>
<summary><strong>Processing order</strong></summary>

Every frame, the tracker pose passes through these steps in this order:

1. **Read** the pose from SteamVR, in metres.
2. **Convert** from SteamVR's axes (X right, Y up, Z backward) to the camera
   axes used throughout (X forward, Y left, Z up).
3. **Mounting rotation** is applied in the tracker's own frame.
4. **Nodal offset** is applied along the corrected camera axes.
5. **Zero point** is subtracted, if one has been captured.
6. **Rotation inverts** flip pan, tilt or roll.
7. **Axis mapping** picks what goes in each position field.
8. **Encode** as a FreeD packet and send over UDP.

</details>

<details>
<summary><strong>FreeD D1 packet format</strong></summary>

Each packet is 29 bytes, big-endian.

| Bytes | Field | Encoding |
|---|---|---|
| 0 | Message type | Always `0xD1` |
| 1 | Camera ID | 1 to 255 |
| 2-4 | Pan | Signed 24-bit, degrees × 32768 |
| 5-7 | Tilt | Signed 24-bit, degrees × 32768 |
| 8-10 | Roll | Signed 24-bit, degrees × 32768 |
| 11-13 | Position field 1 | Signed 24-bit, millimetres × 64 |
| 14-16 | Position field 2 | Signed 24-bit, millimetres × 64 |
| 17-19 | Position field 3 | Signed 24-bit, millimetres × 64 |
| 20-22 | Zoom | Unsigned 24-bit |
| 23-25 | Focus | Unsigned 24-bit |
| 26-27 | Spare | `0x00 0x00` |
| 28 | Checksum | `(0x40 - sum of bytes 0-27) & 0xFF` |

Angles resolve to about 0.00003° and are kept within ±180°. Positions resolve
to about 0.016 mm and saturate at about ±131 m.

</details>

<details>
<summary><strong>Coordinate frames</strong></summary>

SteamVR is right-handed and Y-up: X right, Y up, Z toward the user.

The bridge converts once, at the start, to a right-handed Z-up frame: X forward,
Y left, Z up. Forward is on X because that is what the pan, tilt and roll
extraction assumes. All offsets and the zero point work in this frame, and the
axis mapping then decides how it reaches the wire.

</details>

---

## Development

Install the test runner alongside the runtime dependency:

```powershell
pip install -r requirements-dev.txt
python -m pytest tests/ -q
```

The tests do not need SteamVR or Unreal, so they run on any operating system.

### Project layout

| File | Purpose |
|---|---|
| `bridge.py` | Entry point: the send loop and command-line interface. |
| `freed.py` | FreeD protocol encoder and decoder. |
| `tracking.py` | Pose maths: frame conversion, offsets and zero point. Does not import OpenVR. |
| `steamvr.py` | SteamVR device access, plus the simulated tracker. |
| `config.py` | Live settings, saving and presets. |
| `web_ui.py` | The control panel's web server and page. |
| `freed_monitor.py` | Packet monitor. |
| `freed_test_sender.py` | Test signal generator. |
| `tests/` | Unit tests. |

---

## Project status

The FreeD encoding, pose maths and control panel are covered by unit tests and
have been run end to end with the simulated tracker. The SteamVR device path has
not yet been verified on stage hardware. If you run it with real trackers,
issues and reports are welcome.

---

## License

Released under the [MIT License](LICENSE).
