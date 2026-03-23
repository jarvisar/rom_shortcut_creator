from __future__ import annotations

import json
import queue
import re
import subprocess
import threading
from dataclasses import dataclass
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests
import tkinter as tk
from PIL import Image, ImageOps
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText
from profiles import DEFAULT_EXTENSIONS, DEFAULT_ICON_CACHE_ROOT, PROFILES

APP_TITLE = "ROM Shortcut Creator"
APP_VERSION = "1.1.0"
CONFIG_FILE = Path(__file__).with_name("rom_shortcut_creator_config.json")
SGDB_BASE_URL = "https://www.steamgriddb.com/api/v2"
ICON_CACHE_DIR_NAME = "_rom_shortcut_icons"

WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    "COM1",
    "COM2",
    "COM3",
    "COM4",
    "COM5",
    "COM6",
    "COM7",
    "COM8",
    "COM9",
    "LPT1",
    "LPT2",
    "LPT3",
    "LPT4",
    "LPT5",
    "LPT6",
    "LPT7",
    "LPT8",
    "LPT9",
}

RESAMPLE = Image.Resampling.LANCZOS if hasattr(Image, "Resampling") else Image.LANCZOS
BRACKETED_SEGMENT_PATTERN = re.compile(r"\[[^\]]*\]|\([^)]*\)|\{[^}]*\}")


def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*]+', "", name).strip().rstrip(".")
    if not cleaned:
        cleaned = "Unnamed"
    if cleaned.upper() in WINDOWS_RESERVED_NAMES:
        cleaned = f"{cleaned}_"
    return cleaned


def strip_bracketed_text(name: str) -> str:
    text = BRACKETED_SEGMENT_PATTERN.sub(" ", name)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\s*[-_]+\s*$", "", text).strip()
    return text


def build_shortcut_stem(name: str) -> str:
    stripped = strip_bracketed_text(name)
    return sanitize_filename(stripped or "Unnamed")


def parse_extensions(raw: str) -> list[str]:
    items = re.split(r"[,;\s]+", raw.strip().lower())
    parsed = []
    for item in items:
        if not item:
            continue
        if not item.startswith("."):
            item = f".{item}"
        parsed.append(item)
    return sorted(set(parsed))


def match_extension(path: Path, extensions: list[str]) -> str | None:
    file_name = path.name.lower()
    matches = [ext for ext in extensions if file_name.endswith(ext)]
    if not matches:
        return None
    return max(matches, key=len)


def normalize_game_name(name: str) -> str:
    text = Path(name).stem if Path(name).suffix else name
    text = text.replace("_", " ").replace(".", " ")

    # Remove common ROM metadata markers.
    text = re.sub(r"\[[^\]]+\]", " ", text)
    text = re.sub(r"\((?:USA|US|EUR|EU|JPN|JP|PAL|NTSC|Rev[^)]*|Disc[^)]*|Proto[^)]*|Beta[^)]*)\)", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"\([^)]*\d{4}[^)]*\)", " ", text)
    text = re.sub(r"\([^)]*v\d+[^)]*\)", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"\([^)]*\)", " ", text)
    text = re.sub(r"\{[^}]+\}", " ", text)
    text = re.sub(r"\b(v\d+(\.\d+)*)\b", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def build_arguments(rom_path: Path, extra_args: str, template: str) -> str:
    rom_token = f'"{rom_path}"'
    safe_template = template.strip() or "{rom} {extra}"
    if "{rom}" not in safe_template:
        safe_template = "{rom} " + safe_template

    try:
        rendered = safe_template.format(rom=rom_token, extra=extra_args.strip())
    except KeyError as exc:
        raise ValueError(f"Invalid template token: {exc}. Use only {{rom}} and {{extra}}.") from exc

    return rendered.strip()


def choose_best_candidate(query: str, candidates: list[dict[str, Any]]) -> dict[str, Any] | None:
    query_norm = normalize_game_name(query).lower()
    if not query_norm or not candidates:
        return None

    best = None
    best_score = -1.0

    for candidate in candidates:
        name = str(candidate.get("name", ""))
        cand_norm = normalize_game_name(name).lower()
        if not cand_norm:
            continue

        score = SequenceMatcher(None, query_norm, cand_norm).ratio()
        if cand_norm == query_norm:
            score += 0.4
        elif cand_norm.startswith(query_norm) or query_norm.startswith(cand_norm):
            score += 0.2

        if candidate.get("verified"):
            score += 0.05

        length_delta = abs(len(cand_norm) - len(query_norm))
        if length_delta <= 2:
            score += 0.04
        elif length_delta > 12:
            score -= 0.08

        if score > best_score:
            best = candidate
            best_score = score

    if best_score < 0.45:
        return None
    return best


def powershell_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def create_windows_shortcut(
    shortcut_path: Path,
    target_path: Path,
    arguments: str,
    icon_path: Path | None = None,
    working_directory: Path | None = None,
) -> None:
    shortcut_path.parent.mkdir(parents=True, exist_ok=True)

    if working_directory is None:
        working_directory = target_path.parent

    lines = [
        "$WshShell = New-Object -ComObject WScript.Shell",
        f"$Shortcut = $WshShell.CreateShortcut({powershell_quote(str(shortcut_path))})",
        f"$Shortcut.TargetPath = {powershell_quote(str(target_path))}",
        f"$Shortcut.Arguments = {powershell_quote(arguments)}",
        f"$Shortcut.WorkingDirectory = {powershell_quote(str(working_directory))}",
    ]

    if icon_path is not None:
        lines.append(f"$Shortcut.IconLocation = {powershell_quote(str(icon_path) + ',0')}")

    lines.append("$Shortcut.Save()")
    script = "\n".join(lines)

    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        stderr = completed.stderr.strip()
        stdout = completed.stdout.strip()
        raise RuntimeError(stderr or stdout or "PowerShell failed creating shortcut.")


@dataclass
class IconResolutionResult:
    icon_path: Path | None
    source: str


class SteamGridDBClient:
    def __init__(self, api_key: str, timeout: int = 15):
        self.api_key = api_key.strip()
        self.timeout = timeout
        self.session = requests.Session()
        self.search_cache: dict[str, list[dict[str, Any]]] = {}
        self.icon_cache: dict[Any, list[dict[str, Any]]] = {}
        self.grid_cache: dict[Any, list[dict[str, Any]]] = {}

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json", "User-Agent": f"ROMShortcutCreator/{APP_VERSION}"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _request(self, endpoint: str, params: dict[str, str] | None = None) -> list[dict[str, Any]]:
        if not self.enabled:
            return []

        url = f"{SGDB_BASE_URL}{endpoint}"
        response = self.session.get(url, headers=self._headers(), params=params or {}, timeout=self.timeout)

        if response.status_code == 401:
            raise RuntimeError("SteamGridDB authentication failed. Check your API key.")
        if response.status_code == 403:
            raise RuntimeError("SteamGridDB rejected this request (403).")
        if response.status_code == 429:
            raise RuntimeError("SteamGridDB rate limit reached (429). Try again shortly.")
        if not response.ok:
            raise RuntimeError(f"SteamGridDB request failed with status {response.status_code}.")

        payload = response.json()
        if not payload.get("success"):
            errors = payload.get("errors") or ["Unknown SteamGridDB error."]
            raise RuntimeError("; ".join(str(err) for err in errors))

        data = payload.get("data") or []
        if isinstance(data, dict):
            return [data]
        return list(data)

    def search_games(self, query: str) -> list[dict[str, Any]]:
        key = query.strip().lower()
        if not key or not self.enabled:
            return []
        if key in self.search_cache:
            return self.search_cache[key]
        data = self._request(f"/search/autocomplete/{quote(query)}")
        self.search_cache[key] = data
        return data

    def get_icons(self, game_id: int, mimes: list[str] | None = None) -> list[dict[str, Any]]:
        cache_key = (game_id, tuple(sorted(mimes or [])))
        if cache_key in self.icon_cache:
            return self.icon_cache[cache_key]

        params = {}
        if mimes:
            params["mimes"] = ",".join(mimes)

        data = self._request(f"/icons/game/{game_id}", params=params)
        self.icon_cache[cache_key] = data
        return data

    def get_grids(self, game_id: int, mimes: list[str] | None = None, dimensions: list[str] | None = None) -> list[dict[str, Any]]:
        cache_key = (game_id, tuple(sorted(mimes or [])), tuple(sorted(dimensions or [])))
        if cache_key in self.grid_cache:
            return self.grid_cache[cache_key]

        params = {}
        if mimes:
            params["mimes"] = ",".join(mimes)
        if dimensions:
            params["dimensions"] = ",".join(dimensions)

        data = self._request(f"/grids/game/{game_id}", params=params)
        self.grid_cache[cache_key] = data
        return data


class IconResolver:
    def __init__(
        self,
        sgdb_client: SteamGridDBClient,
        icon_cache_dir: Path,
        local_artwork_dir: Path | None,
        logger,
    ):
        self.sgdb = sgdb_client
        self.icon_cache_dir = icon_cache_dir
        self.icon_cache_dir.mkdir(parents=True, exist_ok=True)
        self.local_artwork_dir = local_artwork_dir if local_artwork_dir and local_artwork_dir.exists() else None
        self.log = logger
        self.game_match_cache: dict[str, dict[str, Any] | None] = {}
        self.local_index_built = False
        self.local_exact: dict[str, list[Path]] = {}
        self.local_normalized: dict[str, list[Path]] = {}

    def resolve_icon(self, rom_path: Path) -> IconResolutionResult:
        base_name = sanitize_filename(rom_path.stem)
        icon_path = self.icon_cache_dir / f"{base_name}.ico"
        if icon_path.exists():
            return IconResolutionResult(icon_path=icon_path, source="Cache")

        if self.sgdb.enabled:
            try:
                game = self._find_best_game(rom_path.stem)
            except Exception as exc:
                self.log(f"SteamGridDB lookup failed for '{rom_path.stem}': {exc}")
                game = None

            if game:
                game_id = int(game["id"])
                ico = self._download_sgdb_ico(game_id, icon_path)
                if ico:
                    return IconResolutionResult(icon_path=icon_path, source="SteamGridDB ICO")

                png = self._download_sgdb_png(game_id, icon_path)
                if png:
                    return IconResolutionResult(icon_path=icon_path, source="SteamGridDB PNG")

        local_png = self._find_local_artwork(rom_path)
        if local_png:
            self._convert_png_to_ico(local_png, icon_path)
            return IconResolutionResult(icon_path=icon_path, source="Local PNG")

        return IconResolutionResult(icon_path=None, source="No icon")

    def _find_best_game(self, game_name: str) -> dict[str, Any] | None:
        cache_key = game_name.strip().lower()
        if cache_key in self.game_match_cache:
            return self.game_match_cache[cache_key]

        normalized = normalize_game_name(game_name)
        search_terms = [normalized]
        if normalized.lower() != game_name.lower():
            search_terms.append(game_name)

        candidates: list[dict[str, Any]] = []
        for term in search_terms:
            if term:
                candidates.extend(self.sgdb.search_games(term))
            if candidates:
                break

        match = choose_best_candidate(game_name, candidates)
        self.game_match_cache[cache_key] = match
        return match

    def _download_sgdb_ico(self, game_id: int, out_ico: Path) -> bool:
        icons = self.sgdb.get_icons(game_id, mimes=["image/vnd.microsoft.icon", "image/x-icon"])
        url = self._pick_best_image_url(icons, prefer_ext=".ico", mime_hint="icon")
        if not url:
            return False
        self._download_file(url, out_ico)
        return out_ico.exists()

    def _download_sgdb_png(self, game_id: int, out_ico: Path) -> bool:
        icons_png = self.sgdb.get_icons(game_id, mimes=["image/png"])
        url = self._pick_best_image_url(icons_png, prefer_ext=".png")

        if not url:
            grids_png = self.sgdb.get_grids(
                game_id,
                mimes=["image/png"],
                dimensions=["512x512", "1024x1024", "600x900", "460x215"],
            )
            url = self._pick_best_image_url(grids_png, prefer_ext=".png")

        if not url:
            return False

        tmp_png = out_ico.with_suffix(".tmp.png")
        try:
            self._download_file(url, tmp_png)
            self._convert_png_to_ico(tmp_png, out_ico)
            return out_ico.exists()
        finally:
            if tmp_png.exists():
                tmp_png.unlink(missing_ok=True)

    @staticmethod
    def _pick_best_image_url(images: list[dict[str, Any]], prefer_ext: str | None = None, mime_hint: str | None = None) -> str | None:
        ranked: list[tuple[float, str]] = []

        for image in images:
            url = str(image.get("url", "")).strip()
            if not url:
                continue

            score = float(image.get("score") or 0)
            upvotes = float(image.get("upvotes") or 0)
            width = float(image.get("width") or 0)
            height = float(image.get("height") or 0)
            mime = str(image.get("mime", "")).lower()

            total = score + (upvotes * 0.2) + ((width * height) / 2_000_000)
            lower_url = url.lower()

            if prefer_ext and lower_url.endswith(prefer_ext.lower()):
                total += 200
            if mime_hint and mime_hint.lower() in mime:
                total += 100

            ranked.append((total, url))

        if not ranked:
            return None
        ranked.sort(key=lambda item: item[0], reverse=True)
        return ranked[0][1]

    def _download_file(self, url: str, destination: Path) -> None:
        response = requests.get(url, timeout=20)
        response.raise_for_status()
        destination.write_bytes(response.content)

    def _build_local_artwork_index(self) -> None:
        self.local_exact = {}
        self.local_normalized = {}
        self.local_index_built = True

        if not self.local_artwork_dir:
            return

        for png in self.local_artwork_dir.rglob("*.png"):
            stem_lower = png.stem.lower()
            self.local_exact.setdefault(stem_lower, []).append(png)

            norm = normalize_game_name(png.stem).lower()
            if norm:
                self.local_normalized.setdefault(norm, []).append(png)

    def _find_local_artwork(self, rom_path: Path) -> Path | None:
        if not self.local_artwork_dir:
            return None

        if not self.local_index_built:
            self._build_local_artwork_index()

        stem_lower = rom_path.stem.lower()
        exact = self.local_exact.get(stem_lower)
        if exact:
            return exact[0]

        norm = normalize_game_name(rom_path.stem).lower()
        by_norm = self.local_normalized.get(norm)
        if by_norm:
            return by_norm[0]

        best_path = None
        best_score = 0.0
        for key, paths in self.local_normalized.items():
            ratio = SequenceMatcher(None, norm, key).ratio()
            if ratio > best_score:
                best_score = ratio
                best_path = paths[0]

        if best_score >= 0.92:
            return best_path
        return None

    @staticmethod
    def _convert_png_to_ico(png_path: Path, ico_path: Path) -> None:
        with Image.open(png_path) as img:
            img = img.convert("RGBA")

            if img.width != img.height:
                side = min(img.width, img.height)
                img = ImageOps.fit(img, (side, side), method=RESAMPLE, centering=(0.5, 0.5))

            if img.width < 256:
                img = img.resize((256, 256), RESAMPLE)

            sizes = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)]
            img.save(ico_path, format="ICO", sizes=sizes)


class ROMShortcutCreatorApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(f"{APP_TITLE} {APP_VERSION}")
        self.root.geometry("1100x760")
        self.root.minsize(960, 640)
        self._configure_style()

        self.rom_dir_var = tk.StringVar()
        self.output_dir_var = tk.StringVar()
        self.emulator_path_var = tk.StringVar()
        self.extra_args_var = tk.StringVar()
        self.arg_template_var = tk.StringVar(value="{rom} {extra}")
        self.extensions_var = tk.StringVar(value=DEFAULT_EXTENSIONS)
        self.profile_var = tk.StringVar(value="Custom")
        self.api_key_var = tk.StringVar()
        self.local_artwork_var = tk.StringVar()
        self.icon_cache_root_var = tk.StringVar(value=str(DEFAULT_ICON_CACHE_ROOT))
        self.recursive_var = tk.BooleanVar(value=True)
        self.rom_filter_var = tk.StringVar()
        self.rom_count_var = tk.StringVar(value="0 shown / 0 scanned")

        self.scan_thread: threading.Thread | None = None
        self.build_thread: threading.Thread | None = None
        self.ui_queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.scanned_roms: list[Path] = []
        self.scanned_entries: list[tuple[Path, str]] = []
        self.tree_item_by_rom: dict[str, str] = {}
        self.detected_extension_by_rom: dict[str, str] = {}
        self.status_by_rom: dict[str, str] = {}
        self.icon_source_by_rom: dict[str, str] = {}

        self._build_ui()
        self._load_config()
        self.root.after(100, self._drain_ui_queue)

    def _configure_style(self) -> None:
        style = ttk.Style(self.root)
        for theme_name in ("vista", "xpnative", "clam"):
            if theme_name in style.theme_names():
                style.theme_use(theme_name)
                break
        style.configure("Treeview", rowheight=24)

    def _build_ui(self) -> None:
        main = ttk.Frame(self.root, padding=12)
        main.pack(fill=tk.BOTH, expand=True)

        settings = ttk.LabelFrame(main, text="Settings", padding=10)
        settings.pack(fill=tk.X, expand=False)
        settings.columnconfigure(1, weight=1)

        row = 0
        ttk.Label(settings, text="Profile").grid(row=row, column=0, sticky=tk.W, padx=(0, 8), pady=4)
        profile_combo = ttk.Combobox(
            settings,
            textvariable=self.profile_var,
            values=list(PROFILES.keys()),
            state="readonly",
            width=24,
        )
        profile_combo.grid(row=row, column=1, sticky=tk.W, pady=4)
        profile_combo.bind("<<ComboboxSelected>>", lambda _event: self._apply_selected_profile())
        ttk.Button(settings, text="Apply Profile", command=self._apply_selected_profile).grid(
            row=row, column=2, padx=6, pady=4, sticky=tk.W
        )

        row += 1
        self._path_row(settings, row, "ROM Directory", self.rom_dir_var, directory=True)
        row += 1
        self._path_row(settings, row, "Shortcut Output Directory", self.output_dir_var, directory=True)
        row += 1
        self._path_row(
            settings,
            row,
            "Emulator Executable",
            self.emulator_path_var,
            directory=False,
            filetypes=[("Executable", "*.exe"), ("All files", "*.*")],
        )

        row += 1
        ttk.Label(settings, text="Extra Launch Args").grid(row=row, column=0, sticky=tk.W, padx=(0, 8), pady=4)
        ttk.Entry(settings, textvariable=self.extra_args_var).grid(row=row, column=1, columnspan=2, sticky=tk.EW, pady=4)

        row += 1
        ttk.Label(settings, text="Argument Template").grid(row=row, column=0, sticky=tk.W, padx=(0, 8), pady=4)
        ttk.Entry(settings, textvariable=self.arg_template_var).grid(row=row, column=1, columnspan=2, sticky=tk.EW, pady=4)
        ttk.Label(
            settings,
            text="Use {rom} and {extra}. Example: {rom} -batch -fullscreen or {extra} -e {rom}",
            foreground="#555",
        ).grid(row=row + 1, column=1, columnspan=2, sticky=tk.W, pady=(0, 6))
        row += 2

        ttk.Label(settings, text="ROM Extensions").grid(row=row, column=0, sticky=tk.W, padx=(0, 8), pady=4)
        ttk.Entry(settings, textvariable=self.extensions_var).grid(row=row, column=1, columnspan=2, sticky=tk.EW, pady=4)
        row += 1

        ttk.Label(settings, text="SteamGridDB API Key").grid(row=row, column=0, sticky=tk.W, padx=(0, 8), pady=4)
        ttk.Entry(settings, textvariable=self.api_key_var, show="*").grid(row=row, column=1, columnspan=2, sticky=tk.EW, pady=4)
        row += 1

        self._path_row(settings, row, "Local Artwork Fallback", self.local_artwork_var, directory=True, optional=True)
        row += 1
        self._path_row(
            settings,
            row,
            "Icon Cache Root",
            self.icon_cache_root_var,
            directory=True,
            optional=True,
        )
        row += 1

        ttk.Checkbutton(
            settings,
            text="Scan ROM directory recursively",
            variable=self.recursive_var,
        ).grid(row=row, column=1, sticky=tk.W, pady=4)
        row += 1

        actions = ttk.Frame(settings)
        actions.grid(row=row, column=0, columnspan=3, sticky=tk.EW, pady=(6, 0))
        actions.columnconfigure(6, weight=1)

        self.scan_btn = ttk.Button(actions, text="Scan ROMs", command=self.start_scan)
        self.scan_btn.grid(row=0, column=0, padx=(0, 8))
        self.build_btn = ttk.Button(actions, text="Create Shortcuts", command=self.start_create_shortcuts)
        self.build_btn.grid(row=0, column=1, padx=(0, 8))
        self.build_all_btn = ttk.Button(actions, text="Create All Presets", command=self.start_create_all_presets)
        self.build_all_btn.grid(row=0, column=2, padx=(0, 8))
        self.open_output_btn = ttk.Button(actions, text="Open Output", command=self._open_output_folder)
        self.open_output_btn.grid(row=0, column=3, padx=(0, 8))
        self.open_icons_btn = ttk.Button(actions, text="Open Icons", command=self._open_icon_cache_folder)
        self.open_icons_btn.grid(row=0, column=4, padx=(0, 8))
        self.save_btn = ttk.Button(actions, text="Save Settings", command=self._save_config)
        self.save_btn.grid(row=0, column=5, padx=(0, 8))

        self.status_var = tk.StringVar(value="Ready")
        ttk.Label(actions, textvariable=self.status_var).grid(row=0, column=6, sticky=tk.E)

        table_frame = ttk.LabelFrame(main, text="ROMs", padding=10)
        table_frame.pack(fill=tk.BOTH, expand=True, pady=(12, 0))
        table_frame.columnconfigure(0, weight=1)
        table_frame.rowconfigure(1, weight=1)

        table_toolbar = ttk.Frame(table_frame)
        table_toolbar.grid(row=0, column=0, columnspan=2, sticky=tk.EW, pady=(0, 8))
        table_toolbar.columnconfigure(1, weight=1)
        ttk.Label(table_toolbar, text="Filter").grid(row=0, column=0, sticky=tk.W, padx=(0, 6))
        filter_entry = ttk.Entry(table_toolbar, textvariable=self.rom_filter_var)
        filter_entry.grid(row=0, column=1, sticky=tk.EW)
        ttk.Button(table_toolbar, text="Clear", command=lambda: self.rom_filter_var.set("")).grid(
            row=0, column=2, padx=(6, 10)
        )
        ttk.Label(table_toolbar, textvariable=self.rom_count_var).grid(row=0, column=3, sticky=tk.E)
        self.rom_filter_var.trace_add("write", lambda *_args: self._refresh_rom_table())

        columns = ("game", "ext", "status", "icon")
        self.tree = ttk.Treeview(table_frame, columns=columns, show="headings", height=16)
        self.tree.heading("game", text="Game")
        self.tree.heading("ext", text="Ext")
        self.tree.heading("status", text="Status")
        self.tree.heading("icon", text="Icon Source")
        self.tree.column("game", width=420, anchor=tk.W)
        self.tree.column("ext", width=60, anchor=tk.CENTER)
        self.tree.column("status", width=220, anchor=tk.W)
        self.tree.column("icon", width=160, anchor=tk.W)
        self.tree.tag_configure("ready", foreground="#1f2937")
        self.tree.tag_configure("created", foreground="#166534")
        self.tree.tag_configure("failed", foreground="#991b1b")
        self.tree.grid(row=1, column=0, sticky=tk.NSEW)

        tree_scroll = ttk.Scrollbar(table_frame, orient=tk.VERTICAL, command=self.tree.yview)
        tree_scroll.grid(row=1, column=1, sticky=tk.NS)
        self.tree.configure(yscrollcommand=tree_scroll.set)

        bottom = ttk.Frame(main)
        bottom.pack(fill=tk.BOTH, expand=False, pady=(12, 0))

        progress_frame = ttk.Frame(bottom)
        progress_frame.pack(fill=tk.X, expand=False)
        self.progress = ttk.Progressbar(progress_frame, mode="determinate")
        self.progress.pack(fill=tk.X, expand=True, side=tk.LEFT)
        self.progress_label_var = tk.StringVar(value="0 / 0")
        ttk.Label(progress_frame, textvariable=self.progress_label_var, width=12).pack(side=tk.LEFT, padx=(8, 0))

        log_frame = ttk.LabelFrame(bottom, text="Log", padding=10)
        log_frame.pack(fill=tk.BOTH, expand=True, pady=(8, 0))
        self.log_box = ScrolledText(log_frame, height=10, state=tk.DISABLED, wrap=tk.WORD)
        self.log_box.pack(fill=tk.BOTH, expand=True)

    def _path_row(
        self,
        parent: ttk.Frame,
        row: int,
        label: str,
        variable: tk.StringVar,
        directory: bool,
        filetypes: list[tuple[str, str]] | None = None,
        optional: bool = False,
    ) -> None:
        ttk.Label(parent, text=label + (" (optional)" if optional else "")).grid(
            row=row, column=0, sticky=tk.W, padx=(0, 8), pady=4
        )
        ttk.Entry(parent, textvariable=variable).grid(row=row, column=1, sticky=tk.EW, pady=4)

        def browse() -> None:
            if directory:
                selected = filedialog.askdirectory(title=label)
            else:
                selected = filedialog.askopenfilename(title=label, filetypes=filetypes or [("All files", "*.*")])
            if selected:
                variable.set(selected)

        ttk.Button(parent, text="Browse...", command=browse).grid(row=row, column=2, padx=6, pady=4, sticky=tk.W)

    def _apply_selected_profile(self) -> None:
        profile_name = self.profile_var.get()
        profile = PROFILES.get(profile_name)
        if not profile:
            return
        self.extensions_var.set(profile.get("extensions", DEFAULT_EXTENSIONS))
        self.extra_args_var.set(profile.get("extra_args", ""))
        self.arg_template_var.set(profile.get("arg_template", "{rom} {extra}"))

        if "rom_dir" in profile:
            self.rom_dir_var.set(profile["rom_dir"])
        if "output_dir" in profile:
            self.output_dir_var.set(profile["output_dir"])
        if "emulator_path" in profile:
            self.emulator_path_var.set(profile["emulator_path"])
        if "local_artwork" in profile:
            self.local_artwork_var.set(profile["local_artwork"])
        self._append_log(f"Applied profile '{profile_name}'.")

    def _set_busy(self, busy: bool) -> None:
        state = tk.DISABLED if busy else tk.NORMAL
        self.scan_btn.configure(state=state)
        self.build_btn.configure(state=state)
        self.build_all_btn.configure(state=state)
        self.open_output_btn.configure(state=state)
        self.open_icons_btn.configure(state=state)
        self.save_btn.configure(state=state)

    def _append_log(self, message: str) -> None:
        timestamp = datetime.now().strftime("%H:%M:%S")
        line = f"[{timestamp}] {message}\n"
        self.log_box.configure(state=tk.NORMAL)
        self.log_box.insert(tk.END, line)
        self.log_box.see(tk.END)
        self.log_box.configure(state=tk.DISABLED)

    def _open_folder(self, folder: Path, label: str) -> None:
        if not folder.exists():
            messagebox.showerror(APP_TITLE, f"{label} folder does not exist:\n{folder}")
            return
        subprocess.run(["explorer.exe", str(folder)], check=False)

    def _open_output_folder(self) -> None:
        output_raw = self.output_dir_var.get().strip()
        if not output_raw:
            messagebox.showerror(APP_TITLE, "Output directory is empty.")
            return
        output_dir = Path(output_raw)
        self._open_folder(output_dir, "Output")

    def _open_icon_cache_folder(self) -> None:
        output_raw = self.output_dir_var.get().strip()
        if not output_raw:
            messagebox.showerror(APP_TITLE, "Output directory is empty.")
            return
        output_dir = Path(output_raw)
        icon_root_raw = self.icon_cache_root_var.get().strip()
        icon_root = Path(icon_root_raw) if icon_root_raw else None
        icon_dir = self._resolve_icon_cache_dir(output_dir=output_dir, icon_cache_root=icon_root)
        self._open_folder(icon_dir, "Icon cache")

    def _enqueue(self, event_type: str, payload: Any = None) -> None:
        self.ui_queue.put((event_type, payload))

    def _drain_ui_queue(self) -> None:
        try:
            while True:
                event, payload = self.ui_queue.get_nowait()
                self._handle_ui_event(event, payload)
        except queue.Empty:
            pass
        finally:
            self.root.after(100, self._drain_ui_queue)

    def _handle_ui_event(self, event: str, payload: Any) -> None:
        if event == "log":
            self._append_log(str(payload))
            return

        if event == "status":
            self.status_var.set(str(payload))
            return

        if event == "scan_done":
            self._on_scan_done(payload)
            return

        if event == "scan_error":
            self._set_busy(False)
            self.status_var.set("Scan failed")
            messagebox.showerror(APP_TITLE, str(payload))
            self._append_log(f"Scan failed: {payload}")
            return

        if event == "build_progress":
            rom_path, status, icon_source, current, total = payload
            self._update_rom_status(rom_path, status, icon_source)
            self._set_progress(current, total)
            return

        if event == "build_done":
            self._set_busy(False)
            summary = payload
            self.status_var.set("Done")
            self._append_log(
                f"Finished: {summary['success']} created, {summary['failed']} failed, {summary['total']} total."
            )
            messagebox.showinfo(
                APP_TITLE,
                f"Finished creating shortcuts.\n\nCreated: {summary['success']}\nFailed: {summary['failed']}\nTotal: {summary['total']}",
            )
            return

        if event == "build_error":
            self._set_busy(False)
            self.status_var.set("Build failed")
            messagebox.showerror(APP_TITLE, str(payload))
            self._append_log(f"Build failed: {payload}")
            return

    def _set_progress(self, current: int, total: int) -> None:
        self.progress.configure(maximum=max(total, 1), value=current)
        self.progress_label_var.set(f"{current} / {total}")

    @staticmethod
    def _resolve_icon_cache_dir(output_dir: Path, icon_cache_root: Path | None) -> Path:
        if icon_cache_root is None:
            return output_dir / ICON_CACHE_DIR_NAME
        target_name = sanitize_filename(output_dir.name or "Icons")
        return icon_cache_root / target_name

    @staticmethod
    def _status_tag_for(status: str) -> str:
        if status.startswith("Failed"):
            return "failed"
        if status.startswith("Created"):
            return "created"
        return "ready"

    def _refresh_rom_table(self) -> None:
        filter_text = self.rom_filter_var.get().strip().lower()
        self.tree.delete(*self.tree.get_children())
        self.tree_item_by_rom = {}

        visible_entries = self.scanned_entries
        if filter_text:
            visible_entries = [
                item
                for item in self.scanned_entries
                if filter_text in item[0].stem.lower()
                or filter_text in item[0].name.lower()
                or filter_text in item[1].lower()
            ]

        for idx, (rom, ext) in enumerate(visible_entries):
            rom_key = str(rom)
            status = self.status_by_rom.get(rom_key, "Ready")
            icon_source = self.icon_source_by_rom.get(rom_key, "")
            iid = f"rom_{idx}"
            self.tree.insert(
                "",
                tk.END,
                iid=iid,
                values=(rom.stem, ext, status, icon_source),
                tags=(self._status_tag_for(status),),
            )
            self.tree_item_by_rom[rom_key] = iid

        self.rom_count_var.set(f"{len(visible_entries)} shown / {len(self.scanned_entries)} scanned")

    def _update_rom_status(self, rom_path: str, status: str, icon_source: str) -> None:
        if rom_path:
            self.status_by_rom[rom_path] = status
            self.icon_source_by_rom[rom_path] = icon_source
        iid = self.tree_item_by_rom.get(rom_path)
        if not iid:
            return
        values = list(self.tree.item(iid, "values"))
        values[2] = status
        values[3] = icon_source
        self.tree.item(iid, values=values, tags=(self._status_tag_for(status),))

    def _validate_scan_inputs(self) -> tuple[Path, list[str], bool]:
        rom_dir = Path(self.rom_dir_var.get().strip())
        if not rom_dir.exists() or not rom_dir.is_dir():
            raise ValueError("ROM directory does not exist.")

        extensions = parse_extensions(self.extensions_var.get())
        if not extensions:
            raise ValueError("No valid file extensions were configured.")

        recursive = bool(self.recursive_var.get())
        return rom_dir, extensions, recursive

    @staticmethod
    def _scan_rom_entries(rom_dir: Path, extensions: list[str], recursive: bool) -> list[tuple[Path, str]]:
        entries: list[tuple[Path, str]] = []
        candidates = rom_dir.rglob("*") if recursive else rom_dir.iterdir()
        for path in candidates:
            if not path.is_file():
                continue
            ext = match_extension(path, extensions)
            if ext:
                entries.append((path, ext))
        entries.sort(key=lambda item: item[0].name.lower())
        return entries

    def start_scan(self) -> None:
        try:
            rom_dir, extensions, recursive = self._validate_scan_inputs()
        except Exception as exc:
            messagebox.showerror(APP_TITLE, str(exc))
            return

        self._save_config()
        self._set_busy(True)
        self.status_var.set("Scanning ROMs...")
        self._append_log(f"Scanning '{rom_dir}' (recursive={recursive}) for: {', '.join(extensions)}")
        self.tree.delete(*self.tree.get_children())
        self.tree_item_by_rom = {}
        self.scanned_entries = []
        self.scanned_roms = []
        self.detected_extension_by_rom = {}
        self.status_by_rom = {}
        self.icon_source_by_rom = {}
        self.rom_count_var.set("0 shown / 0 scanned")
        self._set_progress(0, 0)

        def worker() -> None:
            try:
                entries = self._scan_rom_entries(rom_dir=rom_dir, extensions=extensions, recursive=recursive)
                self._enqueue("scan_done", entries)
            except Exception as exc:
                self._enqueue("scan_error", str(exc))

        self.scan_thread = threading.Thread(target=worker, daemon=True)
        self.scan_thread.start()

    def _on_scan_done(self, roms: list[tuple[Path, str]]) -> None:
        self.scanned_entries = list(roms)
        self.scanned_roms = [item[0] for item in roms]
        self.detected_extension_by_rom = {}
        self.status_by_rom = {}
        self.icon_source_by_rom = {}
        for rom, ext in roms:
            rom_key = str(rom)
            self.detected_extension_by_rom[rom_key] = ext
            self.status_by_rom[rom_key] = "Ready"
            self.icon_source_by_rom[rom_key] = ""
        self._refresh_rom_table()

        self._set_progress(0, len(self.scanned_roms))
        self._set_busy(False)
        self.status_var.set(f"Scan complete ({len(self.scanned_roms)} ROMs)")
        self._append_log(f"Scan complete. Found {len(self.scanned_roms)} ROM(s).")

    def _validate_build_inputs(self) -> tuple[Path, Path, Path, Path | None, list[Path], str, str, str]:
        if not self.scanned_roms:
            raise ValueError("No ROMs scanned. Click 'Scan ROMs' first.")

        output_dir = Path(self.output_dir_var.get().strip())
        output_dir.mkdir(parents=True, exist_ok=True)

        emulator_path = Path(self.emulator_path_var.get().strip())
        if not emulator_path.exists() or not emulator_path.is_file():
            raise ValueError("Emulator executable path is invalid.")

        rom_dir = Path(self.rom_dir_var.get().strip())
        if not rom_dir.exists():
            raise ValueError("ROM directory is invalid.")

        local_artwork_input = self.local_artwork_var.get().strip()
        local_artwork = Path(local_artwork_input) if local_artwork_input else None
        if local_artwork and (not local_artwork.exists() or not local_artwork.is_dir()):
            raise ValueError("Local artwork directory is invalid.")

        arg_template = self.arg_template_var.get().strip() or "{rom} {extra}"
        if "{rom}" not in arg_template:
            raise ValueError("Argument template must include {rom}.")

        return (
            rom_dir,
            output_dir,
            emulator_path,
            local_artwork,
            list(self.scanned_roms),
            self.extra_args_var.get(),
            arg_template,
            self.api_key_var.get().strip(),
        )

    def _build_name_maps(self, entries: list[tuple[Path, str]]) -> tuple[dict[str, int], dict[str, str]]:
        stem_counts: dict[str, int] = {}
        ext_by_rom: dict[str, str] = {}
        for rom, ext in entries:
            base = build_shortcut_stem(rom.stem)
            stem_counts[base] = stem_counts.get(base, 0) + 1
            ext_by_rom[str(rom)] = ext
        return stem_counts, ext_by_rom

    def _create_shortcuts_for_entries(
        self,
        *,
        entries: list[tuple[Path, str]],
        output_dir: Path,
        emulator_path: Path,
        local_artwork: Path | None,
        extra_args: str,
        arg_template: str,
        api_key: str,
        total_progress: int,
        progress_start: int = 0,
        log_prefix: str = "",
        update_table_status: bool = False,
    ) -> tuple[int, int, int]:
        prefix = f"[{log_prefix}] " if log_prefix else ""
        icon_cache_root_input = self.icon_cache_root_var.get().strip()
        icon_cache_root = Path(icon_cache_root_input) if icon_cache_root_input else None
        icon_cache_dir = self._resolve_icon_cache_dir(output_dir=output_dir, icon_cache_root=icon_cache_root)
        sgdb = SteamGridDBClient(api_key=api_key)
        resolver = IconResolver(
            sgdb_client=sgdb,
            icon_cache_dir=icon_cache_dir,
            local_artwork_dir=local_artwork,
            logger=lambda msg: self._enqueue("log", f"{prefix}{msg}"),
        )

        stem_counts, ext_by_rom = self._build_name_maps(entries)
        used_shortcut_stems: set[str] = set()
        success = 0
        failed = 0
        current = progress_start

        for rom, _ext in entries:
            rom_key = str(rom)
            status = "Created"
            icon_source = ""
            try:
                icon_result = resolver.resolve_icon(rom)
                icon_source = icon_result.source
                args = build_arguments(rom_path=rom, extra_args=extra_args, template=arg_template)
                shortcut_stem = build_shortcut_stem(rom.stem)
                ext_name = ext_by_rom.get(rom_key, rom.suffix.lower()).lstrip(".") or "rom"
                if stem_counts.get(shortcut_stem, 0) > 1:
                    shortcut_stem = sanitize_filename(f"{shortcut_stem} [{ext_name}]")

                unique_shortcut_stem = shortcut_stem
                duplicate_idx = 2
                while unique_shortcut_stem in used_shortcut_stems:
                    unique_shortcut_stem = sanitize_filename(f"{shortcut_stem} ({duplicate_idx})")
                    duplicate_idx += 1
                used_shortcut_stems.add(unique_shortcut_stem)

                shortcut_path = output_dir / f"{unique_shortcut_stem}.lnk"
                create_windows_shortcut(
                    shortcut_path=shortcut_path,
                    target_path=emulator_path,
                    arguments=args,
                    icon_path=icon_result.icon_path,
                    working_directory=emulator_path.parent,
                )
                success += 1
                self._enqueue("log", f"{prefix}Created: {shortcut_path.name}")
            except Exception as exc:
                failed += 1
                status = f"Failed: {exc}"
                if not icon_source:
                    icon_source = "Error"
                self._enqueue("log", f"{prefix}Failed: {rom.name} ({exc})")

            current += 1
            if update_table_status:
                self._enqueue("build_progress", (rom_key, status, icon_source, current, total_progress))
            else:
                self._enqueue("build_progress", ("", "", icon_source, current, total_progress))

        return success, failed, current

    def start_create_shortcuts(self) -> None:
        try:
            (
                _rom_dir,
                output_dir,
                emulator_path,
                local_artwork,
                roms,
                extra_args,
                arg_template,
                api_key,
            ) = self._validate_build_inputs()
        except Exception as exc:
            messagebox.showerror(APP_TITLE, str(exc))
            return

        icon_cache_root_input = self.icon_cache_root_var.get().strip()
        icon_cache_root = Path(icon_cache_root_input) if icon_cache_root_input else None
        if icon_cache_root is not None:
            try:
                icon_cache_root.mkdir(parents=True, exist_ok=True)
            except Exception as exc:
                messagebox.showerror(APP_TITLE, f"Icon cache root is invalid: {exc}")
                return

        self._save_config()
        self._set_busy(True)
        self.status_var.set("Creating shortcuts...")
        self._append_log(f"Creating shortcuts in '{output_dir}' for {len(roms)} ROM(s).")
        self._set_progress(0, len(roms))

        def worker() -> None:
            entries = [(rom, self.detected_extension_by_rom.get(str(rom), rom.suffix.lower())) for rom in roms]
            success, failed, _current = self._create_shortcuts_for_entries(
                entries=entries,
                output_dir=output_dir,
                emulator_path=emulator_path,
                local_artwork=local_artwork,
                extra_args=extra_args,
                arg_template=arg_template,
                api_key=api_key,
                total_progress=len(entries),
                progress_start=0,
                log_prefix="",
                update_table_status=True,
            )
            self._enqueue(
                "build_done",
                {"success": success, "failed": failed, "total": len(entries)},
            )

        self.build_thread = threading.Thread(target=worker, daemon=True)
        self.build_thread.start()

    def start_create_all_presets(self) -> None:
        self._save_config()
        self._set_busy(True)
        self.status_var.set("Running all presets...")
        self._append_log("Running all presets (excluding Custom).")
        self._set_progress(0, 0)

        recursive = bool(self.recursive_var.get())
        api_key = self.api_key_var.get().strip()
        icon_cache_root_input = self.icon_cache_root_var.get().strip()
        icon_cache_root = Path(icon_cache_root_input) if icon_cache_root_input else None
        if icon_cache_root is not None:
            try:
                icon_cache_root.mkdir(parents=True, exist_ok=True)
            except Exception as exc:
                self._set_busy(False)
                self.status_var.set("Ready")
                messagebox.showerror(APP_TITLE, f"Icon cache root is invalid: {exc}")
                return

        def worker() -> None:
            try:
                preset_jobs: list[dict[str, Any]] = []
                skipped_presets = 0

                for preset_name, profile in PROFILES.items():
                    if preset_name == "Custom":
                        continue

                    rom_dir_raw = str(profile.get("rom_dir", "")).strip()
                    output_dir_raw = str(profile.get("output_dir", "")).strip()
                    emulator_raw = str(profile.get("emulator_path", "")).strip()
                    local_artwork_raw = str(profile.get("local_artwork", "")).strip()

                    if not rom_dir_raw or not output_dir_raw or not emulator_raw:
                        skipped_presets += 1
                        self._enqueue("log", f"[{preset_name}] Skipped: missing preset paths.")
                        continue

                    rom_dir = Path(rom_dir_raw)
                    output_dir = Path(output_dir_raw)
                    emulator_path = Path(emulator_raw)
                    local_artwork = Path(local_artwork_raw) if local_artwork_raw else None

                    if not rom_dir.exists() or not rom_dir.is_dir():
                        skipped_presets += 1
                        self._enqueue("log", f"[{preset_name}] Skipped: ROM directory missing ({rom_dir}).")
                        continue
                    if not emulator_path.exists() or not emulator_path.is_file():
                        skipped_presets += 1
                        self._enqueue("log", f"[{preset_name}] Skipped: emulator missing ({emulator_path}).")
                        continue
                    if local_artwork and (not local_artwork.exists() or not local_artwork.is_dir()):
                        self._enqueue("log", f"[{preset_name}] Local artwork missing; continuing without fallback.")
                        local_artwork = None

                    extensions = parse_extensions(str(profile.get("extensions", "")))
                    if not extensions:
                        skipped_presets += 1
                        self._enqueue("log", f"[{preset_name}] Skipped: no valid extensions configured.")
                        continue

                    try:
                        entries = self._scan_rom_entries(rom_dir=rom_dir, extensions=extensions, recursive=recursive)
                    except Exception as exc:
                        skipped_presets += 1
                        self._enqueue("log", f"[{preset_name}] Skipped: scan failed ({exc}).")
                        continue

                    if not entries:
                        self._enqueue("log", f"[{preset_name}] No ROMs found, skipping.")
                        continue

                    output_dir.mkdir(parents=True, exist_ok=True)
                    preset_jobs.append(
                        {
                            "name": preset_name,
                            "output_dir": output_dir,
                            "emulator_path": emulator_path,
                            "local_artwork": local_artwork,
                            "entries": entries,
                            "extra_args": str(profile.get("extra_args", "")),
                            "arg_template": str(profile.get("arg_template", "{rom} {extra}")),
                        }
                    )

                total = sum(len(job["entries"]) for job in preset_jobs)
                self._enqueue("build_progress", ("", "", "", 0, total))

                if total == 0:
                    self._enqueue(
                        "build_done",
                        {"success": 0, "failed": 0, "total": 0},
                    )
                    if skipped_presets:
                        self._enqueue("log", f"All presets complete. Skipped presets: {skipped_presets}.")
                    return

                success = 0
                failed = 0
                current = 0

                for job in preset_jobs:
                    preset_name = job["name"]
                    output_dir = job["output_dir"]
                    emulator_path = job["emulator_path"]
                    local_artwork = job["local_artwork"]
                    entries = job["entries"]
                    extra_args = job["extra_args"]
                    arg_template = job["arg_template"] or "{rom} {extra}"

                    self._enqueue("status", f"Running preset: {preset_name}")
                    self._enqueue("log", f"[{preset_name}] Creating {len(entries)} shortcut(s) in '{output_dir}'.")
                    job_success, job_failed, current = self._create_shortcuts_for_entries(
                        entries=entries,
                        output_dir=output_dir,
                        emulator_path=emulator_path,
                        local_artwork=local_artwork,
                        extra_args=extra_args,
                        arg_template=arg_template,
                        api_key=api_key,
                        total_progress=total,
                        progress_start=current,
                        log_prefix=preset_name,
                        update_table_status=False,
                    )
                    success += job_success
                    failed += job_failed

                if skipped_presets:
                    self._enqueue("log", f"All presets complete. Skipped presets: {skipped_presets}.")
                self._enqueue("build_done", {"success": success, "failed": failed, "total": total})
            except Exception as exc:
                self._enqueue("build_error", str(exc))

        self.build_thread = threading.Thread(target=worker, daemon=True)
        self.build_thread.start()

    def _save_config(self) -> None:
        payload = {
            "rom_dir": self.rom_dir_var.get().strip(),
            "output_dir": self.output_dir_var.get().strip(),
            "emulator_path": self.emulator_path_var.get().strip(),
            "extra_args": self.extra_args_var.get(),
            "arg_template": self.arg_template_var.get(),
            "extensions": self.extensions_var.get(),
            "profile": self.profile_var.get(),
            "api_key": self.api_key_var.get(),
            "local_artwork": self.local_artwork_var.get().strip(),
            "icon_cache_root": self.icon_cache_root_var.get().strip(),
            "recursive": bool(self.recursive_var.get()),
        }
        CONFIG_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        self._append_log("Settings saved.")

    def _load_config(self) -> None:
        if not CONFIG_FILE.exists():
            return
        try:
            payload = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            return

        self.rom_dir_var.set(payload.get("rom_dir", ""))
        self.output_dir_var.set(payload.get("output_dir", ""))
        self.emulator_path_var.set(payload.get("emulator_path", ""))
        self.extra_args_var.set(payload.get("extra_args", ""))
        self.arg_template_var.set(payload.get("arg_template", "{rom} {extra}"))
        self.extensions_var.set(payload.get("extensions", DEFAULT_EXTENSIONS))
        self.profile_var.set(payload.get("profile", "Custom"))
        self.api_key_var.set(payload.get("api_key", ""))
        self.local_artwork_var.set(payload.get("local_artwork", ""))
        icon_cache_root = str(payload.get("icon_cache_root", "")).strip()
        self.icon_cache_root_var.set(icon_cache_root or str(DEFAULT_ICON_CACHE_ROOT))
        self.recursive_var.set(bool(payload.get("recursive", True)))
        self._append_log("Loaded saved settings.")


def main() -> None:
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        raise SystemExit(
            "Tkinter could not start. Ensure your Python installation includes Tcl/Tk support."
        ) from exc
    ROMShortcutCreatorApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
