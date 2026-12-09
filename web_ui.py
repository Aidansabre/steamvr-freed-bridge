#!/usr/bin/env python3
"""
Browser control surface for the bridge.
=======================================
Standard library only. A ThreadingHTTPServer runs on a daemon thread while the
send loop keeps the main thread, so tuning a slider never stalls the stream.

The page is served inline: no CDN, no build step, no network access needed. A
stage machine is often firewalled or offline, and a control surface that needs
the internet to render is a control surface that fails on the day.

Binding defaults to loopback. There is no authentication here, and this moves a
live camera, so exposing it to the stage network is an explicit choice made
with --web-bind.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict

import freed
from config import ConfigStore

MAX_BODY_BYTES = 64 * 1024


def _json_response(handler: BaseHTTPRequestHandler, payload: Any, status: int = 200) -> None:
    body = json.dumps(payload).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


def make_handler(bridge):
    """Build a request handler bound to one running bridge."""

    store: ConfigStore = bridge.store

    class Handler(BaseHTTPRequestHandler):
        server_version = "MiniVPBridge/1.0"

        def log_message(self, fmt, *args):
            # The default handler logs every poll, which at 10 Hz buries the
            # bridge's own output. Errors still surface via log_error.
            pass

        # -- helpers --------------------------------------------------------

        def _read_json(self) -> Dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            if length > MAX_BODY_BYTES:
                raise ValueError("request body too large")
            return json.loads(self.rfile.read(length).decode("utf-8"))

        def _state_payload(self) -> Dict[str, Any]:
            payload = bridge.state.snapshot()
            payload["config"] = store.current.to_dict()
            payload["presets"] = store.list_presets()
            payload["axis_choices"] = list(freed.AXIS_CHOICES)
            payload["field_labels"] = list(freed.POSITION_FIELD_LABELS)
            return payload

        # -- routing --------------------------------------------------------

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                body = PAGE.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if self.path == "/api/state":
                _json_response(self, self._state_payload())
                return

            self.send_error(404)

        def do_POST(self):
            try:
                if self.path == "/api/config":
                    store.update(self._read_json())
                elif self.path == "/api/rezero":
                    bridge.request_rezero()
                elif self.path == "/api/clear-zero":
                    bridge.request_clear_zero()
                elif self.path == "/api/save":
                    store.save()
                elif self.path == "/api/preset/save":
                    name = self._read_json().get("name", "")
                    store.save_preset(name)
                elif self.path == "/api/preset/load":
                    name = self._read_json().get("name", "")
                    store.load_preset(name)
                else:
                    self.send_error(404)
                    return
            except (ValueError, KeyError, FileNotFoundError) as exc:
                _json_response(self, {"error": str(exc)}, status=400)
                return
            except Exception as exc:  # keep the server alive on surprises
                _json_response(self, {"error": repr(exc)}, status=500)
                return

            _json_response(self, self._state_payload())

    return Handler


class PortInUse(RuntimeError):
    """The UI port is already taken, most often by another bridge instance."""


def start(bridge, host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    """
    Start the UI server on a daemon thread and return it.

    Raises PortInUse rather than a bare OSError so the caller can carry on
    streaming without the UI. Losing the control page is an inconvenience;
    losing the camera feed in the middle of a take is not.
    """
    try:
        server = ThreadingHTTPServer((host, port), make_handler(bridge))
    except OSError as exc:
        raise PortInUse(
            f"cannot serve the UI on {host}:{port}: {exc}. "
            f"Another bridge is probably already running. "
            f"Use --web-port to pick a different one, or --no-ui."
        ) from exc

    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True,
                              name="web-ui")
    thread.start()
    return server


PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>MiniVP Bridge</title>
<style>
  :root {
    --bg: #14161a; --panel: #1d2026; --line: #2c313a;
    --text: #e6e9ef; --dim: #8b94a3; --accent: #4da3ff;
    --ok: #46d17f; --warn: #ffb454; --bad: #ff6b6b;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; background: var(--bg); color: var(--text);
    font: 15px/1.5 ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif;
    padding: 16px; max-width: 900px; margin-inline: auto;
  }
  h1 { font-size: 18px; margin: 0 0 4px; font-weight: 600; }
  h2 { font-size: 13px; text-transform: uppercase; letter-spacing: .07em;
       color: var(--dim); margin: 0 0 12px; font-weight: 600; }
  .panel { background: var(--panel); border: 1px solid var(--line);
           border-radius: 10px; padding: 16px; margin-bottom: 14px; }
  .row { display: flex; align-items: center; gap: 12px; margin-bottom: 10px; }
  .row:last-child { margin-bottom: 0; }
  label.name { width: 92px; flex: none; color: var(--dim); font-size: 13px; }
  input[type=range] { flex: 1; accent-color: var(--accent); height: 28px; min-width: 0; }
  input[type=number], input[type=text], select {
    background: #12141a; color: var(--text); border: 1px solid var(--line);
    border-radius: 6px; padding: 7px 9px; font: inherit; font-variant-numeric: tabular-nums;
  }
  input[type=number] { width: 96px; text-align: right; }
  button {
    background: #2a2f38; color: var(--text); border: 1px solid var(--line);
    border-radius: 7px; padding: 9px 14px; font: inherit; cursor: pointer;
  }
  button:hover { background: #333944; }
  button.primary { background: var(--accent); border-color: var(--accent); color: #07182b;
                   font-weight: 600; }
  button.primary:hover { filter: brightness(1.1); }
  .flash { animation: flash .5s ease-out; }
  @keyframes flash { from { background: var(--ok); } to { background: var(--accent); } }
  .status { display: flex; gap: 18px; flex-wrap: wrap; align-items: center;
            font-size: 13px; color: var(--dim); }
  .dot { width: 9px; height: 9px; border-radius: 50%; display: inline-block;
         margin-right: 6px; background: var(--dim); }
  .dot.ok { background: var(--ok); } .dot.bad { background: var(--bad); }
  .dot.warn { background: var(--warn); }
  table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }
  th { text-align: right; font-weight: 500; color: var(--dim); font-size: 12px;
       padding: 4px 8px; }
  th:first-child { text-align: left; }
  td { text-align: right; padding: 4px 8px; font-size: 14px; }
  td:first-child { text-align: left; color: var(--dim); font-size: 13px; }
  .toggles { display: flex; flex-wrap: wrap; gap: 8px 18px; }
  .toggles label { font-size: 13px; display: flex; align-items: center; gap: 6px;
                   cursor: pointer; }
  .hint { color: var(--dim); font-size: 12.5px; margin-top: 10px; }
  .err { color: var(--bad); font-size: 13px; min-height: 18px; }
  .grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
  @media (max-width: 640px) { .grid2 { grid-template-columns: 1fr; }
                              label.name { width: 74px; } }
</style>
</head>
<body>

<div class="panel">
  <h1>MiniVP Bridge</h1>
  <div class="status">
    <span><span id="dot" class="dot"></span><span id="status">connecting</span></span>
    <span id="tracker"></span>
    <span id="target"></span>
    <span id="rate"></span>
    <span id="counts"></span>
  </div>
  <div class="err" id="error"></div>
</div>

<div class="panel">
  <h2>Zero point</h2>
  <div class="row">
    <button class="primary" id="rezero">Re-zero &nbsp;<small>(space)</small></button>
    <button id="clearzero">Clear</button>
    <span id="zerostate" class="hint" style="margin:0"></span>
  </div>
  <div class="toggles" style="margin-top:12px">
    <label><input type="checkbox" data-cfg="zero_position"> Zero horizontal position</label>
    <label><input type="checkbox" data-cfg="zero_height"> Zero height</label>
    <label><input type="checkbox" data-cfg="zero_yaw"> Zero heading</label>
  </div>
  <div class="hint">Height is usually left alone so the floor stays where SteamVR
    room setup put it. Only the heading is captured from the camera, never the
    tilt, so a tilted camera cannot redefine level.</div>
</div>

<div class="panel">
  <h2>Nodal point offset &mdash; tracker to sensor, mm</h2>
  <div id="nodal"></div>
  <div class="hint">Measured along the camera body from the tracker's origin to
    the sensor. X forward, Y left, Z up. Get this right and the background stops
    sliding against the foreground when you pan.</div>
</div>

<div class="panel">
  <h2>Mounting rotation &mdash; degrees</h2>
  <div id="mount"></div>
  <div class="hint">Corrects a tracker not mounted square to the camera. Set this
    before the nodal offset: the offset is applied along these corrected axes.</div>
</div>

<div class="panel">
  <h2>Live output</h2>
  <table>
    <thead><tr><th></th><th>pan</th><th>tilt</th><th>roll</th>
      <th>X fwd</th><th>Y left</th><th>Z up</th></tr></thead>
    <tbody>
      <tr id="raw"><td>tracker</td></tr>
      <tr id="out"><td>sent</td></tr>
    </tbody>
  </table>
  <div class="hint">Top row is the raw tracker, bottom row is the corrected
    camera, both in source axes. The translation mapping below then decides
    which of these feeds each FreeD position field.</div>
</div>

<div class="grid2">
  <div class="panel">
    <h2>Translation mapping</h2>
    <div id="axismap"></div>
    <div class="hint">Each position field takes any source axis, in either
      direction. Source axes are the camera's own: X forward, Y left, Z up.</div>

    <h2 style="margin-top:18px">Rotation</h2>
    <div class="toggles">
      <label><input type="checkbox" data-cfg="invert_pan"> invert pan</label>
      <label><input type="checkbox" data-cfg="invert_tilt"> invert tilt</label>
      <label><input type="checkbox" data-cfg="invert_roll"> invert roll</label>
    </div>
  </div>

  <div class="panel">
    <h2>Lens encoders</h2>
    <div class="row">
      <label class="name">Zoom</label>
      <input type="range" min="0" max="4095" data-cfg="zoom" data-int="1">
      <input type="number" min="0" max="4095" data-cfg="zoom" data-int="1">
    </div>
    <div class="row">
      <label class="name">Focus</label>
      <input type="range" min="0" max="4095" data-cfg="focus" data-int="1">
      <input type="number" min="0" max="4095" data-cfg="focus" data-int="1">
    </div>
    <div class="hint">Unreal auto-ranges these by default, and a constant zero
      gives it a degenerate range. Leave them still unless UE is driving lens
      properties.</div>
  </div>
</div>

<div class="grid2">
  <div class="panel">
    <h2>Output</h2>
    <div class="row">
      <label class="name">UE address</label>
      <input type="text" data-cfg="ue_ip" style="flex:1;min-width:0">
      <input type="number" data-cfg="ue_port" data-int="1" style="width:88px">
    </div>
    <div class="row">
      <label class="name">Camera ID</label>
      <input type="number" min="1" max="255" data-cfg="camera_id" data-int="1">
      <label class="name" style="width:auto">Rate Hz</label>
      <input type="number" min="1" max="240" data-cfg="rate_hz">
    </div>
  </div>

  <div class="panel">
    <h2>Presets</h2>
    <div class="row">
      <select id="presets" style="flex:1;min-width:0"></select>
      <button id="loadpreset">Load</button>
    </div>
    <div class="row">
      <input type="text" id="presetname" placeholder="komodo 18mm" style="flex:1;min-width:0">
      <button id="savepreset">Save</button>
    </div>
    <div class="row"><button id="savecfg">Save as startup default</button></div>
    <div class="hint">A preset stores the offsets and axis conventions for one
      camera and lens, not the stage's network settings.</div>
  </div>
</div>

<script>
(function () {
  "use strict";

  var VECTORS = {
    nodal: { key: "nodal_offset_mm", labels: ["X fwd", "Y left", "Z up"],
             min: -1000, max: 1000, step: 0.5 },
    mount: { key: "mount_rotation_deg", labels: ["pan", "tilt", "roll"],
             min: -180, max: 180, step: 0.1 }
  };

  var pending = null, timer = null, dirty = {}, editing = null;

  function post(path, body) {
    return fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {})
    }).then(function (r) { return r.json(); })
      .then(function (data) {
        document.getElementById("error").textContent = data.error || "";
        if (!data.error) render(data);
        return data;
      })
      .catch(function (e) {
        document.getElementById("error").textContent = String(e);
      });
  }

  // Slider drags fire continuously. Coalesce them into at most one request
  // every 50ms so a fast drag cannot outrun the server.
  function queue(key, value) {
    dirty[key] = value;
    if (timer) return;
    timer = setTimeout(function () {
      var payload = dirty; dirty = {}; timer = null;
      post("/api/config", payload);
    }, 50);
  }

  function buildVector(containerId, spec) {
    var host = document.getElementById(containerId);
    spec.labels.forEach(function (label, i) {
      var row = document.createElement("div");
      row.className = "row";
      row.innerHTML =
        '<label class="name">' + label + '</label>' +
        '<input type="range" min="' + spec.min + '" max="' + spec.max +
        '" step="' + spec.step + '">' +
        '<input type="number" step="' + spec.step + '">';
      var range = row.querySelector('input[type=range]');
      var num = row.querySelector('input[type=number]');

      function push(value) {
        var v = parseFloat(value);
        if (!isFinite(v)) return;
        range.value = v; num.value = v;
        var current = (window.__cfg && window.__cfg[spec.key]) || [0, 0, 0];
        var next = current.slice();
        next[i] = v;
        window.__cfg[spec.key] = next;
        queue(spec.key, next);
      }
      range.addEventListener("input", function () { push(range.value); });
      num.addEventListener("input", function () { push(num.value); });
      num.addEventListener("focus", function () { editing = num; });
      num.addEventListener("blur", function () { editing = null; });
      range.dataset.vec = spec.key; range.dataset.idx = i;
      num.dataset.vec = spec.key; num.dataset.idx = i;
      host.appendChild(row);
    });
  }

  function buildAxisMap(choices, labels) {
    var host = document.getElementById("axismap");
    if (host.dataset.built === "1") return;
    host.dataset.built = "1";
    labels.forEach(function (label, i) {
      var row = document.createElement("div");
      row.className = "row";
      row.innerHTML =
        '<label class="name">field ' + (i + 1) + '</label>' +
        '<span class="hint" style="margin:0;width:82px;flex:none">' + label + '</span>' +
        '<select style="flex:1;min-width:0"></select>';
      var select = row.querySelector("select");
      choices.forEach(function (choice) {
        var option = document.createElement("option");
        option.value = choice; option.textContent = choice;
        select.appendChild(option);
      });
      select.dataset.axisIdx = i;
      select.addEventListener("change", function () {
        var current = (window.__cfg && window.__cfg.position_map) || ["+x","+y","+z"];
        var next = current.slice();
        next[i] = select.value;
        window.__cfg.position_map = next;
        queue("position_map", next);
      });
      host.appendChild(row);
    });
  }

  function bindScalars() {
    document.querySelectorAll("[data-cfg]").forEach(function (el) {
      var key = el.dataset.cfg;
      var handler = function () {
        var value;
        if (el.type === "checkbox") value = el.checked;
        else if (el.dataset.int) value = parseInt(el.value, 10);
        else if (el.type === "number") value = parseFloat(el.value);
        else value = el.value;
        if (value !== value) return;   // NaN from a half-typed number
        queue(key, value);
      };
      el.addEventListener(el.type === "checkbox" ? "change" : "input", handler);
      el.addEventListener("focus", function () { editing = el; });
      el.addEventListener("blur", function () { editing = null; });
    });
  }

  function fmt(v) { return (v >= 0 ? "+" : "") + v.toFixed(1); }

  function fillRow(id, angles, position) {
    var row = document.getElementById(id);
    while (row.children.length > 1) row.removeChild(row.lastChild);
    if (!angles) return;
    angles.concat(position).forEach(function (v) {
      var cell = document.createElement("td");
      cell.textContent = fmt(v);
      row.appendChild(cell);
    });
  }

  function render(s) {
    window.__cfg = s.config;

    var dot = document.getElementById("dot");
    var live = s.connected && s.tracking_ok;
    dot.className = "dot " + (live ? "ok" : (s.connected ? "warn" : "bad"));
    document.getElementById("status").textContent = s.status;
    document.getElementById("tracker").textContent =
      s.tracker_serial ? "tracker " + s.tracker_serial : "";
    document.getElementById("target").textContent =
      s.config.ue_ip + ":" + s.config.ue_port;
    document.getElementById("rate").textContent = s.actual_hz + " Hz";
    document.getElementById("counts").textContent =
      s.packets_sent + " sent" + (s.frames_dropped ? ", " + s.frames_dropped + " dropped" : "");
    document.getElementById("zerostate").textContent =
      s.zeroed ? "origin captured" : "using SteamVR room origin";

    fillRow("raw", s.raw_angles_deg, s.raw_position_mm);
    fillRow("out", s.angles_deg, s.position_mm);

    buildAxisMap(s.axis_choices, s.field_labels);
    document.querySelectorAll("[data-axis-idx]").forEach(function (el) {
      if (el === document.activeElement) return;
      el.value = s.config.position_map[el.dataset.axisIdx];
    });

    var presets = document.getElementById("presets");
    var joined = s.presets.join("|");
    if (presets.dataset.joined !== joined) {
      presets.dataset.joined = joined;
      presets.innerHTML = "";
      s.presets.forEach(function (name) {
        var o = document.createElement("option");
        o.value = name; o.textContent = name;
        presets.appendChild(o);
      });
    }

    // Never overwrite the control the user is currently editing.
    document.querySelectorAll("[data-cfg]").forEach(function (el) {
      if (el === editing || el === document.activeElement) return;
      var v = s.config[el.dataset.cfg];
      if (v === undefined) return;
      if (el.type === "checkbox") el.checked = !!v;
      else el.value = v;
    });
    document.querySelectorAll("[data-vec]").forEach(function (el) {
      if (el === editing || el === document.activeElement) return;
      var vec = s.config[el.dataset.vec];
      if (vec) el.value = vec[el.dataset.idx];
    });
  }

  function rezero() {
    var button = document.getElementById("rezero");
    button.classList.remove("flash");
    void button.offsetWidth;          // restart the animation
    button.classList.add("flash");
    post("/api/rezero");
  }

  buildVector("nodal", VECTORS.nodal);
  buildVector("mount", VECTORS.mount);
  bindScalars();

  document.getElementById("rezero").addEventListener("click", rezero);
  document.getElementById("clearzero").addEventListener("click", function () {
    post("/api/clear-zero");
  });
  document.getElementById("savecfg").addEventListener("click", function () {
    post("/api/save");
  });
  document.getElementById("savepreset").addEventListener("click", function () {
    var name = document.getElementById("presetname").value.trim();
    if (name) post("/api/preset/save", { name: name });
  });
  document.getElementById("loadpreset").addEventListener("click", function () {
    var name = document.getElementById("presets").value;
    if (name) post("/api/preset/load", { name: name });
  });

  // Spacebar re-zeroes, matching the one-key ergonomics of a hardware rig.
  // Ignored while typing, so it cannot fire from a preset name field.
  document.addEventListener("keydown", function (e) {
    if (e.code !== "Space") return;
    var tag = (e.target.tagName || "").toLowerCase();
    if (tag === "input" || tag === "select" || tag === "textarea") return;
    e.preventDefault();
    rezero();
  });

  function poll() {
    fetch("/api/state").then(function (r) { return r.json(); })
      .then(render)
      .catch(function () {
        document.getElementById("dot").className = "dot bad";
        document.getElementById("status").textContent = "bridge unreachable";
      });
  }
  poll();
  setInterval(poll, 100);
})();
</script>
</body>
</html>
"""
