# ROM Shortcut Creator (Windows)

A Python GUI app that scans a ROM directory and creates `.lnk` shortcuts that launch your chosen emulator directly with each ROM.

## Features

- Emulator-agnostic shortcut creation (PCSX2, Dolphin, and others).
- Configurable ROM extension filtering (comma/space separated).
- System profiles (standalone + RetroArch core systems) for quick defaults.
- Profiles can auto-fill ROM directory, output directory, emulator executable, and local artwork directory defaults.
- Customizable launch arguments and argument template.
- Shortcut names strip bracketed metadata by default (for example `[v0]`, `(USA)`, `{...}`).
- ROM table includes live filtering and status color-coding.
- Quick actions to open output and icon cache folders directly from the app.
- Default icon cache root is `%USERPROFILE%\Documents\Icons\Emulation`, storing icons at `IconRoot\{OutputFolderName}` (for example `%USERPROFILE%\Documents\Icons\Emulation\SNES`).
- SteamGridDB icon workflow:
  - Try native `.ico` first.
  - Fall back to SteamGridDB PNG and convert to `.ico`.
  - Fall back to local artwork PNG and convert to `.ico`.
- Cached generated icons in per-system cache folders.
- Persistent local settings file (`rom_shortcut_creator_config.json`, gitignored).
- Example config template (`rom_shortcut_creator_config.example.json`).

## Requirements

- Windows
- Python 3.10+
- Packages:
  - `requests`
  - `Pillow`

Install dependencies:

```powershell
python -m pip install -r requirements.txt
```

## Run

```powershell
python app.py
```

## Usage

1. Select:
   - ROM directory
   - Shortcut output directory
   - Emulator executable path
   - Extra launch arguments (optional)
   - SteamGridDB API key (optional but recommended for online art)
   - Local artwork fallback directory (optional)
   - Icon Cache Root directory (optional)
2. Set extension filters or apply a profile.
3. Click `Scan ROMs`.
4. Click `Create Shortcuts`.
5. Or click `Create All Presets` to scan/build every non-Custom preset in one run.
6. Use the ROM filter box to quickly narrow large game lists.

### Profile Defaults

Applying a profile now pre-fills these directories:

- ROM directory: `%USERPROFILE%\ROMs\{system_shortname}` (override with `RSC_ROM_ROOT`)
- Local artwork fallback: `%USERPROFILE%\Emulators\ES-DE\downloaded_media\{system_shortname}\physicalmedia` (override with `RSC_ARTWORK_ROOT`)
- Shortcut output: `%USERPROFILE%\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Emulation\{System}`
- Emulator executable: auto-detected from common install locations when possible; otherwise left blank.

### Optional Environment Overrides

You can set these environment variables to define global defaults:

- `RSC_ROM_ROOT`
- `RSC_ARTWORK_ROOT`
- `RSC_ICON_CACHE_ROOT`
- `RSC_RETROARCH_EXE`
- `RSC_RETROARCH_CORES_DIR`
- `RSC_PCSX2_EXE`
- `RSC_DOLPHIN_EXE`
- `RSC_CEMU_EXE`
- `RSC_YUZU_EXE`

## Launch Argument Template

Use these placeholders:

- `{rom}`: quoted ROM file path
- `{extra}`: text from Extra Launch Args

Examples:

- PCSX2-style:
  - Template: `{rom} {extra}`
  - Extra Args: `-batch -fullscreen -nogui`
- Dolphin-style:
  - Template: `{extra} -e {rom}`
  - Extra Args: `-b`

## Notes

- Shortcuts are created via `WScript.Shell` COM through PowerShell.
- If no icon is resolved, shortcut creation still succeeds with default icon.
- SteamGridDB matching is best-effort and failures are logged without stopping the whole run.

## Project Layout

- `app.py`: Tkinter UI and build orchestration.
- `profiles.py`: preset catalog + environment-based default path resolution.
