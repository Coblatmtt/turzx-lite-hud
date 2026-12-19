# Development

Use Windows and Python 3.12 or 3.13 for the full suite. Run these commands from the repository root.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt ruff==0.17.8
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\ruff.exe format --check .
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tests\test_management.ps1
```

The Python suite uses simulated endpoints, packed sensor samples and synthetic frames. The PowerShell suite substitutes task, launch and shortcut operations in memory. It never requests elevation. GitHub Actions runs these checks on Windows. Do not request administrator access in tests.

## Where to make changes

| File | Responsibility |
|---|---|
| `main.py` | CLI, rendering lifecycle, redaction and shutdown |
| `settings.py` | Defaults, input validation and atomic updates |
| `demo.py`, `make_preview.py` | Synthetic inputs and reproducible README assets |
| `hud_renderer.py`, `transforms.py` | Dot tiles, history, network animation and rotation |
| `netmap_client.py` | Optional bounded polling and snapshot validation |
| `sensors.py` | HWiNFO, PDH, NVML and psutil |
| `usb_screen.py` | Instance guard, sync, brightness, frame transport and retries |
| `manage_turzx.ps1` | Current-user startup, task snapshot and device management |

The three-lane renderer uses fixed 6 px tiles for cards, arc-length samples for moving particles and a 58-sample history. Keep real identifiers out of accepted fixtures. For visual changes, run `.\.venv\Scripts\python.exe make_preview.py` and inspect both assets. Fonts and Pillow versions may affect pixels.

## Before proposing changes

- Include steps to reproduce a fault and a small regression test. Keep both READMEs and the example settings in sync.
- Report whether results came from the synthetic demo, a mock or a real panel. For a device test, note Windows version, driver family and display orientation. Omit serial numbers.
- Hardware validation should cover initial display, brightness, rotation, suspend/resume, unplug/reconnect and closing the process. Separately confirm that takeover and restore preserve the original task state. Perform these checks only on a machine you control.
