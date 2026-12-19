# TURZX Lite HUD

**CPU, GPU, memory and three network paths on an 8-inch USB display.** A Python dashboard for 800 × 1280 portrait panels on Windows, with an offline preview you can run without hardware.

[简体中文](README.md) · [Full-resolution PNG](docs/preview.png) · [Example configuration](config.example.json) · [Development](CONTRIBUTING.md)

<p align="center">
  <a href="docs/preview.png"><img src="docs/preview.gif" width="360" alt="Four hardware cards above three animated paths. The first two paths share an exit." /></a>
</p>

Four cards track recent load. The density of the dots follows throughput, and lanes using the same node converge. The animation uses synthetic metrics and documentation addresses. It runs at 8 fps for the preview. The panel defaults to 4 fps.

## Try it without a panel

Download and extract the repository. Open a regular PowerShell terminal in the folder containing `main.py`. Windows 10/11 x64 with Python 3.12 or 3.13 is recommended. Only Pillow is needed for this preview.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-preview.txt
.\.venv\Scripts\python.exe main.py --demo
```

Open **`local-previews/demo.png`**. For Python 3.13 use `py -3.13 -m venv .venv` on the first line. Installation needs a package source. The demo renders offline and ignores local settings by default.

## Connect the display

The hardware target is the **TURZX 8-inch USB panel, VID:PID `1CBE:0080`**. Serial panels and other product IDs use different transports. Hardware behavior depends on the firmware, driver binding and whether another application owns the interface.

1. Install the full dependencies in the same environment. No configuration file is required.
2. Exit the vendor utility and other display applications. Check detection first.
3. Run in the foreground and press `Ctrl+C` to release the device.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py --doctor
.\.venv\Scripts\python.exe main.py --display
```

`--doctor` checks imports, settings, the libusb backend and device enumeration without printing a serial number. Add `--handshake` to open the interface and attempt a sync write. `Frame written` confirms a complete USB transfer. Inspect the panel to verify the image.

Cards and lane headers use a 6 px grid of cached, 4× supersampled dots. Load values pulse red at 85%. Temperatures turn red at 85°C for the CPU and 83°C for the GPU.

| Source | Requirements | When missing |
|---|---|---|
| CPU and system memory | psutil | Missing values show `--` |
| CPU temperature | HWiNFO64 with Shared Memory Support and a recognized package temperature reading | `--°C` |
| GPU and VRAM | NVIDIA driver with NVML, device index 0 | Unavailable metrics show `--` |
| Three network lanes | Optional HTTP(S) JSON endpoint | Synthetic traffic by default, can be disabled |

Use a [Windows driver supported by libusb](https://github.com/libusb/libusb/wiki/Windows). The project does not replace device drivers. If detection fails, check the hardware ID, cable, driver and competing processes. Repeated write failures trigger a best-effort reset and reconnection. WinUSB cannot guarantee a physical bus reset.

## Configure the HUD

```powershell
if (-not (Test-Path -LiteralPath .\config.json)) {
    Copy-Item -LiteralPath .\config.example.json -Destination .\config.json
}
```

Save as UTF-8. The display loop reloads changes. Removing a field restores its default. Invalid settings fail at startup, while an invalid edit keeps the last valid snapshot. When upgrading, migrate the fields you need into the new template. Unknown keys are rejected.

| Field | Default | Behavior |
|---|---|---|
| `rotation` | `0` | Counterclockwise 0, 90, 180 or 270 degrees. Quarter turns swap the dimensions. Prefer 0 or 180 on a portrait panel |
| `top_safe_margin` | `70` | Top clearance in pixels, 0–90 |
| `brightness` | `100` | Hardware brightness, 15–100 |
| `jpeg_quality` | `94` | USB JPEG quality, 1–100 |
| `refresh_interval_sec` | `0.25` | Target seconds between frames, 0.15–60. Sampling runs with the display loop |
| `netmap_url` | `""` | Empty disables polling. Use a complete, trusted URL, preferably HTTPS |
| `demo_netmap` | `true` | With no URL, show synthetic traffic or set false to show a disconnected view |
| `mask_network` | `false` | Replace nodes with numbered exits and hide IPs and standby nodes. Custom lane labels remain visible |
| `lanes` | See template | Exactly three entries, each with a unique `key`, a `label` and three RGB integers from 0 to 255 |
| `node_rules` | See template | Ordered rules with `pattern`, `name` and optional `sub`. Use simple patterns without groups, braces or backreferences. Use an empty array to disable mapping |
| `vram_tag`, `ram_tag` | `VRAM`, `RAM` | Short labels in the memory cards |
| `font_path` | `""` | Absolute path to a trusted local TTF, TTC or OTF file. Empty selects system fonts. Built-in labels fall back to English without Chinese glyphs |

### Optional network data

With `netmap_url` set, the client polls every two seconds. It rejects credentials in the URL and does not follow redirects. Return up to 256 KiB of UTF-8 JSON. Two consecutive errors clear stale traffic. Valid data restores the live view. The legacy fields `up_bps` and `down_bps` both use **bytes per second**. Values are summed and formatted in multiples of 1024. Match the keys in your lane configuration.

```json
{
  "wan_ip": "192.0.2.88",
  "lanes": {
    "route_a": {"node": "NODE-US (203.0.113.10)", "up_bps": 240000, "down_bps": 1850000},
    "route_b": {"node": "NODE-US (203.0.113.10)", "up_bps": 64000, "down_bps": 420000},
    "direct": {"node": "DIRECT", "up_bps": 120000, "down_bps": 980000}
  },
  "standby": [{"name": "NODE-SG (198.51.100.24)", "conns": 0}]
}
```

## Command reference

Append these arguments to `main.py`. Previews skip USB entirely. Only `--save-rotation` and `--flip` modify configuration.

| Arguments | Result |
|---|---|
| `--demo --preview local-previews/demo.png` | Render an offline PNG. Bare `--demo` uses this path |
| `--demo --use-config --preview local-previews/styled.png` | Render synthetic inputs with local styling. Private labels may appear |
| `--preview local-previews/live.png --share` | Use real metrics and hide nodes, addresses, device models and custom labels. Load and capacities remain visible |
| `--display` or no arguments | Stream live telemetry to USB as a standard user |
| `--display --demo` | Send synthetic data to the physical display with local display settings |
| `--rotation 180` | Override orientation for one preview or display session |
| `--save-rotation 180`, `--flip` | Save a setting and exit. Flip toggles 0 and 180 degrees |
| `--doctor`, `--doctor --handshake` | Inspect the backend and device, optionally write a sync packet |
| `--display --dev` | Reload trusted `hud_renderer.py` edits in an interactive session. Off by default |

## Optional Windows management

Verify foreground operation and exit that instance first. Double-click a BAT file or run `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\manage_turzx.ps1 -Action takeover` with the desired action. The script shows help without an action. **Run the HUD as a standard user.**

| Entry point | Behavior |
|---|---|
| `takeover.bat` | Check detection, record the root `TempMonitor_8` task targeting `TURZX.exe`, stop or disable it as needed and create a per-user startup shortcut after a full frame write |
| `flip.bat` | Update rotation atomically. An explicit command-line override takes precedence |
| `reset.bat` | Restart a present panel through Windows PnP. Choose a device if several match. Requires Windows 10 version 2004 or later. Exit manually started instances first |
| `restore.bat` | Remove this installation's shortcut, request a graceful shutdown and restore the recorded vendor task state |

Only task and device operations can request elevation through Windows utilities. State is stored under `%LOCALAPPDATA%\TurzxLiteHud`. A failed takeover attempts rollback. If rollback fails, keep the state and retry restore. Run `restore.bat` before moving or deleting the project. The script does not manage manually opened vendor programs, unrelated startup items or driver installations.

## Privacy, contributions and license

Use `--demo` for public screenshots. A live preview can include addresses, model names and local labels. Keep `config.json`, diagnostics, instance IDs and private endpoint data out of version control. See [Security](SECURITY.md), [Development](CONTRIBUTING.md) and [Protocol and dependencies](NOTICE.md).

An independent community project released under the [MIT License](LICENSE). No vendor affiliation.
