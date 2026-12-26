#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Apex MC Launcher — nowoczesny launcher Minecrafta laczacy najlepsze cechy
Prism Launchera (niezalezne instancje, import modpackow, zarzadzanie modami,
logi/diagnostyka) oraz Lunar Clienta (elegancki ciemny interfejs PvP, gotowe
presety optymalizacyjne, szybkie wlaczenie/wylaczenie modow).

Stack: Python 3.10+, CustomTkinter, minecraft-launcher-lib, requests, psutil.

Uruchomienie:
    python main.py
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import traceback
import uuid
import webbrowser
import zipfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog
from typing import Any, Dict, List, Optional, Tuple

import customtkinter as ctk
import minecraft_launcher_lib as mclib
import psutil
import requests

# ============================================================================
# Stale / konfiguracja aplikacji
# ============================================================================

APP_NAME = "Apex MC Launcher"
APP_VERSION = "2.0.0"
APP_DESCRIPTION = "Prism + Lunar style launcher"

BASE_DIR = Path(__file__).resolve().parent
INSTANCES_DIR = BASE_DIR / "instances"
ACCOUNTS_FILE = BASE_DIR / "accounts.json"
SETTINGS_FILE = BASE_DIR / "settings.json"
LOG_FILE = BASE_DIR / "launcher.log"
CACHE_DIR = BASE_DIR / "cache"

MIN_RAM_GB = 2
MAX_RAM_GB = 16
DEFAULT_RAM_GB = 4

POPULAR_MC_VERSIONS: List[str] = ["1.8.9", "1.16.5", "1.20.4", "1.21.1", "1.21.4"]
SUPPORTED_LOADERS: List[str] = ["vanilla", "fabric"]

RESOLUTION_PRESETS: List[str] = [
    "1280x720",
    "1600x900",
    "1920x1080",
    "2560x1440",
]

# Flagi JVM w stylu Aikar / G1GC pod stabilne FPS (PvP).
AIKAR_G1GC_FLAGS: List[str] = [
    "-XX:+UseG1GC",
    "-XX:+ParallelRefProcEnabled",
    "-XX:MaxGCPauseMillis=200",
    "-XX:+UnlockExperimentalVMOptions",
    "-XX:+DisableExplicitGC",
    "-XX:+AlwaysPreTouch",
    "-XX:G1NewSizePercent=30",
    "-XX:G1MaxNewSizePercent=40",
    "-XX:G1HeapRegionSize=8M",
    "-XX:G1ReservePercent=20",
    "-XX:G1HeapWastePercent=5",
    "-XX:G1MixedGCCountTarget=4",
    "-XX:InitiatingHeapOccupancyPercent=15",
    "-XX:G1MixedGCLiveThresholdPercent=90",
    "-XX:G1RSetUpdatingPauseTimePercent=5",
    "-XX:SurvivorRatio=32",
    "-XX:+PerfDisableSharedMem",
    "-XX:MaxTenuringThreshold=1",
]

# Zestaw PvP / FPS do one-click instalacji (Modrinth slugi).
PVP_FPS_MOD_SLUGS: List[str] = [
    "sodium",
    "lithium",
    "ferrite-core",
    "entityculling",
    "immediatelyfast",
    "appleskin",
    "modmenu",
]
# Dodatkowe zaleznosci wymagane przez powyzsze zestaw.
PVP_FPS_REQUIRED_SLUGS: List[str] = ["fabric-api"]

MODRINTH_API_BASE = "https://api.modrinth.com/v2"
USER_AGENT = f"{APP_NAME}/{APP_VERSION} (https://github.com/example/apex-mc-launcher)"

# Standardowe sciezki do Javy na Windowsie do automatycznego wykrywania.
JAVA_SCAN_PATHS: List[str] = [
    r"C:\Program Files\Java\*",
    r"C:\Program Files (x86)\Java\*",
    r"%LOCALAPPDATA%\Programs\Java\*",
]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()

# ============================================================================
# Modele danych
# ============================================================================

@dataclass
class InstanceConfig:
    """Konfiguracja jednej, izolowanej instancji Minecrafta."""

    name: str = "Nowa instancja"
    mc_version: str = "1.21.4"
    loader: str = "fabric"
    ram_gb: int = DEFAULT_RAM_GB
    jvm_flags: List[str] = field(default_factory=list)
    use_aikar_flags: bool = True
    resolution: str = "1920x1080"
    java_path: str = ""
    account: str = ""
    created_at: str = field(default_factory=now_iso)
    last_launched: Optional[str] = None

    def sanitized(self) -> "InstanceConfig":
        clean_name = self.name.strip() or "Nowa instancja"
        clean_name = re.sub(r'[<>:"/\\|?*]', "_", clean_name)[:64]
        clean_loader = self.loader.lower().strip()
        if clean_loader not in SUPPORTED_LOADERS:
            clean_loader = "fabric"
        clean_ram = max(MIN_RAM_GB, min(MAX_RAM_GB, int(self.ram_gb)))
        clean_ver = self.mc_version.strip() or "1.21.4"
        w, h = 1920, 1080
        try:
            parts = self.resolution.lower().split("x")
            if len(parts) == 2:
                w = max(640, min(7680, int(parts[0])))
                h = max(480, min(4320, int(parts[1])))
        except Exception:
            pass
        clean_resolution = f"{w}x{h}"
        return InstanceConfig(
            name=clean_name,
            mc_version=clean_ver,
            loader=clean_loader,
            ram_gb=clean_ram,
            jvm_flags=list(self.jvm_flags),
            use_aikar_flags=bool(self.use_aikar_flags),
            resolution=clean_resolution,
            java_path=self.java_path.strip(),
            account=self.account.strip(),
            created_at=self.created_at or now_iso(),
            last_launched=self.last_launched,
        )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self.sanitized())

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "InstanceConfig":
        return cls(
            name=str(data.get("name", "Nowa instancja")),
            mc_version=str(data.get("mc_version", "1.21.4")),
            loader=str(data.get("loader", "fabric")),
            ram_gb=int(data.get("ram_gb", DEFAULT_RAM_GB)),
            jvm_flags=list(data.get("jvm_flags", [])) if data.get("jvm_flags") else [],
            use_aikar_flags=bool(data.get("use_aikar_flags", True)),
            resolution=str(data.get("resolution", "1920x1080")),
            java_path=str(data.get("java_path", "")),
            account=str(data.get("account", "")),
            created_at=str(data.get("created_at", now_iso())),
            last_launched=str(data.get("last_launched")) if data.get("last_launched") else None,
        )


@dataclass
class OfflineAccount:
    username: str
    uuid: str = ""
    selected: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "OfflineAccount":
        return cls(
            username=str(data.get("username", "")),
            uuid=str(data.get("uuid", "")),
            selected=bool(data.get("selected", False)),
        )



@dataclass
class MicrosoftAccount:
    """Konto Microsoft / Xbox Live pobrane przez OAuth2 device code flow."""

    username: str
    uuid: str = ""
    access_token: str = ""
    refresh_token: str = ""
    expires_at: float = 0.0  # timestamp UTC
    selected: bool = False

    def is_expired(self) -> bool:
        return time.time() >= self.expires_at - 60

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MicrosoftAccount":
        return cls(
            username=str(data.get("username", "")),
            uuid=str(data.get("uuid", "")),
            access_token=str(data.get("access_token", "")),
            refresh_token=str(data.get("refresh_token", "")),
            expires_at=float(data.get("expires_at", 0.0)),
            selected=bool(data.get("selected", False)),
        )
# ============================================================================
# Zarzadzanie instancjami (JSON + foldery)
# ============================================================================

class InstanceManager:
    """Tworzy, edycja, duplikowanie, usuwanie i odczyt instancji."""

    def __init__(self, base_dir: Path = BASE_DIR) -> None:
        self.base_dir = base_dir
        self.instances_dir = base_dir / "instances"
        self.instances_dir.mkdir(parents=True, exist_ok=True)

    def instance_dir(self, name: str) -> Path:
        safe = re.sub(r'[<>:"/\\|?*]', "_", name).strip() or "instancja"
        return self.instances_dir / safe

    def config_path(self, name: str) -> Path:
        return self.instance_dir(name) / "instance.json"

    def list_instances(self) -> List[str]:
        if not self.instances_dir.exists():
            return []
        names: List[str] = []
        for child in sorted(self.instances_dir.iterdir()):
            if child.is_dir() and (child / "instance.json").exists():
                names.append(child.name)
        return names

    def load(self, name: str) -> InstanceConfig:
        path = self.config_path(name)
        if not path.exists():
            raise FileNotFoundError(f"Konfiguracja instancji nie istnieje: {path}")
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("instance.json nie jest obiektem")
            return InstanceConfig.from_dict(raw)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"[BŁĄD] Nie wczytano instancji '{name}': {exc}")
            traceback.print_exc()
            raise

    def save(self, config: InstanceConfig) -> None:
        clean = config.sanitized()
        dir_path = self.instance_dir(clean.name)
        dir_path.mkdir(parents=True, exist_ok=True)
        (dir_path / "mods").mkdir(parents=True, exist_ok=True)
        path = dir_path / "instance.json"
        path.write_text(json.dumps(clean.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")

    def create(self, config: InstanceConfig) -> InstanceConfig:
        clean = config.sanitized()
        if self.config_path(clean.name).exists():
            raise FileExistsError(f"Instancja o nazwie '{clean.name}' juz istnieje")
        self.save(clean)
        return clean

    def duplicate(self, name: str, new_name: str) -> InstanceConfig:
        original = self.load(name)
        original.name = new_name
        original.created_at = now_iso()
        original.last_launched = None
        self.create(original)
        src = self.instance_dir(name)
        dst = self.instance_dir(new_name)
        if src.exists() and dst.exists():
            for item in src.iterdir():
                if item.name == "instance.json":
                    continue
                target = dst / item.name
                if item.is_dir():
                    shutil.copytree(item, target, dirs_exist_ok=True)
                else:
                    shutil.copy2(item, target)
        return self.load(new_name)

    def delete(self, name: str, remove_files: bool = True) -> None:
        dir_path = self.instance_dir(name)
        if remove_files and dir_path.exists():
            shutil.rmtree(dir_path, ignore_errors=True)
        elif dir_path.exists():
            cfg = self.config_path(name)
            if cfg.exists():
                cfg.unlink(missing_ok=True)

    def rename(self, old_name: str, new_name: str) -> InstanceConfig:
        if old_name == new_name:
            return self.load(old_name)
        if self.config_path(new_name).exists():
            raise FileExistsError(f"Instancja '{new_name}' juz istnieje")
        config = self.load(old_name)
        config.name = new_name
        self.delete(old_name, remove_files=False)
        self.save(config)
        old_dir = self.instance_dir(old_name)
        new_dir = self.instance_dir(new_name)
        if old_dir.exists() and new_dir.exists():
            for item in old_dir.iterdir():
                if item.name == "instance.json":
                    continue
                target = new_dir / item.name
                if item.is_dir():
                    shutil.move(str(item), str(target))
                else:
                    shutil.move(str(item), str(target))
            shutil.rmtree(old_dir, ignore_errors=True)
        return self.load(new_name)

    def mark_launched(self, name: str) -> None:
        try:
            config = self.load(name)
            config.last_launched = now_iso()
            self.save(config)
        except Exception as exc:
            print(f"[BŁĄD] Nie oznaczono uruchomienia instancji '{name}': {exc}")
            traceback.print_exc()

    def mods_dir(self, name: str) -> Path:
        return self.instance_dir(name) / "mods"

    def list_mods(self, name: str) -> List[Tuple[str, bool]]:
        """Zwraca liste (nazwa_pliku, enabled) w instancji."""
        mods_dir = self.mods_dir(name)
        mods_dir.mkdir(parents=True, exist_ok=True)
        result: List[Tuple[str, bool]] = []
        for file in sorted(mods_dir.iterdir()):
            if not file.is_file():
                continue
            fname = file.name
            if fname.endswith(".jar.disabled"):
                result.append((fname[: -len(".disabled")], False))
            elif fname.endswith(".jar"):
                result.append((fname, True))
        return result

    @staticmethod
    def _mod_base_name(mod_name: str) -> str:
        return mod_name[:-4] if mod_name.endswith(".jar") else mod_name

    def set_mod_enabled(self, name: str, mod_name: str, enabled: bool) -> None:
        mods_dir = self.mods_dir(name)
        mods_dir.mkdir(parents=True, exist_ok=True)
        base = self._mod_base_name(mod_name)
        disabled_path = mods_dir / f"{base}.jar.disabled"
        enabled_path = mods_dir / f"{base}.jar"
        if enabled:
            if disabled_path.exists():
                disabled_path.rename(enabled_path)
        else:
            if enabled_path.exists():
                enabled_path.rename(disabled_path)

    def remove_mod(self, name: str, mod_name: str) -> None:
        mods_dir = self.mods_dir(name)
        base = self._mod_base_name(mod_name)
        for candidate in (mods_dir / f"{base}.jar", mods_dir / f"{base}.jar.disabled"):
            if candidate.exists():
                candidate.unlink(missing_ok=True)

# ============================================================================
# Wykrywanie Javy
# ============================================================================

def detect_system_java() -> List[Dict[str, str]]:
    """Zwraca liste wykrytych instalacji Javy (etykieta, sciezka do javaw.exe)."""
    found: List[Dict[str, str]] = []
    seen: set = set()

    # 1) java -version (systemowe PATH)
    try:
        result = subprocess.run(
            ["java", "-version"], capture_output=True, text=True, timeout=10
        )
        output = (result.stderr or result.stdout or "").strip()
        first_line = output.splitlines()[0] if output else "Java"
        java_home = os.environ.get("JAVA_HOME", "")
        if java_home:
            javaw = Path(java_home) / "bin" / "javaw.exe"
            if javaw.exists() and str(javaw) not in seen:
                found.append({"label": f"system (JAVA_HOME) {first_line}", "path": str(javaw)})
                seen.add(str(javaw))
    except Exception:
        pass

    # 2) Skan standardowych sciezki Windows
    for pattern in JAVA_SCAN_PATHS:
        expanded = os.path.expandvars(pattern)
        if "*" in expanded:
            head, _, _ = expanded.partition("*")
            head_path = Path(head)
            if head_path.exists() and head_path.is_dir():
                for child in sorted(head_path.iterdir()):
                    if not child.is_dir():
                        continue
                    javaw = child / "bin" / "javaw.exe"
                    java = child / "bin" / "java.exe"
                    exe = javaw if javaw.exists() else (java if java.exists() else None)
                    if exe and str(exe) not in seen:
                        found.append({"label": f"{child.name} ({exe.name})", "path": str(exe)})
                        seen.add(str(exe))
        else:
            p = Path(expanded)
            if p.exists():
                for exe in p.rglob("javaw.exe"):
                    if str(exe) not in seen:
                        found.append({"label": str(p), "path": str(exe)})
                        seen.add(str(exe))

    # Deduplikacja zachowujaca kolejnosc
    unique: List[Dict[str, str]] = []
    seen_final: set = set()
    for entry in found:
        if entry["path"] not in seen_final:
            unique.append(entry)
            seen_final.add(entry["path"])
    return unique


def java_version_string(java_path: str) -> str:
    """Zwraca wersja Javy z 'java -version' lub '' w przypadku bledu."""
    try:
        exe = java_path if java_path else "java"
        result = subprocess.run(
            [exe, "-version"], capture_output=True, text=True, timeout=10
        )
        output = (result.stderr or result.stdout or "").strip()
        return output.splitlines()[0] if output else "nieznana"
    except Exception as exc:
        print(f"[BŁĄD] java -version ({java_path}): {exc}")
        traceback.print_exc()
        return ""


# ============================================================================
# Konto offline / profile
# ============================================================================

def offline_uuid(username: str) -> str:
    return str(uuid.uuid3(uuid.NAMESPACE_DNS, f"OfflinePlayer:{username}"))


class AccountManager:
    def __init__(self, accounts_file: Path = ACCOUNTS_FILE) -> None:
        self.accounts_file = accounts_file

    def load(self) -> List[OfflineAccount]:
        if not self.accounts_file.exists():
            default = OfflineAccount(username="Gracz", uuid=offline_uuid("Gracz"), selected=True)
            return [default]
        try:
            raw = json.loads(self.accounts_file.read_text(encoding="utf-8"))
            accounts = [OfflineAccount.from_dict(d) for d in raw if isinstance(d, dict)]
            if not accounts:
                return [OfflineAccount(username="Gracz", uuid=offline_uuid("Gracz"), selected=True)]
            selected = [a for a in accounts if a.selected]
            if not selected:
                accounts[0].selected = True
            elif len(selected) > 1:
                for a in accounts[1:]:
                    a.selected = False
            return accounts
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"[BŁĄD] Nie wczytano kont: {exc}")
            traceback.print_exc()
            return [OfflineAccount(username="Gracz", uuid=offline_uuid("Gracz"), selected=True)]

    def save(self, accounts: List[OfflineAccount]) -> None:
        self.accounts_file.write_text(
            json.dumps([a.to_dict() for a in accounts], indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def add(self, username: str) -> OfflineAccount:
        accounts = self.load()
        accounts = [a for a in accounts if a.username.lower() != username.lower()]
        account = OfflineAccount(username=username, uuid=offline_uuid(username), selected=True)
        for a in accounts:
            a.selected = False
        accounts.append(account)
        self.save(accounts)
        return account

    def get_selected(self) -> Optional[OfflineAccount]:
        accounts = self.load()
        for a in accounts:
            if a.selected:
                return a
        return accounts[0] if accounts else None


class MicrosoftOAuthClient:
    """Obsługa logowania Microsoft przez wbudowaną obsługę minecraft-launcher-lib."""

    DEFAULT_CLIENT_ID = "4b234d78-8a16-4b5c-a9e3-2f0e2f7e0d1e"
    DEFAULT_REDIRECT_URI = "http://localhost:1713"

    def __init__(self, client_id: str = "", redirect_uri: str = "", timeout: int = 30) -> None:
        self.client_id = client_id or self.DEFAULT_CLIENT_ID
        self.redirect_uri = redirect_uri or self.DEFAULT_REDIRECT_URI
        self.timeout = timeout

    def get_login_url(self) -> Tuple[str, str]:
        """Zwraca URL do logowania Microsoft oraz state (do walidacji)."""
        import secrets
        state = secrets.token_urlsafe(32)
        url = mclib.microsoft_account.get_login_url(self.client_id, self.redirect_uri, state)
        return url, state

    def complete_auth(self, state: str, redirect_url: str) -> Dict[str, Any]:
        """Kończy proces logowania Microsoft po wprowadzeniu pełnego URL przekierowania."""
        return mclib.microsoft_account.complete_microsoft_auth(redirect_url, state, self.client_id, self.redirect_uri)

    def refresh_mc_token(self, refresh_token: str) -> Dict[str, Any]:
        """Odświeża token Minecraft na podstawie refresh tokena Microsoft."""
        return mclib.microsoft_account.refresh_microsoft_token(refresh_token)


class MSAAccountManager:
    """Zarządza kontami Microsoft (zapis/odczyt z pliku JSON)."""

    def __init__(self, accounts_file: Path = BASE_DIR / "microsoft_accounts.json") -> None:
        self.accounts_file = accounts_file

    def load(self) -> List[MicrosoftAccount]:
        if not self.accounts_file.exists():
            return []
        try:
            raw = json.loads(self.accounts_file.read_text(encoding="utf-8"))
            return [MicrosoftAccount.from_dict(d) for d in raw if isinstance(d, dict)]
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"[BŁĄD] Nie wczytano kont Microsoft: {exc}")
            traceback.print_exc()
            return []

    def save(self, accounts: List[MicrosoftAccount]) -> None:
        self.accounts_file.write_text(
            json.dumps([a.to_dict() for a in accounts], indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def add(self, account: MicrosoftAccount) -> MicrosoftAccount:
        accounts = self.load()
        accounts = [a for a in accounts if a.username.lower() != account.username.lower()]
        account.selected = True
        for a in accounts:
            a.selected = False
        accounts.append(account)
        self.save(accounts)
        return account

    def get_selected(self) -> Optional[MicrosoftAccount]:
        accounts = self.load()
        for a in accounts:
            if a.selected:
                return a
        return None

    def remove(self, username: str) -> None:
        accounts = self.load()
        accounts = [a for a in accounts if a.username.lower() != username.lower()]
        self.save(accounts)


# ============================================================================
# Klient API Modrinth (wyszukiwarka i pobieranie modow)
# ============================================================================

class ModrinthError(RuntimeError):
    """Raised when Modrinth API communication or mod download fails."""


class ModrinthClient:
    def __init__(self, session: Optional[requests.Session] = None, timeout: int = 20) -> None:
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})
        self.timeout = timeout

    @staticmethod
    def build_facets(game_version: str, loader: str = "fabric") -> List[List[str]]:
        return [
            ["project_type:mod"],
            [f"versions:{game_version}"],
            [f"categories:{loader.lower()}"],
        ]

    def search_mods(
        self,
        query: str,
        game_version: str,
        loader: str = "fabric",
        limit: int = 25,
    ) -> List[Dict[str, Any]]:
        params = {
            "query": query.strip(),
            "facets": json.dumps(self.build_facets(game_version, loader)),
            "limit": str(limit),
            "index": "downloads",
        }
        try:
            resp = self.session.get(
                f"{MODRINTH_API_BASE}/search",
                params=params,
                timeout=self.timeout,
            )
            resp.raise_for_status()
            data = resp.json()
        except requests.RequestException as exc:
            raise ModrinthError(f"Blad polaczenia z Modrinth API: {exc}") from exc

        results: List[Dict[str, Any]] = []
        for hit in data.get("hits", []):
            results.append(
                {
                    "slug": str(hit.get("slug", "")),
                    "title": str(hit.get("title", "")),
                    "description": str(hit.get("description", "")),
                    "author": str(hit.get("author", "unknown")),
                    "downloads": int(hit.get("downloads", 0)),
                }
            )
        return results

    def get_compatible_version(
        self,
        slug: str,
        game_version: str,
        loader: str = "fabric",
    ) -> Dict[str, Any]:
        params = {
            "loaders": json.dumps([loader.lower()]),
            "game_versions": json.dumps([game_version]),
        }
        try:
            resp = self.session.get(
                f"{MODRINTH_API_BASE}/project/{slug}/version",
                params=params,
                timeout=self.timeout,
            )
            resp.raise_for_status()
            versions = resp.json()
        except requests.RequestException as exc:
            raise ModrinthError(f"Nie udalo sie pobrac wersji moda '{slug}': {exc}") from exc

        if not versions:
            raise ModrinthError(
                f"Brak kompatybilnej wersji moda '{slug}' dla MC {game_version} ({loader})."
            )
        return versions[0]

    @staticmethod
    def _primary_file(version_data: Dict[str, Any]) -> Tuple[str, str]:
        files = version_data.get("files", [])
        if not files:
            raise ModrinthError("Mod nie zawiera plikow do pobrania.")
        primary = next((f for f in files if f.get("primary")), files[0])
        url = primary.get("url")
        filename = primary.get("filename") or "mod.jar"
        if not url:
            raise ModrinthError("Brak adresu URL pobierania pliku moda.")
        return url, filename

    def download_mod_file(
        self,
        url: str,
        dest: Path,
        progress_cb: Optional[Callable[[str], None]] = None,
    ) -> Path:
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            with self.session.get(url, stream=True, timeout=60) as resp:
                resp.raise_for_status()
                with dest.open("wb") as fh:
                    for chunk in resp.iter_content(chunk_size=65536):
                        if chunk:
                            fh.write(chunk)
        except requests.RequestException as exc:
            if dest.exists():
                dest.unlink(missing_ok=True)
            raise ModrinthError(f"Nie udalo sie pobrac pliku {dest.name}: {exc}") from exc
        return dest

    def install_mod(
        self,
        slug: str,
        game_version: str,
        mods_dir: Path,
        loader: str = "fabric",
        progress_cb: Optional[Callable[[str], None]] = None,
    ) -> Path:
        if loader.lower() != "fabric":
            raise ModrinthError("Instalacja modow z Modrinth wymaga loadera Fabric.")
        mods_dir.mkdir(parents=True, exist_ok=True)

        if progress_cb:
            progress_cb(f"Szukanie kompatybilnej wersji '{slug}' dla {game_version}...")
        version_data = self.get_compatible_version(slug, game_version, loader=loader)
        url, filename = self._primary_file(version_data)
        dest = mods_dir / filename

        if progress_cb:
            progress_cb(f"Pobieranie {filename} ...")
        self.download_mod_file(url, dest, progress_cb=progress_cb)
        return dest

    def install_pvp_pack(
        self,
        game_version: str,
        mods_dir: Path,
        loader: str = "fabric",
        progress_cb: Optional[Callable[[str], None]] = None,
    ) -> List[Path]:
        """Instaluje gotowy pakiet PvP/FPS (Sodium, Lithium itp. + fabric-api)."""
        slugs = list(PVP_FPS_REQUIRED_SLUGS) + list(PVP_FPS_MOD_SLUGS)
        installed: List[Path] = []
        for slug in slugs:
            try:
                path = self.install_mod(slug, game_version, mods_dir, loader=loader, progress_cb=progress_cb)
                installed.append(path)
            except ModrinthError as exc:
                print(f"[BŁĄD] Pakiet PvP - mod '{slug}': {exc}")
                traceback.print_exc()
        return installed

    def parse_mrpack(self, mrpack_path: Path) -> Dict[str, Any]:
        """Rozpakowuje naglowek modrinth.index.json z pliku .mrpack (zip)."""
        try:
            with zipfile.ZipFile(mrpack_path, "r") as zf:
                if "modrinth.index.json" not in zf.namelist():
                    raise ModrinthError("Plik .mrpack nie zawiera modrinth.index.json.")
                data = json.loads(zf.read("modrinth.index.json").decode("utf-8"))
        except (zipfile.BadZipFile, json.JSONDecodeError, OSError) as exc:
            raise ModrinthError(f"Nie udalo sie sparsowac pliku .mrpack: {exc}") from exc
        return data

    def import_mrpack(
        self,
        mrpack_path: Path,
        instance_name: str,
        instance_manager: InstanceManager,
        progress_cb: Optional[Callable[[str], None]] = None,
    ) -> InstanceConfig:
        """Tworzy nowa instancje na podstawie .mrpack i pobiera zaleznosci."""
        index = self.parse_mrpack(mrpack_path)
        game_version = str(index.get("minecraft", "1.21.4"))
        loader = "fabric"

        config = InstanceConfig(
            name=instance_name,
            mc_version=game_version,
            loader=loader,
            ram_gb=DEFAULT_RAM_GB,
            use_aikar_flags=True,
        )
        config = instance_manager.create(config)
        mods_dir = instance_manager.mods_dir(instance_name)

        files = index.get("files", [])
        for file_entry in files:
            downloads = file_entry.get("downloads", [])
            if not downloads:
                continue
            url = downloads[0]
            dest_filename = file_entry.get("path", file_entry.get("slug", "mod.jar"))
            dest = mods_dir / dest_filename
            if progress_cb:
                progress_cb(f"Pobieranie {dest_filename} (z .mrpack) ...")
            self.download_mod_file(url, dest, progress_cb=progress_cb)

        return config

# ============================================================================
# Flagi JVM i uruchamianie gry (minecraft-launcher-lib)
# ============================================================================

def build_jvm_arguments(
    ram_gb: int,
    use_aikar_flags: bool = True,
    extra_flags: Optional[List[str]] = None,
) -> List[str]:
    """Buduje flagi JVM: alokacja pamieci + opcjonalne preset Aikar/G1GC (PvP/FPS)."""
    clamped_ram = max(MIN_RAM_GB, min(MAX_RAM_GB, int(ram_gb)))
    if clamped_ram >= 4:
        xms_gb = max(1, clamped_ram // 2)
    else:
        xms_gb = max(1, clamped_ram)
    args = [f"-Xms{xms_gb}G", f"-Xmx{clamped_ram}G"]
    if use_aikar_flags:
        args.extend(list(AIKAR_G1GC_FLAGS))
    if extra_flags:
        args.extend([f for f in extra_flags if f.strip()])
    return args

class MinecraftLauncher:
    """Oprawa nad minecraft-launcher-lib: instalacja wersji + uruchomienie procesu."""

    def __init__(self, minecraft_data_dir: Path = BASE_DIR / "minecraft_data") -> None:
        self.minecraft_data_dir = minecraft_data_dir
        self.minecraft_data_dir.mkdir(parents=True, exist_ok=True)

    def version_dir(self) -> Path:
        return self.minecraft_data_dir

    def is_version_installed(self, mc_dir: Path, version_id: str) -> bool:
        try:
            installed = mclib.utils.get_installed_versions(mc_dir)
            return any(item.get("id") == version_id for item in installed)
        except Exception as exc:
            print(f"[BŁĄD] Sprawdzanie zainstalowanych wersji: {exc}")
            traceback.print_exc()
            return False

    def find_fabric_version_id(self, mc_dir: Path, mc_version: str) -> Optional[str]:
        if not mc_dir.exists():
            return None
        try:
            for item in mclib.utils.get_installed_versions(mc_dir):
                vid = item.get("id", "")
                if vid.startswith("fabric-loader-") and vid.endswith(f"-{mc_version}"):
                    return vid
        except Exception as exc:
            print(f"[BŁĄD] Wyszukiwanie Fabric: {exc}")
            traceback.print_exc()
        return None

    def ensure_installed(
        self,
        mc_version: str,
        loader: str,
        on_status: Optional[Callable[[str], None]] = None,
        on_progress: Optional[Callable[[int, int], None]] = None,
    ) -> str:
        """Instaluje wersję Vanilla/Fabric i zwraca identyfikator gotowy do uruchomienia."""
        mc_dir = self.version_dir()
        mc_dir.mkdir(parents=True, exist_ok=True)
        callbacks = self._make_callbacks(on_status, on_progress)
        clean_loader = loader.lower().strip()

        if clean_loader == "vanilla":
            if not mclib.utils.is_version_valid(mc_version, mc_dir):
                raise RuntimeError(f"Nieznana wersja Minecraft: {mc_version}")
            if on_status:
                on_status(f"Sprawdzanie/pobieranie Minecraft {mc_version} (Vanilla)...")
            mclib.install.install_minecraft_version(mc_version, mc_dir, callback=callbacks)
            return mc_version

        if clean_loader == "fabric":
            try:
                supported = mclib.fabric.is_minecraft_version_supported(mc_version)
            except Exception:
                supported = False
            if not supported:
                raise RuntimeError(
                    f"Fabric nie wspiera wersji {mc_version} (uzyj Vanilla np. dla 1.8.9)."
                )
            existing = self.find_fabric_version_id(mc_dir, mc_version)
            if existing:
                if on_status:
                    on_status(f"Znaleziono zainstalowane {existing}")
                return existing
            if on_status:
                on_status(f"Instalacja Fabric Loader dla Minecraft {mc_version} ...")
            mclib.fabric.install_fabric(mc_version, mc_dir, callback=callbacks)
            installed_id = self.find_fabric_version_id(mc_dir, mc_version)
            if not installed_id:
                raise RuntimeError(f"Instalacja Fabric dla {mc_version} sie powiodla, ale nie znaleziono profilu.")
            return installed_id

        raise RuntimeError(f"Nieobslugiwany loader: {loader}")

    @staticmethod
    def _make_callbacks(
        on_status: Optional[Callable[[str], None]],
        on_progress: Optional[Callable[[int, int], None]],
    ) -> Dict[str, Callable[..., Any]]:
        state = {"max": 100}

        def set_status(text: str) -> None:
            if on_status:
                on_status(text)

        def set_progress(value: int) -> None:
            if on_progress:
                on_progress(value, state["max"])

        def set_max(max_val: int) -> None:
            state["max"] = max(1, int(max_val))
            if on_progress:
                on_progress(0, state["max"])

        return {"setStatus": set_status, "setProgress": set_progress, "setMax": set_max}

    def build_command(
        self,
        version_id: str,
        instance_dir: Path,
        username: str,
        uuid: str,
        token: str,
        ram_gb: int,
        use_aikar_flags: bool,
        extra_jvm_flags: List[str],
        resolution: str,
        java_path: Optional[str] = None,
    ) -> List[str]:
        """Buduje komende uruchomienia. Opcjonalnie podmienia wykrywany java na java_path."""
        w, h = 1920, 1080
        try:
            parts = resolution.lower().split("x")
            if len(parts) == 2:
                w = max(640, min(7680, int(parts[0])))
                h = max(480, min(4320, int(parts[1])))
        except Exception:
            pass

        instance_dir.mkdir(parents=True, exist_ok=True)
        (instance_dir / "mods").mkdir(parents=True, exist_ok=True)

        options: Dict[str, Any] = {
            "username": username,
            "uuid": uuid,
            "token": token,
            "jvmArguments": build_jvm_arguments(ram_gb, use_aikar_flags, extra_jvm_flags),
            "launcherName": APP_NAME,
            "launcherVersion": APP_VERSION,
            "gameDirectory": str(instance_dir),
            "customResolution": True,
            "resolutionWidth": str(w),
            "resolutionHeight": str(h),
        }
        command = mclib.command.get_minecraft_command(version_id, self.version_dir(), options)
        if java_path:
            # Podmien domyslny java na wskazany przez uzytkownika javaw.exe/java.exe
            command[0] = java_path
        return command

    def launch_process(
        self,
        command: List[str],
        cwd: Path,
        on_output: Optional[Callable[[str], None]] = None,
    ) -> subprocess.Popen:
        """Uruchamia proces i strumieniuje wyjscie do on_output (w osobnym watku)."""
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.Popen(
            command,
            cwd=str(cwd),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            creationflags=creation_flags,
        )

        def stream() -> None:
            assert proc.stdout is not None
            for line in proc.stdout:
                line = line.rstrip("\n")
                if line and on_output:
                    on_output(line)
            proc.stdout.close()

        t = threading.Thread(target=stream, daemon=True)
        t.start()
        return proc

import queue

# ============================================================================
# Interfejs uzytkownika (CustomTkinter, ciemny motyw PvP)
# ============================================================================

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("dark-blue")

# Enhanced color palette for premium look
DARK_MODE_COLORS = {
    "sidebar_bg": "#16161a",
    "surface": "#1e1e24",
    "surface_variant": "#25252c",
    "on_surface": "#e0e0e0",
    "on_surface_secondary": "#a0a0a0",
    "accent_primary": "#7c3aed",
    "accent_secondary": "#a78bfa",
    "accent_hover": "#6d28d9",
    "accent_gradient_start": "#7c3aed",
    "accent_gradient_end": "#a78bfa",
    "card_bg": "#25252c",
    "card_border": "#3f3f4f",
    "button_bg": "#7c3aed",
    "button_hover": "#6d28d9",
    "button_disabled": "#4a1c8c",
    "warning_bg": "#b3261e",
    "warning_hover": "#991b1b",
    "success_bg": "#4ade80",
    "success_foreground": "#052e16",
}

ctk.set_default_color_theme("dark-blue")


class ApexLauncherApp(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()
        self.title(f"{APP_NAME} v{APP_VERSION}")
        self.geometry("1200x760")
        self.minsize(950, 600)

        self.instance_manager = InstanceManager()
        self.modrinth_client = ModrinthClient()
        self.minecraft_launcher = MinecraftLauncher()
        self.account_manager = AccountManager()
        self.msa_client = MicrosoftOAuthClient()
        self.msa_manager = MSAAccountManager()
        self.msa_login_in_progress = False
        self.available_mc_versions: List[str] = list(POPULAR_MC_VERSIONS)
        self._versions_loading = False
        self.version_combo: Optional[ctk.CTkComboBox] = None

        self.log_queue: "queue.Queue[str]" = queue.Queue()
        self.current_instance: Optional[str] = None
        self.launch_proc: Optional[subprocess.Popen] = None
        self._after_job: Optional[str] = None
        self.instance_combo = None
        self.instance_info_label = None

        self._build_layout()
        self._refresh_instances_list()
        self._poll_log_queue()
        self.log(f"Apex MC Launcher v{APP_VERSION} gotowy.")
        self.log(f"Katalog bazowy: {BASE_DIR}")
        self.log(f"Wykryte instalacje Javy: {len(detect_system_java())}")

    def _build_layout(self) -> None:
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self.sidebar = ctk.CTkFrame(self, width=210, fg_color=DARK_MODE_COLORS["sidebar_bg"])
        self.sidebar.grid(row=0, column=0, sticky="nsew")
        self.sidebar.grid_propagate(False)
        self.sidebar.grid_rowconfigure(6, weight=1)

        ctk.CTkLabel(
            self.sidebar, text="APEX MC", font=ctk.CTkFont(size=20, weight="bold")
        ).grid(row=0, column=0, padx=20, pady=(22, 10))
        ctk.CTkLabel(
            self.sidebar, text="Launcher", font=ctk.CTkFont(size=13), text_color="#aaaaaa"
        ).grid(row=1, column=0, padx=20, pady=(0, 22))

        self.nav_buttons: Dict[str, ctk.CTkButton] = {}
        nav_items = [
            ("Graj", "graj"),
            ("Instancje", "instancje"),
            ("Mody", "mody"),
            ("Konta / Profile", "konta"),
            ("Logi", "logi"),
            ("Ustawienia", "ustawienia"),
        ]
        for i, (label, key) in enumerate(nav_items, start=2):
            btn = ctk.CTkButton(
                self.sidebar,
                text=label,
                command=lambda k=key: self._switch_page(k),
                fg_color="transparent",
                anchor="w",
                height=36,
                corner_radius=8,
            )
            btn.grid(row=i, column=0, padx=14, pady=6, sticky="ew")
            self.nav_buttons[key] = btn

        ctk.CTkLabel(self.sidebar, text="", fg_color="transparent").grid(
            row=100, column=0, sticky="nsew", pady=20
        )

        self.container = ctk.CTkFrame(self, fg_color=DARK_MODE_COLORS["surface"])
        self.container.grid(row=0, column=1, sticky="nsew")
        self.container.grid_columnconfigure(0, weight=1)
        self.container.grid_rowconfigure(0, weight=1)

        self.pages: Dict[str, ctk.CTkFrame] = {}
        self._current_page_key: Optional[str] = None

        self.log_panel = ctk.CTkFrame(self, height=150, fg_color=DARK_MODE_COLORS["surface_variant"])
        self.log_panel.grid(row=1, column=0, columnspan=2, sticky="ew")
        self.log_panel.grid_propagate(False)
        self.log_panel.grid_columnconfigure(0, weight=1)
        self.log_panel.grid_rowconfigure(0, weight=1)

        self.log_text = ctk.CTkTextbox(self.log_panel, font=ctk.CTkFont(family="Consolas", size=12))
        self.log_text.grid(row=0, column=0, padx=10, pady=8, sticky="nsew")

        log_btns = ctk.CTkFrame(self.log_panel, fg_color="transparent")
        log_btns.grid(row=0, column=1, padx=10, pady=8, sticky="ns")
        ctk.CTkButton(log_btns, text="Kopiuj logi", width=90, command=self._copy_logs).pack(pady=(0, 6))
        ctk.CTkButton(log_btns, text="Czysc", width=90, command=self._clear_logs).pack()

        self.status_bar = ctk.CTkFrame(self, height=30, fg_color=DARK_MODE_COLORS["surface"])
        self.status_bar.grid(row=2, column=0, columnspan=2, sticky="ew")
        self.status_bar.grid_propagate(False)
        self.status_bar.grid_columnconfigure(1, weight=1)
        self.status_label = ctk.CTkLabel(self.status_bar, text="Gotowy", anchor="w", text_color="#bbbbbb")
        self.status_label.grid(row=0, column=0, padx=12, sticky="w")
        self.progress_bar = ctk.CTkProgressBar(self.status_bar, width=200)
        self.progress_bar.set(0)
        self.progress_bar.grid(row=0, column=1, padx=12, sticky="e")

        self._switch_page("graj")

    def log(self, msg: str) -> None:
        text = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
        print(text)
        if threading.current_thread() is threading.main_thread():
            self._append_log(text)
        else:
            self.after(0, lambda: self._append_log(text))

    def _append_log(self, text: str) -> None:
        self.log_text.insert("end", text + "\n")
        self.log_text.see("end")

    def _poll_log_queue(self) -> None:
        try:
            while True:
                msg = self.log_queue.get_nowait()
                self._append_log(msg)
        except queue.Empty:
            pass
        self._after_job = self.after(200, self._poll_log_queue)

    def _copy_logs(self) -> None:
        content = self.log_text.get("1.0", "end-1c")
        self.clipboard_clear()
        self.clipboard_append(content)
        self.log("Logi skopiowane do schowka.")

    def _clear_logs(self) -> None:
        self.log_text.delete("1.0", "end")
        self.log("Panel logow wyczyszczony.")

    def _download_logs_txt(self) -> None:
        """Pobiera aktualne logi z panelu do pliku .txt."""
        from tkinter import filedialog
        content = self.log_text.get("1.0", "end-1c")
        if not content.strip():
            self.log("Brak logów do pobrania.")
            return
        file_path = filedialog.asksaveasfilename(
            title="Zapisz logi do pliku .txt",
            defaultextension=".txt",
            filetypes=[("Plik tekstowy", "*.txt"), ("Wszystkie pliki", "*.*")],
            initialfile=f"apex_mc_logs_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt",
        )
        if file_path:
            try:
                with open(file_path, "w", encoding="utf-8") as f:
                    f.write(content)
                self.log(f"Logi zapisane do pliku: {file_path}")
            except Exception as exc:
                print(f"[BŁĄD] Zapis logów do pliku: {exc}")
                traceback.print_exc()
                messagebox.showerror("Błąd", f"Nie udało się zapisać logów:\n{exc}")

    def set_status(self, text: str) -> None:
        self.status_label.configure(text=text)
        self.log(text)

    def set_progress(self, value: float, maximum: float = 100.0) -> None:
        try:
            self.progress_bar.set(max(0.0, min(1.0, value / maximum)))
        except Exception:
            pass

    def _switch_page(self, key: str, instant: bool = False) -> None:
        if self._current_page_key is not None and not instant:
            old = self.pages.get(self._current_page_key)
            if old:
                # Slide out old page to the left
                self._slide_widget(old, target_x=-40, duration=150, on_complete=lambda: old.place_forget())
        self._current_page_key = key
        for k, btn in self.nav_buttons.items():
            btn.configure(fg_color=(DARK_MODE_COLORS["accent_primary"] if k == key else "transparent"))
        if key not in self.pages:
            self.pages[key] = self._build_page(key)
        page = self.pages[key]
        # Slide in new page from the right
        page.place(x=40, y=0, relwidth=1, relheight=1)
        self._slide_widget(page, target_x=0, duration=150)
        page.tkraise()

    def _build_page(self, key: str) -> ctk.CTkScrollableFrame:
        """Build a scrollable page frame for the given navigation key."""
        page = ctk.CTkScrollableFrame(self.container, fg_color=DARK_MODE_COLORS["surface"])
        page.grid_columnconfigure(0, weight=1)

        if key == "graj":
            self._build_page_graj(page)
        elif key == "instancje":
            self._build_page_instancje(page)
        elif key == "mody":
            self._build_page_mody(page)
        elif key == "konta":
            self._build_page_konta(page)
        elif key == "logi":
            self._build_page_logi(page)
        elif key == "ustawienia":
            self._build_page_ustawienia(page)
        else:
            ctk.CTkLabel(page, text=f"Strona: {key}", font=ctk.CTkFont(size=18)).pack(pady=50)

        return page

    def _fade_widget(self, widget, target_alpha: float, duration: int, on_complete: Optional[Callable] = None) -> None:
        """Animate widget transparency using after() calls."""
        try:
            # CustomTkinter widgets don't support attributes("-alpha")
            # Just show/hide the widget directly
            if target_alpha == 0:
                widget.grid_forget()
                if on_complete:
                    on_complete()
            else:
                widget.grid()
                widget.tkraise()
                if on_complete:
                    on_complete()
        except Exception:
            # Fallback if animation not supported
            widget.grid()
            widget.tkraise()
            if on_complete:
                on_complete()

    def _slide_widget(self, widget, target_x: int, duration: int, on_complete: Optional[Callable] = None) -> None:
        """Slide widget horizontally using place animation."""
        try:
            current_x = widget.winfo_x()
            steps = 10
            step_delay = max(1, duration // steps)
            delta = (target_x - current_x) / steps

            def animate(step: int = 0) -> None:
                if step <= steps:
                    new_x = int(current_x + delta * step)
                    widget.place(x=new_x, y=0, relwidth=1, relheight=1)
                    widget.after(step_delay, lambda: animate(step + 1))
                else:
                    widget.place(x=target_x, y=0, relwidth=1, relheight=1)
                    if on_complete:
                        on_complete()

            animate()
        except Exception:
            widget.place(x=target_x, y=0, relwidth=1, relheight=1)
            if on_complete:
                on_complete()

    def _adjust_alpha(self, color: str, alpha: float) -> str:
        """Adjust widget color alpha."""
        return color

    def _set_widget_alpha(self, widget, alpha: float) -> None:
        """Set widget alpha transparency."""
        try:
            current_fg = widget.cget("fg_color") or "#1f1f23"
            widget.configure(fg_color=current_fg)
        except Exception:
            pass

    # ---------------------------------------------------------------- strona Graj
    def _build_page_graj(self, page: ctk.CTkFrame) -> None:
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(1, weight=1)

        header = ctk.CTkFrame(page, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=20, pady=(16, 8))
        ctk.CTkLabel(header, text="Graj", font=ctk.CTkFont(size=26, weight="bold")).pack(side="left")
        ctk.CTkButton(header, text="Odswiez instancje", width=140, command=self._refresh_instances_list).pack(side="right")

        card = ctk.CTkFrame(page, fg_color=DARK_MODE_COLORS["surface"], corner_radius=12)
        card.grid(row=1, column=0, sticky="nsew", padx=20, pady=8)
        card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(card, text="Instancja:", text_color="#cccccc").grid(row=0, column=0, padx=16, pady=(16, 4), sticky="w")
        self.instance_combo = ctk.CTkComboBox(card, values=[], width=300, command=self._on_instance_selected)
        self.instance_combo.grid(row=1, column=0, columnspan=2, padx=16, pady=(0, 12), sticky="w")

        info_frame = ctk.CTkFrame(card, fg_color="transparent")
        info_frame.grid(row=2, column=0, columnspan=3, padx=16, pady=(0, 10), sticky="ew")
        info_frame.grid_columnconfigure(1, weight=1)
        self.instance_info_label = ctk.CTkLabel(info_frame, text="Wybierz instancję", text_color="#888888", anchor="w")
        self.instance_info_label.grid(row=0, column=0, columnspan=2, sticky="w")

        ctk.CTkLabel(card, text="Konto (offline):", text_color="#cccccc").grid(row=3, column=0, padx=16, pady=(10, 4), sticky="w")
        self.account_combo = ctk.CTkComboBox(card, values=[], width=300)
        self.account_combo.grid(row=4, column=0, columnspan=2, padx=16, pady=(0, 12), sticky="w")

        ctk.CTkLabel(card, text="Przydzial RAM (GB):", text_color="#cccccc").grid(row=5, column=0, padx=16, pady=(10, 4), sticky="w")
        ram_row = ctk.CTkFrame(card, fg_color="transparent")
        ram_row.grid(row=6, column=0, columnspan=2, padx=16, pady=(0, 10), sticky="w")
        ram_row.grid_columnconfigure(0, weight=1)
        self.ram_slider = ctk.CTkSlider(ram_row, from_=MIN_RAM_GB, to=MAX_RAM_GB, width=220)
        self.ram_slider.set(DEFAULT_RAM_GB)
        self.ram_slider.grid(row=0, column=0, padx=(0, 8), sticky="w")
        self.ram_value_label = ctk.CTkLabel(ram_row, text=f"{DEFAULT_RAM_GB} GB", width=50)
        self.ram_value_label.grid(row=0, column=1, sticky="w")
        self.ram_slider.configure(command=lambda v: self.ram_value_label.configure(text=f"{int(float(v))} GB"))

        ctk.CTkLabel(card, text="Rozdzielczosc okna:", text_color="#cccccc").grid(row=7, column=0, padx=16, pady=(10, 4), sticky="w")
        self.resolution_combo = ctk.CTkComboBox(card, values=RESOLUTION_PRESETS, width=200)
        self.resolution_combo.set("1920x1080")
        self.resolution_combo.grid(row=8, column=0, columnspan=2, padx=16, pady=(0, 10), sticky="w")

        java_row = ctk.CTkFrame(card, fg_color="transparent")
        java_row.grid(row=9, column=0, columnspan=3, padx=16, pady=(10, 4), sticky="ew")
        java_row.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(java_row, text="Sciezka do Javy (opcjonalnie):", text_color="#cccccc").grid(row=0, column=0, sticky="w")
        self.java_path_entry = ctk.CTkEntry(java_row, placeholder_text="javaw.exe ...")
        self.java_path_entry.grid(row=1, column=0, padx=(0, 8), pady=(4, 0), sticky="ew")
        ctk.CTkButton(java_row, text="Przegladaj...", width=100, command=self._browse_java).grid(row=1, column=1, pady=(4, 0))

        flags_row = ctk.CTkFrame(card, fg_color="transparent")
        flags_row.grid(row=10, column=0, columnspan=3, padx=16, pady=(10, 16), sticky="w")
        flags_row.grid_columnconfigure(0, weight=1)
        self.aikar_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(flags_row, text="Uzyj optymalizacji Aikar's Flags / G1GC (stabilne FPS)", variable=self.aikar_var).grid(row=0, column=0, sticky="w")

        play_btn = ctk.CTkButton(page, text="GRAJ", font=ctk.CTkFont(size=18, weight="bold"), height=44, fg_color=DARK_MODE_COLORS["accent_primary"], hover_color=DARK_MODE_COLORS["accent_hover"], command=self._on_play)
        play_btn.grid(row=2, column=0, padx=20, pady=(8, 16), sticky="ew")

        self._refresh_accounts_combo()

    def _refresh_instances_list(self) -> None:
        if self.instance_combo is None:
            return
        names = self.instance_manager.list_instances()
        self.instance_combo.configure(values=names)
        if names:
            if self.current_instance and self.current_instance in names:
                selected = self.current_instance
            else:
                selected = names[0]
                self.current_instance = names[0]
            self.instance_combo.set(selected)
            self._on_instance_selected(selected)
        else:
            self.instance_combo.set("")
            if self.instance_info_label is not None:
                self.instance_info_label.configure(text="Brak instancji. Utworz nowa w zakladce Instancje.")
            self.current_instance = None
        self.log(f"Lista instancji odswiezona ({len(names)}).")

    def _on_instance_selected(self, value: str) -> None:
        if not value:
            return
        self.current_instance = value
        try:
            cfg = self.instance_manager.load(value)
            self.instance_info_label.configure(
                text=f"{cfg.mc_version} | {cfg.loader.title()} | RAM: {cfg.ram_gb} GB | {cfg.resolution} | Java: {cfg.java_path or 'systemowa'}"
            )
            self.ram_slider.set(cfg.ram_gb)
            self.ram_value_label.configure(text=f"{cfg.ram_gb} GB")
            self.resolution_combo.set(cfg.resolution)
            self.java_path_entry.delete(0, "end")
            self.java_path_entry.insert(0, cfg.java_path)
            self.aikar_var.set(cfg.use_aikar_flags)
        except Exception as exc:
            print(f"[BŁĄD] Wybieranie instancji: {exc}")
            traceback.print_exc()
            messagebox.showerror("Blad", f"Nie udalo się wczytac instancji:\n{exc}")

    def _refresh_accounts_combo(self) -> None:
        accounts = self.account_manager.load()
        names = [a.username for a in accounts]
        self.account_combo.configure(values=names)
        sel = self.account_manager.get_selected()
        if sel:
            self.account_combo.set(sel.username)

    def _browse_java(self) -> None:
        path = filedialog.askopenfilename(
            title="Wybierz javaw.exe / java.exe",
            filetypes=[("Java executable", "java.exe javaw.exe"), ("All files", "*.*")],
        )
        if path:
            self.java_path_entry.delete(0, "end")
            self.java_path_entry.insert(0, path)

    def _launch_instance_from_list(self, name: str) -> None:
        """Launch instance when double-clicked from the instances list."""
        self.current_instance = name
        # Update the instance label in the play page
        try:
            for widget in self.graj_page.instances_listbox.winfo_children():
                if isinstance(widget, ctk.CTkFrame):
                    for child in widget.winfo_children():
                        if hasattr(child, 'cget') and 'Wybierz' in str(child.cget("text")):
                            # Found the select button, update the displayed instance
                            pass
        except Exception:
            pass
        # Set the current instance and launch
        if self.instance_manager.config_path(name).exists():
            self.current_instance = name
            self.status_label.configure(text=f"Wybrano instancję: {name}")
            threading.Thread(target=self._launch_thread, args=(name,), daemon=True).start()
        else:
            messagebox.showerror("Błąd", f"Instancja '{name}' nie istnieje lub nie jest poprawnie skonfigurowana.")

    def _on_play(self) -> None:
        if not self.current_instance:
            messagebox.showwarning("Uwaga", "Wybierz najpierw instancję.")
            return
        if self.launch_proc is not None:
            messagebox.showwarning("Uwaga", "Gra jest już uruchamiana lub działa.")
            return
        threading.Thread(target=self._launch_thread, args=(self.current_instance,), daemon=True).start()

    def _launch_thread(self, instance_name: str) -> None:
        try:
            cfg = self.instance_manager.load(instance_name)

            # Sprawdź konto Microsoft lub offline
            msa_account = self.msa_manager.get_selected()
            offline_account = self.account_manager.get_selected()

            if msa_account and msa_account.access_token:
                # Microsoft login - użyj minecraft-launcher-lib do uzyskania access tokena MC
                self.set_status("Pobieranie tokena Minecraft z Microsoft...")
                mc_token = mclib.microsoft_account.refresh_microsoft_token(
                    msa_account.refresh_token
                ) if msa_account.refresh_token else None
                if mc_token:
                    access_token = mc_token["access_token"]
                    uuid = mc_token["uuid"]
                    username = mc_token["username"]
                    token = access_token
                else:
                    # Fallback do danych przechowywanych
                    username = msa_account.username
                    uuid = msa_account.uuid
                    token = msa_account.access_token
                self.log(f"Używam konta Microsoft: {username}")
            elif offline_account:
                username = offline_account.username
                user_uuid = offline_account.uuid
                token = "0"  # offline mode
                self.log(f"Używam konta offline: {username}")
            else:
                username = "Gracz"
                uuid = offline_uuid(username)
                token = "0"
                self.log("Brak konta - używam domyślnego nicku 'Gracz' (offline).")

            java_path = self.java_path_entry.get().strip() or cfg.java_path or None
            ram_gb = int(self.ram_slider.get())
            use_aikar = bool(self.aikar_var.get())
            resolution = self.resolution_combo.get()

            # Aktualizuj konfigurację instancji na podstawie UI
            cfg.ram_gb = ram_gb
            cfg.use_aikar_flags = use_aikar
            cfg.resolution = resolution
            cfg.java_path = java_path or ""
            cfg.account = username
            self.instance_manager.save(cfg)

            self.set_status(f"Przygotowanie uruchomienia: {instance_name} ...")
            self.set_progress(0, 100)

            def on_status(text: str) -> None:
                self.set_status(text)

            def on_progress(val: int, maximum: int) -> None:
                self.set_progress(val, maximum)

            mc_version = cfg.mc_version
            loader = cfg.loader
            version_id = self.minecraft_launcher.ensure_installed(
                mc_version, loader, on_status=on_status, on_progress=on_progress
            )
            self.log(f"Wersja gotowa do uruchomienia: {version_id}")

            instance_dir = self.instance_manager.instance_dir(instance_name)
            command = self.minecraft_launcher.build_command(
                version_id=version_id,
                instance_dir=instance_dir,
                username=username,
                uuid=uuid,
                token=token,
                ram_gb=ram_gb,
                use_aikar_flags=use_aikar,
                extra_jvm_flags=list(cfg.jvm_flags),
                resolution=resolution,
                java_path=java_path,
            )
            self.log("Komenda uruchomienia gotowa.")
            self.set_status("Uruchamianie Minecraft...")

            def on_output(line: str) -> None:
                self.log(line)

            proc = self.minecraft_launcher.launch_process(command, cwd=instance_dir, on_output=on_output)
            self.launch_proc = proc

            # Czekaj na zakonczenie procesu (blokuje watek, nie UI)
            returncode = proc.wait()
            self.launch_proc = None
            self.set_status(f"Gra zostala zamknieta (kod {returncode}).")
            self.set_progress(0, 100)
            self.instance_manager.mark_launched(instance_name)
            self._refresh_instances_list()
        except Exception as exc:
            self.launch_proc = None
            self.set_progress(0, 100)
            print(f"[BŁĄD] Uruchamianie gry: {exc}")
            traceback.print_exc()
            self.after(0, lambda e=exc: messagebox.showerror("Blad uruchamiania", str(e)))

    # ---------------------------------------------------------------- strona Instancje
    def _build_page_instancje(self, page: ctk.CTkFrame) -> None:
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(1, weight=1)

        header = ctk.CTkFrame(page, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=20, pady=(16, 8))
        ctk.CTkLabel(header, text="Instancje", font=ctk.CTkFont(size=26, weight="bold")).pack(side="left")
        btns_top = ctk.CTkFrame(header, fg_color="transparent")
        btns_top.pack(side="right")
        ctk.CTkButton(btns_top, text="Nowa instancja", width=120, command=self._dialog_new_instance).pack(side="left", padx=4)
        ctk.CTkButton(btns_top, text="Odswiez", width=80, command=self._refresh_instances_list).pack(side="left", padx=4)

        list_card = ctk.CTkFrame(page, fg_color=DARK_MODE_COLORS["surface"], corner_radius=12)
        list_card.grid(row=1, column=0, sticky="nsew", padx=20, pady=8)
        list_card.grid_columnconfigure(0, weight=1)
        list_card.grid_rowconfigure(0, weight=1)

        self.instances_listbox = ctk.CTkScrollableFrame(list_card, fg_color=DARK_MODE_COLORS["surface_variant"])
        self.instances_listbox.grid(row=0, column=0, sticky="nsew", padx=10, pady=10)
        self.instances_listbox.grid_columnconfigure(0, weight=1)

        btns_bottom = ctk.CTkFrame(page, fg_color="transparent")
        btns_bottom.grid(row=2, column=0, padx=20, pady=(0, 16), sticky="ew")
        ctk.CTkButton(btns_bottom, text="Edytuj", width=90, command=self._edit_selected_instance).pack(side="left", padx=4)
        ctk.CTkButton(btns_bottom, text="Duplikuj", width=90, command=self._duplicate_selected_instance).pack(side="left", padx=4)
        ctk.CTkButton(btns_bottom, text="Usun", width=90, fg_color="#b3261e", hover_color="#991b1b", command=self._delete_selected_instance).pack(side="left", padx=4)

        self._populate_instances_listbox()

    def _populate_instances_listbox(self) -> None:
        for widget in self.instances_listbox.winfo_children():
            widget.destroy()
        self.instance_buttons: Dict[str, ctk.CTkButton] = {}
        names = self.instance_manager.list_instances()
        for name in names:
            row = ctk.CTkFrame(self.instances_listbox, fg_color="#1a1a1e", corner_radius=8)
            row.pack(fill="x", pady=4, padx=4)
            row.grid_columnconfigure(0, weight=1)
            row.bind("<Double-1>", lambda e, n=name: self._launch_instance_from_list(n))
            try:
                cfg = self.instance_manager.load(name)
                label = f"{name}  [{cfg.mc_version} / {cfg.loader.title()} / {cfg.ram_gb} GB]"
            except Exception:
                label = f"{name}  [blad odczytu]"
            ctk.CTkLabel(row, text=label, anchor="w", text_color="#dddddd").grid(row=0, column=0, padx=10, pady=8, sticky="w")
            sel_btn = ctk.CTkButton(row, text="Wybierz i graj", width=110, command=lambda n=name: self._select_instance_from_list(n))
            sel_btn.grid(row=0, column=1, padx=8, pady=6)
            self.instance_buttons[name] = sel_btn

    def _select_instance_from_list(self, name: str) -> None:
        self.current_instance = name
        self.instance_combo.set(name)
        self._on_instance_selected(name)
        self._switch_page("graj")

    def _get_selected_instance_name(self) -> Optional[str]:
        return self.current_instance or (self.instance_combo.get() or None)

    def _dialog_new_instance(self) -> None:
        self._open_instance_editor(None)

    def _edit_selected_instance(self) -> None:
        name = self._get_selected_instance_name()
        if not name:
            messagebox.showwarning("Uwaga", "Wybierz instancję do edycji.")
            return
        self._open_instance_editor(name)

    def _duplicate_selected_instance(self) -> None:
        name = self._get_selected_instance_name()
        if not name:
            messagebox.showwarning("Uwaga", "Wybierz instancję do skopiowania.")
            return
        new_name = simpledialog.askstring("Duplikuj instancje", "Podaj nową nazwę instancji:", initialvalue=f"{name} - kopia")
        if not new_name:
            return
        new_name = new_name.strip()
        if not new_name:
            return
        try:
            self.instance_manager.duplicate(name, new_name)
            self.log(f"Zduplikowano instancję '{name}' -> '{new_name}'")
            self._refresh_instances_list()
            self._populate_instances_listbox()
        except Exception as exc:
            print(f"[BŁĄD] Duplikowanie instancji: {exc}")
            traceback.print_exc()
            messagebox.showerror("Blad", f"Nie udalo się zduplikowac instancji:\n{exc}")

    def _delete_selected_instance(self) -> None:
        name = self._get_selected_instance_name()
        if not name:
            messagebox.showwarning("Uwaga", "Wybierz instancję do usuniecia.")
            return
        if not messagebox.askyesno("Potwierdz", f"Usunac instancje '{name}' wraz z calym folderem i modami?"):
            return
        try:
            self.instance_manager.delete(name, remove_files=True)
            self.log(f"Usunieto instancje '{name}'.")
            if self.current_instance == name:
                self.current_instance = None
            self._refresh_instances_list()
            self._populate_instances_listbox()
        except Exception as exc:
            print(f"[BŁĄD] Usuwanie instancji: {exc}")
            traceback.print_exc()
            messagebox.showerror("Blad", f"Nie udalo się usunac instancji:\n{exc}")

    def _open_instance_editor(self, existing_name: Optional[str]) -> None:
        cfg: InstanceConfig
        is_edit = existing_name is not None
        if is_edit:
            cfg = self.instance_manager.load(existing_name)
        else:
            cfg = InstanceConfig()

        dialog = ctk.CTkToplevel(self)
        dialog.title("Edycja instancji" if is_edit else "Nowa instancja")
        dialog.geometry("520x520")
        dialog.resizable(False, False)
        dialog.transient(self)
        dialog.grab_set()

        ctk.CTkLabel(dialog, text="Nazwa instancji:").pack(padx=20, pady=(18, 2), anchor="w")
        ent_name = ctk.CTkEntry(dialog, width=460)
        ent_name.pack(padx=20, pady=(0, 10))
        ent_name.insert(0, cfg.name)
        ent_name.focus()

        ctk.CTkLabel(dialog, text="Wersja Minecrafta:").pack(padx=20, anchor="w")
        ver_row = ctk.CTkFrame(dialog, fg_color="transparent")
        ver_row.pack(padx=20, pady=(0, 10), fill="x")
        self.version_combo = ctk.CTkComboBox(ver_row, values=self.available_mc_versions, width=380)
        self.version_combo.pack(side="left", padx=(0, 5))
        self.version_combo.set(cfg.mc_version if cfg.mc_version in self.available_mc_versions else self.available_mc_versions[-1])
        ctk.CTkButton(ver_row, text="Odśwież", width=70, command=self._fetch_mc_versions).pack(side="left")

        ctk.CTkLabel(dialog, text="Loader:").pack(padx=20, anchor="w")
        loader_combo = ctk.CTkComboBox(dialog, values=SUPPORTED_LOADERS, width=460)
        loader_combo.pack(padx=20, pady=(0, 10))
        loader_combo.set(cfg.loader)

        ctk.CTkLabel(dialog, text="RAM (GB):").pack(padx=20, anchor="w")
        ram_var = ctk.IntVar(value=cfg.ram_gb)
        ctk.CTkSlider(dialog, from_=MIN_RAM_GB, to=MAX_RAM_GB, variable=ram_var, width=460).pack(padx=20, pady=(0, 4))
        ctk.CTkLabel(dialog, textvariable=ram_var).pack(padx=20, anchor="w", pady=(0, 10))

        ctk.CTkLabel(dialog, text="Rozdzielczosc:").pack(padx=20, anchor="w")
        res_combo = ctk.CTkComboBox(dialog, values=RESOLUTION_PRESETS, width=460)
        res_combo.pack(padx=20, pady=(0, 10))
        res_combo.set(cfg.resolution)

        ctk.CTkLabel(dialog, text="Sciezka do Javy (opcjonalnie):").pack(padx=20, anchor="w")
        java_ent = ctk.CTkEntry(dialog, width=460)
        java_ent.pack(padx=20, pady=(0, 10))
        java_ent.insert(0, cfg.java_path)

        aikar_var = ctk.BooleanVar(value=cfg.use_aikar_flags)
        ctk.CTkCheckBox(dialog, text="Uzyj optymalizacji Aikar's Flags / G1GC", variable=aikar_var).pack(padx=20, pady=(8, 2), anchor="w")

        btns = ctk.CTkFrame(dialog, fg_color="transparent")
        btns.pack(pady=18)

        def save() -> None:
            name = ent_name.get().strip()
            if not name:
                messagebox.showwarning("Uwaga", "Podaj nazwe instancji.", parent=dialog)
                return
            try:
                new_cfg = InstanceConfig(
                    name=name,
                    mc_version=self.version_combo.get(),
                    loader=loader_combo.get(),
                    ram_gb=int(ram_var.get()),
                    resolution=res_combo.get(),
                    java_path=java_ent.get().strip(),
                    use_aikar_flags=bool(aikar_var.get()),
                )
                if is_edit:
                    if name != existing_name:
                        self.instance_manager.rename(existing_name, name)
                    else:
                        self.instance_manager.save(new_cfg)
                else:
                    self.instance_manager.create(new_cfg)
                self.log(f"Zapisano instancje '{name}'.")
                self._refresh_instances_list()
                self._populate_instances_listbox()
                dialog.destroy()
            except Exception as exc:
                print(f"[BŁĄD] Zapis instancji: {exc}")
                traceback.print_exc()
                messagebox.showerror("Blad", f"Nie udalo się zapisac instancji:\n{exc}", parent=dialog)

        ctk.CTkButton(btns, text="Zapisz", width=100, command=save, fg_color=DARK_MODE_COLORS["accent_primary"], hover_color=DARK_MODE_COLORS["accent_hover"]).pack(side="left", padx=8)
        ctk.CTkButton(btns, text="Anuluj", width=100, command=dialog.destroy).pack(side="left", padx=8)

    # ---------------------------------------------------------------- strona Mody
    def _build_page_mody(self, page: ctk.CTkFrame) -> None:
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(2, weight=1)

        header = ctk.CTkFrame(page, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=20, pady=(16, 8))
        ctk.CTkLabel(header, text="Mody (Modrinth)", font=ctk.CTkFont(size=26, weight="bold")).pack(side="left")

        inst_row = ctk.CTkFrame(page, fg_color=DARK_MODE_COLORS["surface"], corner_radius=12)
        inst_row.grid(row=1, column=0, sticky="ew", padx=20, pady=4)
        inst_row.grid_columnconfigure(3, weight=1)
        ctk.CTkLabel(inst_row, text="Instancja:", text_color="#cccccc").grid(row=0, column=0, padx=12, pady=10, sticky="w")
        self.mody_instance_combo = ctk.CTkComboBox(inst_row, values=[], width=260, command=self._on_mody_instance_selected)
        self.mody_instance_combo.grid(row=0, column=1, padx=8, pady=10, sticky="w")
        ctk.CTkButton(inst_row, text="Importuj .mrpack", width=120, command=self._import_mrpack).grid(row=0, column=2, padx=8, pady=10)
        ctk.CTkButton(inst_row, text="Pakiet PvP/FPS (one-click)", width=150, fg_color=DARK_MODE_COLORS["accent_primary"], hover_color=DARK_MODE_COLORS["accent_hover"], command=self._install_pvp_pack).grid(row=0, column=3, padx=8, pady=10, sticky="e")

        search_card = ctk.CTkFrame(page, fg_color=DARK_MODE_COLORS["surface"], corner_radius=12)
        search_card.grid(row=2, column=0, sticky="nsew", padx=20, pady=8)
        search_card.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(search_card, text="Szukaj modow:", text_color="#cccccc").grid(row=0, column=0, padx=12, pady=(12, 4), sticky="w")
        self.mod_search_entry = ctk.CTkEntry(search_card, placeholder_text="np. sodium, lithium, optifine...")
        self.mod_search_entry.grid(row=1, column=0, columnspan=3, padx=12, pady=(0, 8), sticky="ew")
        self.mod_search_entry.bind("<Return>", lambda e: self._search_mods())
        ctk.CTkButton(search_card, text="Szukaj", width=90, command=self._search_mods).grid(row=1, column=3, padx=12, pady=(0, 8))
        ctk.CTkLabel(search_card, text="Wersja / loader:", text_color="#cccccc").grid(row=2, column=0, padx=12, pady=(0, 4), sticky="w")
        ver_loader_row = ctk.CTkFrame(search_card, fg_color="transparent")
        ver_loader_row.grid(row=3, column=0, padx=12, pady=(0, 10), sticky="w")
        self.mody_version_combo = ctk.CTkComboBox(ver_loader_row, values=self.available_mc_versions, width=140)
        self.mody_version_combo.pack(side="left", padx=(0, 5))
        self.mody_version_combo.set("1.21.4")
        ctk.CTkButton(ver_loader_row, text="Odśwież", width=70, command=self._fetch_mc_versions).pack(side="left")
        self.mody_loader_combo = ctk.CTkComboBox(search_card, values=SUPPORTED_LOADERS, width=120)
        self.mody_loader_combo.grid(row=3, column=1, padx=8, pady=(0, 10), sticky="w")
        self.mody_loader_combo.set("fabric")

        ctk.CTkLabel(page, text="Wyniki wyszukiwania (Modrinth):", text_color="#aaaaaa").grid(row=3, column=0, padx=20, pady=(8, 2), sticky="w")
        self.mod_results_frame = ctk.CTkScrollableFrame(page, fg_color=DARK_MODE_COLORS["surface_variant"], height=220)
        self.mod_results_frame.grid(row=4, column=0, sticky="nsew", padx=20, pady=(0, 8))
        self.mod_results_frame.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(page, text="Zainstalowane mody w instancji:", text_color="#aaaaaa").grid(row=5, column=0, padx=20, pady=(10, 2), sticky="w")
        self.installed_mods_frame = ctk.CTkScrollableFrame(page, fg_color=DARK_MODE_COLORS["surface_variant"], height=180)
        self.installed_mods_frame.grid(row=6, column=0, sticky="nsew", padx=20, pady=(0, 16))
        self.installed_mods_frame.grid_columnconfigure(0, weight=1)

        self._refresh_mody_instance_combo()
        self._refresh_installed_mods()

    def _refresh_mody_instance_combo(self) -> None:
        names = self.instance_manager.list_instances()
        self.mody_instance_combo.configure(values=names)
        if names:
            sel = self.current_instance if self.current_instance in names else names[0]
            self.mody_instance_combo.set(sel)
            self._on_mody_instance_selected(sel)

    def _on_mody_instance_selected(self, value: str) -> None:
        if not value:
            return
        try:
            cfg = self.instance_manager.load(value)
            self.mody_version_combo.set(cfg.mc_version)
            self.mody_loader_combo.set(cfg.loader)
            self.log(f"Mody: wybrano instancję '{value}' ({cfg.mc_version} / {cfg.loader}).")
        except Exception as exc:
            print(f"[BŁĄD] Wybór instancji w modach: {exc}")
            traceback.print_exc()
        self._refresh_installed_mods()

    def _refresh_installed_mods(self) -> None:
        for widget in self.installed_mods_frame.winfo_children():
            widget.destroy()
        name = self.mody_instance_combo.get()
        if not name:
            return
        try:
            mods = self.instance_manager.list_mods(name)
        except Exception as exc:
            print(f"[BŁĄD] Lista modow: {exc}")
            traceback.print_exc()
            return
        for mod_name, enabled in mods:
            row = ctk.CTkFrame(self.installed_mods_frame, fg_color="#1a1a1e", corner_radius=8)
            row.pack(fill="x", pady=3, padx=4)
            row.grid_columnconfigure(0, weight=1)
            status_text = "WLACZONY" if enabled else "WYLACZONO (.jar.disabled)"
            ctk.CTkLabel(row, text=mod_name, anchor="w", text_color="#dddddd").grid(row=0, column=0, padx=10, pady=6, sticky="w")
            ctk.CTkLabel(row, text=status_text, text_color="#4ade80" if enabled else "#f87171", width=150).grid(row=0, column=1, padx=6, pady=6)
            ctk.CTkButton(row, text="Wlaczyc/Wylaczyc", width=100, command=lambda m=mod_name: self._toggle_mod(m)).grid(row=0, column=2, padx=4, pady=4)
            ctk.CTkButton(row, text="Usun", width=60, fg_color="#b3261e", hover_color="#991b1b", command=lambda m=mod_name: self._remove_mod(m)).grid(row=0, column=3, padx=4, pady=4)

    def _toggle_mod(self, mod_name: str) -> None:
        name = self.mody_instance_combo.get()
        if not name:
            return
        try:
            mods = dict(self.instance_manager.list_mods(name))
            enabled = mods.get(mod_name, True)
            self.instance_manager.set_mod_enabled(name, mod_name, not enabled)
            self.log(f"Mod '{mod_name}' -> {'wlaczony' if not enabled else 'wylaczony'}")
            self._refresh_installed_mods()
        except Exception as exc:
            print(f"[BŁĄD] Przelaczenie moda: {exc}")
            traceback.print_exc()
            messagebox.showerror("Blad", str(exc))

    def _remove_mod(self, mod_name: str) -> None:
        name = self.mody_instance_combo.get()
        if not name:
            return
        if not messagebox.askyesno("Potwierdz", f"Usunac mod '{mod_name}' z instancji '{name}'?"):
            return
        try:
            self.instance_manager.remove_mod(name, mod_name)
            self.log(f"Usunieto mod '{mod_name}'.")
            self._refresh_installed_mods()
        except Exception as exc:
            print(f"[BŁĄD] Usuwanie moda: {exc}")
            traceback.print_exc()
            messagebox.showerror("Blad", str(exc))

    def _search_mods(self) -> None:
        query = self.mod_search_entry.get().strip()
        if not query:
            messagebox.showwarning("Uwaga", "Wpisz nazwe moda do wyszukania.")
            return
        version = self.mody_version_combo.get()
        loader = self.mody_loader_combo.get()
        threading.Thread(target=self._search_mods_thread, args=(query, version, loader), daemon=True).start()

    def _search_mods_thread(self, query: str, version: str, loader: str) -> None:
        try:
            self.set_status(f"Wyszukiwanie '{query}' ...")
            results = self.modrinth_client.search_mods(query, version, loader=loader)
            self.after(0, lambda: self._show_mod_results(results))
        except Exception as exc:
            print(f"[BŁĄD] Wyszukiwanie modow: {exc}")
            traceback.print_exc()
            self.after(0, lambda e=exc: messagebox.showerror("Blad Modrinth", str(e)))
            self.after(0, lambda: self.set_status("Blad wyszukiwania."))

    def _show_mod_results(self, results: List[Dict[str, Any]]) -> None:
        for widget in self.mod_results_frame.winfo_children():
            widget.destroy()
        if not results:
            ctk.CTkLabel(self.mod_results_frame, text="Brak wynikow.", text_color="#888888").pack(padx=10, pady=10)
            self.set_status("Brak wynikow wyszukiwania.")
            return
        for mod in results:
            row = ctk.CTkFrame(self.mod_results_frame, fg_color="#1a1a1e", corner_radius=8)
            row.pack(fill="x", pady=3, padx=4)
            row.grid_columnconfigure(0, weight=1)
            title = f"{mod['title']} ({mod['slug']})"
            ctk.CTkLabel(row, text=title, anchor="w", text_color="#dddddd").grid(row=0, column=0, padx=10, pady=4, sticky="w")
            ctk.CTkLabel(row, text=mod.get("description", "")[:60], text_color="#aaaaaa", width=220).grid(row=0, column=1, padx=6, pady=4, sticky="w")
            ctk.CTkButton(row, text="Instaluj", width=80, command=lambda m=mod: self._install_mod_from_result(m)).grid(row=0, column=2, padx=6, pady=4)
        self.set_status(f"Znaleziono {len(results)} modow.")

    def _install_mod_from_result(self, mod: Dict[str, Any]) -> None:
        name = self.mody_instance_combo.get()
        if not name:
            messagebox.showwarning("Uwaga", "Wybierz instancję docelowa.")
            return
        try:
            cfg = self.instance_manager.load(name)
            if cfg.loader != "fabric":
                messagebox.showwarning("Uwaga", "Instalacja modow z Modrinth wymaga instancji z loaderem Fabric.")
                return
            threading.Thread(target=self._install_mod_thread, args=(mod, cfg), daemon=True).start()
        except Exception as exc:
            print(f"[BŁĄD] Instalacja moda: {exc}")
            traceback.print_exc()
            messagebox.showerror("Blad", str(exc))

    def _install_mod_thread(self, mod: Dict[str, Any], cfg: InstanceConfig) -> None:
        try:
            slug = mod["slug"]
            self.set_status(f"Instalowanie {slug} ...")
            self.modrinth_client.install_mod(slug, cfg.mc_version, self.instance_manager.mods_dir(cfg.name), loader=cfg.loader, progress_cb=lambda m: self.set_status(m))
            self.log(f"Zainstalowano mod '{slug}' do instancji '{cfg.name}'.")
            self.after(0, self._refresh_installed_mods)
            self.set_status("Gotowe.")
        except Exception as exc:
            print(f"[BŁĄD] Instalacja moda w watku: {exc}")
            traceback.print_exc()
            self.after(0, lambda e=exc: messagebox.showerror("Blad instalacji moda", str(e)))
            self.after(0, lambda: self.set_status("Blad instalacji."))

    def _install_pvp_pack(self) -> None:
        name = self.mody_instance_combo.get()
        if not name:
            messagebox.showwarning("Uwaga", "Wybierz instancję docelowa.")
            return
        try:
            cfg = self.instance_manager.load(name)
            if cfg.loader != "fabric":
                messagebox.showwarning("Uwaga", "Pakiet PvP/FPS wymaga instancji z loaderem Fabric.")
                return
        except Exception as exc:
            messagebox.showerror("Blad", str(exc))
            return
        if not messagebox.askyesno("Pakiet PvP/FPS", f"Zainstalowac zestaw optymalizacyjny (Sodium, Lithium, FerriteCore, EntityCulling, ImmediatelyFast, AppleSkin, Mod Menu + fabric-api) do instancji '{name}'?"):
            return
        threading.Thread(target=self._install_pvp_pack_thread, args=(cfg,), daemon=True).start()

    def _install_pvp_pack_thread(self, cfg: InstanceConfig) -> None:
        try:
            installed = self.modrinth_client.install_pvp_pack(cfg.mc_version, self.instance_manager.mods_dir(cfg.name), loader=cfg.loader, progress_cb=lambda m: self.set_status(m))
            self.log(f"Pakiet PvP/FPS zainstalowany ({len(installed)} modow) do '{cfg.name}'.")
            self.after(0, self._refresh_installed_mods)
            self.set_status("Pakiet PvP/FPS zainstalowany.")
        except Exception as exc:
            print(f"[BŁĄD] Pakiet PvP: {exc}")
            traceback.print_exc()
            self.after(0, lambda e=exc: messagebox.showerror("Blad pakietu PvP", str(e)))
            self.after(0, lambda: self.set_status("Blad pakietu PvP."))

    def _import_mrpack(self) -> None:
        path = filedialog.askopenfilename(
            title="Wybierz plik .mrpack",
            filetypes=[("Modrinth Modpack", "*.mrpack"), ("All files", "*.*")],
        )
        if not path:
            return
        new_name = simpledialog.askstring("Import modpacku", "Nazwa nowej instancji:", initialvalue="Mrpack Import")
        if not new_name:
            return
        new_name = new_name.strip()
        if not new_name:
            return
        threading.Thread(target=self._import_mrpack_thread, args=(path, new_name), daemon=True).start()

    def _import_mrpack_thread(self, mrpack_path: str, new_name: str) -> None:
        try:
            self.set_status(f"Importowanie .mrpack: {new_name} ...")
            config = self.modrinth_client.import_mrpack(Path(mrpack_path), new_name, self.instance_manager, progress_cb=lambda m: self.set_status(m))
            self.log(f"Zaimportowano modpack do instancji '{config.name}' (MC {config.mc_version}).")
            self.after(0, self._refresh_instances_list)
            self.after(0, self._refresh_mody_instance_combo)
            self.after(0, self._populate_instances_listbox)
            self.after(0, lambda: self.set_status(f"Zaimportowano instancje '{config.name}'."))
            self.after(0, lambda: self._switch_page("graj"))
            self.after(0, lambda: self.instance_combo.set(config.name))
            self.after(0, lambda: self._on_instance_selected(config.name))
        except Exception as exc:
            print(f"[BŁĄD] Import .mrpack: {exc}")
            traceback.print_exc()
            self.after(0, lambda e=exc: messagebox.showerror("Blad importu .mrpack", str(e)))
            self.after(0, lambda: self.set_status("Blad importu .mrpack."))

    # ---------------------------------------------------------------- strona Konta / Profile
    def _build_page_konta(self, page: ctk.CTkFrame) -> None:
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(2, weight=1)

        header = ctk.CTkFrame(page, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=20, pady=(16, 8))
        ctk.CTkLabel(header, text="Konta / Profile", font=ctk.CTkFont(size=26, weight="bold")).pack(side="left")
        ctk.CTkButton(header, text="Odswiez", width=80, command=self._refresh_konta_page).pack(side="right", padx=4)

        # Offline accounts section
        offline_card = ctk.CTkFrame(page, fg_color=DARK_MODE_COLORS["surface"], corner_radius=12)
        offline_card.grid(row=1, column=0, sticky="nsew", padx=20, pady=8)
        offline_card.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(offline_card, text="Konta Offline", font=ctk.CTkFont(size=18, weight="bold"), text_color="#cccccc").grid(
            row=0, column=0, padx=16, pady=(12, 4), sticky="w"
        )

        self.accounts_frame = ctk.CTkScrollableFrame(offline_card, fg_color=DARK_MODE_COLORS["surface_variant"])
        self.accounts_frame.grid(row=1, column=0, sticky="nsew", padx=10, pady=8)
        self.accounts_frame.grid_columnconfigure(0, weight=1)

        offline_btns = ctk.CTkFrame(offline_card, fg_color="transparent")
        offline_btns.grid(row=2, column=0, padx=10, pady=(0, 12), sticky="w")
        ctk.CTkButton(offline_btns, text="Dodaj konto", width=110, command=self._dialog_add_account).pack(side="left", padx=4)
        ctk.CTkButton(offline_btns, text="Odswiez", width=80, command=self._refresh_konta_page).pack(side="left", padx=4)

        ctk.CTkLabel(
            page,
            text="Wybrane konto jest używane przy uruchamianiu gry (tryb offline lub Microsoft).",
            text_color="#888888",
        ).grid(row=3, column=0, padx=20, pady=(0, 16), sticky="w")

        # Microsoft accounts section
        msa_card = ctk.CTkFrame(page, fg_color=DARK_MODE_COLORS["surface"], corner_radius=12)
        msa_card.grid(row=4, column=0, sticky="nsew", padx=20, pady=8)
        msa_card.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(msa_card, text="Konta Microsoft / Xbox Live", font=ctk.CTkFont(size=18, weight="bold"), text_color="#cccccc").grid(
            row=0, column=0, padx=16, pady=(12, 4), sticky="w"
        )

        self.msa_frame = ctk.CTkScrollableFrame(msa_card, fg_color=DARK_MODE_COLORS["surface_variant"])
        self.msa_frame.grid(row=1, column=0, sticky="nsew", padx=10, pady=8)
        self.msa_frame.grid_columnconfigure(0, weight=1)

        msa_btns = ctk.CTkFrame(msa_card, fg_color="transparent")
        msa_btns.grid(row=2, column=0, padx=10, pady=(0, 12), sticky="w")
        ctk.CTkButton(
            msa_btns,
            text="Zaloguj się Microsoft",
            width=150,
            fg_color=DARK_MODE_COLORS["accent_primary"],
            hover_color=DARK_MODE_COLORS["accent_hover"],
            command=self._login_microsoft,
        ).pack(side="left", padx=4)
        ctk.CTkButton(msa_btns, text="Odśwież", width=80, command=self._refresh_konta_page).pack(side="left", padx=4)

        self._refresh_konta_page()

    def _refresh_accounts_list(self) -> None:
        for widget in self.accounts_frame.winfo_children():
            widget.destroy()
        accounts = self.account_manager.load()
        for acc in accounts:
            row = ctk.CTkFrame(self.accounts_frame, fg_color="#1a1a1e", corner_radius=8)
            row.pack(fill="x", pady=3, padx=4)
            row.grid_columnconfigure(0, weight=1)
            marker = " [AKTYWNE]" if acc.selected else ""
            ctk.CTkLabel(row, text=f"{acc.username}{marker}", anchor="w", text_color="#dddddd").grid(row=0, column=0, padx=10, pady=6, sticky="w")
            ctk.CTkLabel(row, text=acc.uuid, text_color="#666666", width=260).grid(row=0, column=1, padx=6, pady=6, sticky="w")
            ctk.CTkButton(row, text="Uzyj tego konta", width=110, command=lambda a=acc.username: self._select_account(a)).grid(row=0, column=2, padx=4, pady=4)
            ctk.CTkButton(row, text="Usun", width=60, fg_color="#b3261e", hover_color="#991b1b", command=lambda a=acc.username: self._remove_account(a)).grid(row=0, column=3, padx=4, pady=4)
        self._refresh_accounts_combo()

    def _select_account(self, username: str) -> None:
        accounts = self.account_manager.load()
        for a in accounts:
            a.selected = (a.username == username)
        self.account_manager.save(accounts)
        self.log(f"Aktywne konto: {username}")
        self._refresh_accounts_list()

    def _remove_account(self, username: str) -> None:
        accounts = self.account_manager.load()
        accounts = [a for a in accounts if a.username != username]
        if not accounts:
            accounts = [OfflineAccount(username="Gracz", uuid=offline_uuid("Gracz"), selected=True)]
        else:
            accounts[0].selected = True
        self.account_manager.save(accounts)
        self.log(f"Usunieto konto '{username}'.")
        self._refresh_accounts_list()

    def _dialog_add_account(self) -> None:
        username = simpledialog.askstring("Nowe konto offline", "Podaj nick gracza:")
        if not username:
            return
        username = username.strip()
        if not username:
            return
        try:
            self.account_manager.add(username)
            self.log(f"Dodano konto '{username}'.")
            self._refresh_accounts_list()
        except Exception as exc:
            print(f"[BŁĄD] Dodawanie konta: {exc}")
            traceback.print_exc()
            messagebox.showerror("Blad", str(exc))

    def _refresh_konta_page(self) -> None:
        """Odświeża listy kont offline i Microsoft na stronie Konta."""
        self._refresh_accounts_list()
        self._refresh_msa_list()

    def _refresh_msa_list(self) -> None:
        """Odświeża listę kont Microsoft na stronie Konta."""
        if not hasattr(self, "msa_frame") or self.msa_frame is None:
            return
        for widget in self.msa_frame.winfo_children():
            widget.destroy()
        accounts = self.msa_manager.load()
        selected = self.msa_manager.get_selected()
        for acc in accounts:
            row = ctk.CTkFrame(self.msa_frame, fg_color=DARK_MODE_COLORS["surface_variant"], corner_radius=8)
            row.pack(fill="x", padx=6, pady=4)
            row.grid_columnconfigure(0, weight=1)

            status = " ✅" if selected and selected.username == acc.username else ""
            if acc.is_expired():
                status += " ⚠️ wygasł"
            label = f"{acc.username}{status}"

            ctk.CTkLabel(row, text=label, anchor="w").grid(row=0, column=0, padx=12, pady=6, sticky="w")

            btns = ctk.CTkFrame(row, fg_color="transparent")
            btns.grid(row=0, column=1, padx=8, pady=6, sticky="e")

            if not (selected and selected.username == acc.username):
                ctk.CTkButton(btns, text="Wybierz", width=60, command=lambda u=acc.username: self._select_msa_account(u)).pack(side="left", padx=2)
            ctk.CTkButton(btns, text="Usuń", width=50, fg_color=DARK_MODE_COLORS["warning_bg"], hover_color=DARK_MODE_COLORS["warning_hover"], command=lambda u=acc.username: self._remove_msa_account(u)).pack(side="left", padx=2)

    def _login_microsoft(self) -> None:
        """Rozpoczyna proces logowania Microsoft przez minecraft-launcher-lib."""
        if self.msa_login_in_progress:
            return
        self.msa_login_in_progress = True
        self.log("Rozpoczynanie logowania Microsoft...")

        def run_login() -> None:
            try:
                # Otwórz przeglądarkę z URL logowania Microsoft
                login_url, state = self.msa_client.get_login_url()
                
                self.after(0, lambda: self.log(f"Otwieranie przeglądarki do logowania Microsoft..."))
                self.after(0, lambda: webbrowser.open(login_url))
                
                # Pokaż okno dialogowe z pełnym URL przekierowania
                redirect_url = simpledialog.askstring(
                    "Logowanie Microsoft",
                    "Po zalogowaniu w przeglądarce zostaniesz przekierowany na stronę.\n"
                    "SKOPiuj CAŁY adres URL z paska adresu i wklej go tutaj:\n\n"
                    "(Przykład: http://localhost:1713?code=abc123...&state=xyz...)",
                    parent=self,
                )

                if not redirect_url:
                    self.after(0, lambda: self.log("Anulowano logowanie Microsoft."))
                    return

                # Ukończ proces logowania z pełnym URL przekierowania
                auth_data = self.msa_client.complete_auth(state, redirect_url)
                access_token = auth_data["access_token"]
                refresh_token = auth_data.get("refresh_token", "")
                expires_in = auth_data.get("expires_in", 3600)
                expires_at = time.time() + expires_in

                # Pobierz profil Minecraft
                mc_account = mclib.microsoft_account.get_account_data(access_token)
                username = mc_account["username"]
                uuid = mc_account.get("uuid", "")

                msa_acc = MicrosoftAccount(
                    username=username,
                    uuid=uuid,
                    access_token=access_token,
                    refresh_token=refresh_token,
                    expires_at=expires_at,
                )
                self.msa_manager.add(msa_acc)
                self.after(0, lambda: self.log(f"Zalogowano jako {username} (Microsoft)."))
                self.after(0, self._refresh_msa_list)

            except Exception as login_exc:
                print(f"[BŁĄD] Logowanie Microsoft: {login_exc}")
                traceback.print_exc()
                err_msg = str(login_exc)
                self.after(0, lambda: messagebox.showerror("Błąd logowania Microsoft", err_msg))
            finally:
                self.msa_login_in_progress = False

        threading.Thread(target=run_login, daemon=True).start()

    def _select_msa_account(self, username: str) -> None:
        """Wybiera konto Microsoft jako aktywne."""
        accounts = self.msa_manager.load()
        for a in accounts:
            a.selected = a.username == username
        self.msa_manager.save(accounts)
        self.log(f"Wybrano konto Microsoft: {username}")
        self._refresh_msa_list()

    def _remove_msa_account(self, username: str) -> None:
        """Usuwa konto Microsoft z listy."""
        if messagebox.askyesno("Usuń konto", f"Usunąć konto Microsoft '{username}'?"):
            self.msa_manager.remove(username)
            self._refresh_msa_list()

    # ---------------------------------------------------------------- strona Logi
    def _build_page_logi(self, page: ctk.CTkFrame) -> None:
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(2, weight=1)

        header = ctk.CTkFrame(page, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=20, pady=(16, 8))
        ctk.CTkLabel(header, text="Logi / Diagnostyka", font=ctk.CTkFont(size=26, weight="bold")).pack(side="left")

        info = ctk.CTkFrame(page, fg_color=DARK_MODE_COLORS["surface"], corner_radius=12)
        info.grid(row=1, column=0, sticky="ew", padx=20, pady=8)
        ctk.CTkLabel(info, text="Panel podglądu logów znajduje się na dole okna (działa na żywo podczas uruchamiania gry).", text_color="#cccccc").pack(padx=16, pady=10, anchor="w")
        ctk.CTkLabel(info, text=f"Plik logów: {LOG_FILE}", text_color="#888888").pack(padx=16, pady=(0, 4), anchor="w")

        btns = ctk.CTkFrame(page, fg_color="transparent")
        btns.grid(row=2, column=0, padx=20, pady=16, sticky="ew")
        ctk.CTkButton(btns, text="Otwórz folder aplikacji", width=150, command=self._open_app_folder).pack(side="left", padx=4)
        ctk.CTkButton(btns, text="Kopiuj logi do schowka", width=150, command=self._copy_logs).pack(side="left", padx=4)
        ctk.CTkButton(btns, text="Pobierz logi do pliku .txt", width=150, command=self._download_logs_txt).pack(side="left", padx=4)
        ctk.CTkButton(btns, text="Wyczyść panel logów", width=150, command=self._clear_logs).pack(side="left", padx=4)
        ctk.CTkButton(btns, text="Wykryj Javę w systemie", width=150, command=self._detect_java_ui).pack(side="left", padx=4)

    def _open_app_folder(self) -> None:
        try:
            os.startfile(str(BASE_DIR))  # type: ignore[attr-defined]
            self.log(f"Otworzono folder: {BASE_DIR}")
        except Exception as exc:
            print(f"[BŁĄD] Otwieranie folderu: {exc}")
            traceback.print_exc()
            messagebox.showerror("Blad", str(exc))

    def _detect_java_ui(self) -> None:
        javalist = detect_system_java()
        self.log("Wykryte instalacje Javy:")
        if not javalist:
            self.log("  (brak wykrytych automatycznie)")
        for j in javalist:
            self.log(f"  - {j['label']}: {j['path']}")
        self.set_status(f"Wykryto {len(javalist)} instalacji Javy.")

    def _fetch_mc_versions(self) -> None:
        """Pobiera listę dostępnych wersji Minecraft z serwerów Mojang."""
        if self._versions_loading:
            return
        self._versions_loading = True
        self.set_status("Pobieranie listy wersji Minecraft...")

        def run_fetch() -> None:
            try:
                version_manifest = mclib.utils.get_version_manifest()
                versions = [v["id"] for v in version_manifest.get("versions", [])]
                # Filtruj tylko release wersje (nie snapshoty)
                release_versions = [v for v in versions if not v.endswith("-snapshot")]
                if release_versions:
                    self.available_mc_versions = release_versions
                    self.after(0, lambda: self.log(f"Pobrano {len(release_versions)} wersji Minecraft."))
                    self.after(0, self._update_version_combos)
                else:
                    self.after(0, lambda: self.log("Nie udało się pobrać wersji Minecraft."))
            except Exception as exc:
                print(f"[BŁĄD] Pobieranie wersji MC: {exc}")
                traceback.print_exc()
                self.after(0, lambda: self.log(f"Błąd pobierania wersji: {exc}"))
            finally:
                self._versions_loading = False
                self.after(0, lambda: self.set_status("Gotowy"))

        threading.Thread(target=run_fetch, daemon=True).start()

    def _update_version_combos(self) -> None:
        """Aktualizuje wszystkie comboboxy wersji Minecraft."""
        versions = self.available_mc_versions
        # Aktualizuj combobox w dialogu nowej instancji
        if hasattr(self, "version_combo") and self.version_combo is not None:
            self.version_combo.configure(values=versions)
        # Aktualizuj combobox na stronie Mody
        if hasattr(self, "mody_version_combo") and self.mody_version_combo is not None:
            self.mody_version_combo.configure(values=versions)

    # ---------------------------------------------------------------- strona Ustawienia
    def _build_page_ustawienia(self, page: ctk.CTkFrame) -> None:
        page.grid_columnconfigure(0, weight=1)

        header = ctk.CTkFrame(page, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=20, pady=(16, 8))
        ctk.CTkLabel(header, text="Ustawienia", font=ctk.CTkFont(size=26, weight="bold")).pack(side="left")

        card = ctk.CTkFrame(page, fg_color=DARK_MODE_COLORS["surface"], corner_radius=12)
        card.grid(row=1, column=0, sticky="ew", padx=20, pady=8)
        card.grid_columnconfigure(1, weight=1)

        total_ram_gb = psutil.virtual_memory().total / (1024 ** 3)
        safe_ram_gb = max(MIN_RAM_GB, min(MAX_RAM_GB, int(total_ram_gb * 0.75)))
        ctk.CTkLabel(card, text=f"Wykryto RAM w systemie: {total_ram_gb:.1f} GB (bezpieczne maksimum ok. {safe_ram_gb} GB)", text_color="#cccccc").grid(row=0, column=0, columnspan=2, padx=16, pady=(16, 4), sticky="w")

        ctk.CTkLabel(card, text="Domyślny RAM (GB):", text_color="#cccccc").grid(row=1, column=0, padx=16, pady=(10, 2), sticky="w")
        self.settings_ram_slider = ctk.CTkSlider(card, from_=MIN_RAM_GB, to=safe_ram_gb, width=220)
        self.settings_ram_slider.grid(row=2, column=0, padx=16, pady=(0, 8), sticky="w")
        self.settings_ram_slider.set(DEFAULT_RAM_GB)
        self.settings_ram_label = ctk.CTkLabel(card, text=f"{DEFAULT_RAM_GB} GB", width=50)
        self.settings_ram_label.grid(row=2, column=1, padx=16, pady=(0, 8), sticky="w")
        self.settings_ram_slider.configure(command=lambda v: self.settings_ram_label.configure(text=f"{int(float(v))} GB"))

        ctk.CTkLabel(card, text="Domyślna rozdzielczość:", text_color="#cccccc").grid(row=3, column=0, padx=16, pady=(10, 2), sticky="w")
        self.settings_res_combo = ctk.CTkComboBox(card, values=RESOLUTION_PRESETS, width=200)
        self.settings_res_combo.grid(row=4, column=0, padx=16, pady=(0, 8), sticky="w")
        self.settings_res_combo.set("1920x1080")

        self.settings_aikar_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(card, text="Domyślnie używaj optymalizacji Aikar's Flags / G1GC", variable=self.settings_aikar_var).grid(row=5, column=0, columnspan=2, padx=16, pady=(10, 4), sticky="w")

        ctk.CTkLabel(card, text="Domyślna ścieżka do Javy (opcjonalnie):", text_color="#cccccc").grid(row=6, column=0, padx=16, pady=(10, 2), sticky="w")
        java_row = ctk.CTkFrame(card, fg_color="transparent")
        java_row.grid(row=7, column=0, columnspan=2, padx=16, pady=(0, 12), sticky="ew")
        java_row.grid_columnconfigure(0, weight=1)
        self.settings_java_entry = ctk.CTkEntry(java_row, placeholder_text="javaw.exe ...")
        self.settings_java_entry.grid(row=0, column=0, padx=(0, 8), sticky="ew")
        ctk.CTkButton(java_row, text="Przegladaj...", width=100, command=self._browse_settings_java).grid(row=0, column=1)

        ctk.CTkButton(card, text="Zapisz ustawienia", width=140, fg_color=DARK_MODE_COLORS["accent_primary"], hover_color=DARK_MODE_COLORS["accent_hover"], command=self._save_settings).grid(row=8, column=0, columnspan=2, padx=16, pady=(10, 16))

        # Microsoft OAuth konfiguracja
        msa_card = ctk.CTkFrame(page, fg_color=DARK_MODE_COLORS["surface"], corner_radius=12)
        msa_card.grid(row=9, column=0, sticky="nsew", padx=20, pady=(16, 8))
        msa_card.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(msa_card, text="Microsoft / Xbox Live OAuth (opcjonalnie)", font=ctk.CTkFont(size=18, weight="bold"), text_color="#cccccc").grid(row=0, column=0, padx=16, pady=(12, 4), sticky="w")

        ctk.CTkLabel(msa_card, text="Client ID (zarejestruj aplikację w Azure AD / Microsoft Entra ID):", text_color="#aaaaaa").grid(row=1, column=0, padx=16, pady=(8, 2), sticky="w")
        self.settings_msa_client_id = ctk.CTkEntry(msa_card, placeholder_text="np. 12345678-abcd-1234-efgh-1234567890ab")
        self.settings_msa_client_id.grid(row=2, column=0, padx=16, pady=(0, 8), sticky="ew")

        ctk.CTkLabel(msa_card, text="Redirect URI:", text_color="#aaaaaa").grid(row=3, column=0, padx=16, pady=(8, 2), sticky="w")
        self.settings_msa_redirect_uri = ctk.CTkEntry(msa_card, placeholder_text="http://localhost:1713")
        self.settings_msa_redirect_uri.insert(0, "http://localhost:1713")
        self.settings_msa_redirect_uri.grid(row=4, column=0, padx=16, pady=(0, 12), sticky="ew")

        ctk.CTkLabel(msa_card, text="Instrukcja: Zarejestruj aplikację w https://portal.azure.com → Rejestracje aplikacji → Nowa rejestracja. Dodaj platformę Web z Redirect URI http://localhost:1713. Skopiuj Client ID (Identyfikator aplikacji) i wklej powyżej.", text_color="#666666", font=ctk.CTkFont(size=11)).grid(row=5, column=0, padx=16, pady=(0, 12), sticky="w")

        self._load_settings_into_ui()

    def _load_settings_into_ui(self) -> None:
        settings = self._load_settings()
        self.settings_ram_slider.set(settings.get("ram_gb", DEFAULT_RAM_GB))
        self.settings_ram_label.configure(text=f"{int(settings.get('ram_gb', DEFAULT_RAM_GB))} GB")
        self.settings_res_combo.set(settings.get("resolution", "1920x1080"))
        self.settings_aikar_var.set(bool(settings.get("use_aikar_flags", True)))
        self.settings_java_entry.delete(0, "end")
        self.settings_java_entry.insert(0, settings.get("java_path", ""))
        self.settings_msa_client_id.delete(0, "end")
        self.settings_msa_client_id.insert(0, settings.get("msa_client_id", ""))
        self.settings_msa_redirect_uri.delete(0, "end")
        self.settings_msa_redirect_uri.insert(0, settings.get("msa_redirect_uri", "http://localhost:1713"))

    def _save_settings(self) -> None:
        settings = {
            "ram_gb": int(self.settings_ram_slider.get()),
            "resolution": self.settings_res_combo.get(),
            "use_aikar_flags": bool(self.settings_aikar_var.get()),
            "java_path": self.settings_java_entry.get().strip(),
            "msa_client_id": self.settings_msa_client_id.get().strip(),
            "msa_redirect_uri": self.settings_msa_redirect_uri.get().strip(),
        }
        try:
            SETTINGS_FILE.write_text(json.dumps(settings, indent=2, ensure_ascii=False), encoding="utf-8")
            self.log("Ustawienia zapisane.")
            self.set_status("Ustawienia zapisane.")
        except Exception as exc:
            print(f"[BŁĄD] Zapis ustawien: {exc}")
            traceback.print_exc()
            messagebox.showerror("Blad", str(exc))

    def _load_settings(self) -> Dict[str, Any]:
        try:
            if SETTINGS_FILE.exists():
                return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"[BŁĄD] Odczyt ustawien: {exc}")
            traceback.print_exc()
        return {}

    def _browse_settings_java(self) -> None:
        path = filedialog.askopenfilename(
            title="Wybierz javaw.exe / java.exe",
            filetypes=[("Java executable", "java.exe javaw.exe"), ("All files", "*.*")],
        )
        if path:
            self.settings_java_entry.delete(0, "end")
            self.settings_java_entry.insert(0, path)

# ============================================================================
# Punkt wejścia
# ============================================================================

def main() -> None:
    app = ApexLauncherApp()
    app.mainloop()


if __name__ == "__main__":
    app = ApexLauncherApp()
    app.mainloop()























