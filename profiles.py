from __future__ import annotations

import os
from pathlib import Path

DEFAULT_EXTENSIONS = ".chd,.iso,.rvz,.gcz,.wbfs,.bin,.cue,.cso,.nkit.iso,.wia,.elf"


def optional_env_path(name: str) -> Path | None:
    value = os.environ.get(name, "").strip()
    if not value:
        return None
    return Path(value).expanduser()


def env_path(name: str, default: Path) -> Path:
    env_value = optional_env_path(name)
    return env_value if env_value else default


def first_existing_path(*candidates: Path | None) -> str | None:
    for candidate in candidates:
        if candidate and candidate.exists():
            return str(candidate)
    return None


DEFAULT_ICON_CACHE_ROOT = env_path(
    "RSC_ICON_CACHE_ROOT",
    Path.home() / "Documents" / "Icons" / "Emulation",
)
DEFAULT_ROM_ROOT = env_path("RSC_ROM_ROOT", Path.home() / "ROMs")
DEFAULT_ARTWORK_ROOT = env_path(
    "RSC_ARTWORK_ROOT",
    Path.home() / "Emulators" / "ES-DE" / "downloaded_media",
)
LOCAL_APPDATA = env_path("LOCALAPPDATA", Path.home() / "AppData" / "Local")
DEFAULT_RETROARCH_EXE = first_existing_path(
    optional_env_path("RSC_RETROARCH_EXE"),
    Path.home() / "Emulators" / "RetroArch-Win64" / "retroarch.exe",
)
DEFAULT_RETROARCH_CORES_DIR = env_path(
    "RSC_RETROARCH_CORES_DIR",
    Path(DEFAULT_RETROARCH_EXE).parent / "cores"
    if DEFAULT_RETROARCH_EXE
    else Path.home() / "Emulators" / "RetroArch-Win64" / "cores",
)
DEFAULT_YUZU_EXE = first_existing_path(
    optional_env_path("RSC_YUZU_EXE"),
    LOCAL_APPDATA / "yuzu" / "yuzu-windows-msvc" / "yuzu.exe",
    LOCAL_APPDATA / "yuzu" / "yuzu-windows-msvc-early-access" / "yuzu.exe",
)
DEFAULT_PCSX2_EXE = first_existing_path(
    optional_env_path("RSC_PCSX2_EXE"),
    Path.home() / "Emulators" / "PCSX2" / "pcsx2-qt.exe",
)
DEFAULT_CEMU_EXE = first_existing_path(
    optional_env_path("RSC_CEMU_EXE"),
    Path.home() / "Emulators" / "Cemu_2.6" / "Cemu.exe",
)
DEFAULT_DOLPHIN_EXE = first_existing_path(
    optional_env_path("RSC_DOLPHIN_EXE"),
    Path.home() / "Emulators" / "Dolphin-x64" / "Dolphin.exe",
)
DEFAULT_OUTPUT_ROOT = (
    Path.home()
    / "AppData"
    / "Roaming"
    / "Microsoft"
    / "Windows"
    / "Start Menu"
    / "Programs"
    / "Emulation"
)


def make_profile(
    *,
    extensions: str,
    extra_args: str,
    arg_template: str,
    system_shortname: str | None = None,
    output_name: str | None = None,
    emulator_path: str | None = None,
    rom_dir: str | None = None,
    local_artwork: str | None = None,
    output_dir: str | None = None,
) -> dict[str, str]:
    profile = {
        "extensions": extensions,
        "extra_args": extra_args,
        "arg_template": arg_template,
    }
    if emulator_path:
        profile["emulator_path"] = emulator_path

    if rom_dir:
        profile["rom_dir"] = rom_dir
    elif system_shortname:
        profile["rom_dir"] = str(DEFAULT_ROM_ROOT / system_shortname)

    if local_artwork:
        profile["local_artwork"] = local_artwork
    elif system_shortname:
        profile["local_artwork"] = str(DEFAULT_ARTWORK_ROOT / system_shortname / "physicalmedia")

    if output_dir:
        profile["output_dir"] = output_dir
    elif system_shortname:
        profile["output_dir"] = str(DEFAULT_OUTPUT_ROOT / (output_name or system_shortname.upper()))

    return profile


def make_retroarch_profile(
    *,
    system_shortname: str,
    output_name: str,
    core_dll: str,
    extensions: str,
    rom_dir: str | None = None,
    local_artwork_shortname: str | None = None,
) -> dict[str, str]:
    core_path = DEFAULT_RETROARCH_CORES_DIR / core_dll
    artwork_shortname = local_artwork_shortname or system_shortname
    return make_profile(
        extensions=extensions,
        extra_args=f'-f -L "{core_path}"',
        arg_template="{extra} {rom}",
        system_shortname=system_shortname,
        output_name=output_name,
        emulator_path=DEFAULT_RETROARCH_EXE,
        rom_dir=rom_dir,
        local_artwork=str(DEFAULT_ARTWORK_ROOT / artwork_shortname / "physicalmedia"),
    )


PROFILES = {
    "Custom": make_profile(
        extensions=DEFAULT_EXTENSIONS,
        extra_args="",
        arg_template="{rom} {extra}",
    ),
    "PS2 (PCSX2)": make_profile(
        extensions=".chd,.iso,.bin,.cue,.cso,.zso",
        extra_args="-batch -fullscreen -nogui",
        arg_template="{rom} {extra}",
        system_shortname="ps2",
        output_name="PS2",
        emulator_path=DEFAULT_PCSX2_EXE,
    ),
    "Wii (Dolphin)": make_profile(
        extensions=".iso,.rvz,.wbfs,.wia,.gcz,.nkit.iso",
        extra_args="-b",
        arg_template="{extra} -e {rom}",
        system_shortname="wii",
        output_name="Wii",
        emulator_path=DEFAULT_DOLPHIN_EXE,
    ),
    "GameCube (Dolphin)": make_profile(
        extensions=".iso,.gcz,.rvz,.nkit.iso",
        extra_args="-b",
        arg_template="{extra} -e {rom}",
        system_shortname="gc",
        output_name="GameCube",
        emulator_path=DEFAULT_DOLPHIN_EXE,
    ),
    "Wii U (Cemu)": make_profile(
        extensions=".wua,.wux,.wud,.rpx,.elf",
        extra_args="-f -g",
        arg_template="{extra} {rom}",
        system_shortname="wiiu",
        output_name="Wii U",
        emulator_path=DEFAULT_CEMU_EXE,
    ),
    "Switch (Yuzu)": make_profile(
        extensions=".xci,.nsp,.nsz,.xcz",
        extra_args="-f -g",
        arg_template="{extra} {rom}",
        system_shortname="switch",
        output_name="Switch",
        emulator_path=DEFAULT_YUZU_EXE,
    ),
    "SNES (RetroArch Snes9x)": make_retroarch_profile(
        system_shortname="snes",
        output_name="SNES",
        core_dll="snes9x_libretro.dll",
        extensions=".sfc,.smc,.fig,.bs,.zip,.7z",
    ),
    "GBA (RetroArch mGBA)": make_retroarch_profile(
        system_shortname="gba",
        output_name="GBA",
        core_dll="mgba_libretro.dll",
        extensions=".gba,.zip,.7z",
    ),
    "PSX (RetroArch SwanStation)": make_retroarch_profile(
        system_shortname="psx",
        output_name="PSX",
        core_dll="swanstation_libretro.dll",
        extensions=".cue,.bin,.chd,.pbp,.m3u",
    ),
    "PlayStation (RetroArch SwanStation)": make_retroarch_profile(
        system_shortname="psx",
        output_name="PlayStation",
        core_dll="swanstation_libretro.dll",
        extensions=".cue,.bin,.chd,.pbp,.m3u",
    ),
    "Dreamcast (RetroArch Flycast)": make_retroarch_profile(
        system_shortname="dreamcast",
        output_name="Dreamcast",
        core_dll="flycast_libretro.dll",
        extensions=".chd,.gdi,.cdi,.cue,.bin,.zip,.7z",
    ),
    "Genesis (RetroArch Genesis Plus GX)": make_retroarch_profile(
        system_shortname="genesis",
        output_name="Genesis",
        core_dll="genesis_plus_gx_libretro.dll",
        extensions=".md,.gen,.bin,.smd,.zip,.7z",
    ),
    "Master System (RetroArch Genesis Plus GX)": make_retroarch_profile(
        system_shortname="mastersystem",
        output_name="Master System",
        core_dll="genesis_plus_gx_libretro.dll",
        extensions=".sms,.zip,.7z",
    ),
    "Game Gear (RetroArch Genesis Plus GX)": make_retroarch_profile(
        system_shortname="gamegear",
        output_name="Game Gear",
        core_dll="genesis_plus_gx_libretro.dll",
        extensions=".gg,.zip,.7z",
    ),
    "Sega CD (RetroArch Genesis Plus GX)": make_retroarch_profile(
        system_shortname="segacd",
        output_name="Sega CD",
        core_dll="genesis_plus_gx_libretro.dll",
        extensions=".cue,.bin,.chd,.m3u",
    ),
    "Saturn (RetroArch Beetle Saturn)": make_retroarch_profile(
        system_shortname="saturn",
        output_name="Saturn",
        core_dll="mednafen_saturn_libretro.dll",
        extensions=".cue,.bin,.chd,.iso,.ccd,.m3u",
    ),
    "FBNeo (RetroArch)": make_retroarch_profile(
        system_shortname="fbneo",
        output_name="FBNeo",
        core_dll="fbneo_libretro.dll",
        extensions=".zip,.7z",
    ),
    "MAME (RetroArch mame2003-plus)": make_retroarch_profile(
        system_shortname="mame",
        output_name="MAME",
        core_dll="mame2003_plus_libretro.dll",
        extensions=".zip,.7z",
    ),
    "ScummVM (RetroArch)": make_retroarch_profile(
        system_shortname="scummvm",
        output_name="ScummVM",
        core_dll="scummvm_libretro.dll",
        extensions=".scummvm",
    ),
    "NDS (RetroArch melonDS DS)": make_retroarch_profile(
        system_shortname="nds",
        output_name="NDS",
        core_dll="melondsds_libretro.dll",
        extensions=".nds,.zip,.7z",
    ),
    "3DS (RetroArch Citra)": make_retroarch_profile(
        system_shortname="n3ds",
        output_name="3DS",
        core_dll="citra_libretro.dll",
        extensions=".3ds,.cci,.cxi,.app,.zip,.7z",
    ),
    "PSP (RetroArch PPSSPP)": make_retroarch_profile(
        system_shortname="psp",
        output_name="PSP",
        core_dll="ppsspp_libretro.dll",
        extensions=".iso,.cso,.pbp,.elf",
    ),
}
