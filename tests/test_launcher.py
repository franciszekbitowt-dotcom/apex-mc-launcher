"""Unit tests for Apex MC Launcher.

Zakres testow:
- zarządzanie instancjami (JSON): zapis, odczyt, duplikowanie, usuwanie
- przełączanie modów .jar <-> .jar.disabled
- budowanie flag JVM (Aikar's Flags / G1GC)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

# Dodaj folder glowny projektu na sciezke, aby móc zaimportowac main.py
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from main import (  # noqa: E402
    ACCOUNTS_FILE,
    AIKAR_G1GC_FLAGS,
    DEFAULT_RAM_GB,
    MAX_RAM_GB,
    MIN_RAM_GB,
    POPULAR_MC_VERSIONS,
    SUPPORTED_LOADERS,
    AccountManager,
    InstanceConfig,
    InstanceManager,
    build_jvm_arguments,
    offline_uuid,
)


# ---------------------------------------------------------------------------
# Flagi JVM
# ---------------------------------------------------------------------------

def test_build_jvm_arguments_with_pvp_flags() -> None:
    args = build_jvm_arguments(ram_gb=8, use_aikar_flags=True)
    assert "-Xms4G" in args
    assert "-Xmx8G" in args
    for flag in AIKAR_G1GC_FLAGS:
        assert flag in args


def test_build_jvm_arguments_without_pvp_flags() -> None:
    args = build_jvm_arguments(ram_gb=4, use_aikar_flags=False)
    assert args == ["-Xms2G", "-Xmx4G"]


def test_build_jvm_arguments_clamps_ram_bounds() -> None:
    low = build_jvm_arguments(ram_gb=0, use_aikar_flags=False)
    high = build_jvm_arguments(ram_gb=64, use_aikar_flags=False)
    assert f"-Xmx{MIN_RAM_GB}G" in low
    assert f"-Xmx{MAX_RAM_GB}G" in high


def test_build_jvm_arguments_extra_flags() -> None:
    args = build_jvm_arguments(ram_gb=4, use_aikar_flags=False, extra_flags=["-Dfoo=bar", "-Xmx2G"])
    assert "-Dfoo=bar" in args
    assert args.count("-Xmx2G") == 1


# ---------------------------------------------------------------------------
# Instancje (JSON)
# ---------------------------------------------------------------------------

def test_instance_save_and_load_roundtrip(tmp_path: Path) -> None:
    mgr = InstanceManager(base_dir=tmp_path)
    original = InstanceConfig(
        name="Test Instancja",
        mc_version="1.21.4",
        loader="fabric",
        ram_gb=6,
        use_aikar_flags=True,
        resolution="1600x900",
        java_path="C:\\Java\\bin\\javaw.exe",
        account="Gracz1",
    )
    saved = mgr.create(original)
    loaded = mgr.load(saved.name)

    assert loaded.name == "Test Instancja"
    assert loaded.mc_version == "1.21.4"
    assert loaded.loader == "fabric"
    assert loaded.ram_gb == 6
    assert loaded.use_aikar_flags is True
    assert loaded.resolution == "1600x900"
    assert loaded.java_path == "C:\\Java\\bin\\javaw.exe"
    assert loaded.account == "Gracz1"

    cfg_path = mgr.config_path(saved.name)
    assert cfg_path.exists()
    data = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    assert data["name"] == "Test Instancja"

def test_instance_list_and_delete(tmp_path: Path) -> None:
    mgr = InstanceManager(base_dir=tmp_path)
    mgr.create(InstanceConfig(name="Instancja A", mc_version="1.20.4", loader="vanilla"))
    mgr.create(InstanceConfig(name="Instancja B", mc_version="1.21.1", loader="fabric"))

    assert set(mgr.list_instances()) == {"Instancja A", "Instancja B"}

    mgr.delete("Instancja A", remove_files=True)
    assert "Instancja A" not in mgr.list_instances()
    assert "Instancja B" in mgr.list_instances()
    assert not mgr.config_path("Instancja A").exists()
    assert not mgr.instance_dir("Instancja A").exists()


def test_instance_duplicate(tmp_path: Path) -> None:
    mgr = InstanceManager(base_dir=tmp_path)
    mgr.create(InstanceConfig(name="Oryginal", mc_version="1.16.5", loader="fabric", ram_gb=4))
    mgr.duplicate("Oryginal", "Kopia")

    assert "Kopia" in mgr.list_instances()
    kopia = mgr.load("Kopia")
    assert kopia.name == "Kopia"
    assert kopia.mc_version == "1.16.5"
    assert kopia.ram_gb == 4
    assert kopia.last_launched is None


def test_instance_rename(tmp_path: Path) -> None:
    mgr = InstanceManager(base_dir=tmp_path)
    mgr.create(InstanceConfig(name="Stara", mc_version="1.8.9", loader="vanilla"))
    mgr.rename("Stara", "Nowa")

    assert "Stara" not in mgr.list_instances()
    assert "Nowa" in mgr.list_instances()
    assert mgr.load("Nowa").mc_version == "1.8.9"


def test_instance_create_duplicate_name_raises(tmp_path: Path) -> None:
    mgr = InstanceManager(base_dir=tmp_path)
    mgr.create(InstanceConfig(name="Unikalna", mc_version="1.20.4", loader="vanilla"))
    try:
        mgr.create(InstanceConfig(name="Unikalna", mc_version="1.21.4", loader="fabric"))
        raise AssertionError("Oczekiwano FileExistsError przy duplikacie nazwy")
    except FileExistsError:
        pass  # oczekiwane


def test_popular_mc_versions_contains_required_releases() -> None:
    ids = set(POPULAR_MC_VERSIONS)
    for required in ("1.8.9", "1.16.5", "1.20.4", "1.21.1", "1.21.4"):
        assert required in ids


def test_supported_loaders() -> None:
    assert "vanilla" in SUPPORTED_LOADERS
    assert "fabric" in SUPPORTED_LOADERS


# ---------------------------------------------------------------------------
# Mody: .jar <-> .jar.disabled
# ---------------------------------------------------------------------------

def test_mod_jar_disabled_toggle(tmp_path: Path) -> None:
    mgr = InstanceManager(base_dir=tmp_path)
    mgr.create(InstanceConfig(name="ModyTest", mc_version="1.21.4", loader="fabric"))

    mods_dir = mgr.mods_dir("ModyTest")
    (mods_dir / "sodium.jar").write_text("fake mod", encoding="utf-8")
    (mods_dir / "lithium.jar").write_text("fake mod", encoding="utf-8")

    mods = dict(mgr.list_mods("ModyTest"))
    assert mods.get("sodium.jar") is True
    assert mods.get("lithium.jar") is True

    mgr.set_mod_enabled("ModyTest", "sodium.jar", False)
    mods = dict(mgr.list_mods("ModyTest"))
    assert mods.get("sodium.jar") is False
    assert (mods_dir / "sodium.jar.disabled").exists()
    assert not (mods_dir / "sodium.jar").exists()

    mgr.set_mod_enabled("ModyTest", "sodium.jar", True)
    mods = dict(mgr.list_mods("ModyTest"))
    assert mods.get("sodium.jar") is True
    assert (mods_dir / "sodium.jar").exists()
    assert not (mods_dir / "sodium.jar.disabled").exists()

    mgr.remove_mod("ModyTest", "lithium.jar")
    mods = dict(mgr.list_mods("ModyTest"))
    assert "lithium.jar" not in mods


def test_mod_list_ignores_non_jar(tmp_path: Path) -> None:
    mgr = InstanceManager(base_dir=tmp_path)
    mgr.create(InstanceConfig(name="Czyste", mc_version="1.21.4", loader="vanilla"))
    mods_dir = mgr.mods_dir("Czyste")
    (mods_dir / "readme.txt").write_text("not a mod", encoding="utf-8")
    (mods_dir / "image.png").write_bytes(b"\x89PNG")
    assert mgr.list_mods("Czyste") == []


# ---------------------------------------------------------------------------
# Konta offline
# ---------------------------------------------------------------------------

def test_offline_uuid_is_deterministic() -> None:
    assert offline_uuid("Steve") == offline_uuid("Steve")
    assert offline_uuid("Steve") != offline_uuid("Alex")


def test_account_manager_add_and_select(tmp_path: Path) -> None:
    mgr = AccountManager(accounts_file=tmp_path / "accounts.json")
    mgr.add("GraczA")
    mgr.add("GraczB")

    selected = mgr.get_selected()
    assert selected is not None
    assert selected.username == "GraczB"

    accounts = mgr.load()
    selected_names = [a.username for a in accounts if a.selected]
    assert selected_names == ["GraczB"]


# ---------------------------------------------------------------------------
# Importy modulu
# ---------------------------------------------------------------------------

def test_main_module_exports_expected_names() -> None:
    import main  # noqa: F401
    assert hasattr(main, "ApexLauncherApp")
    assert hasattr(main, "InstanceManager")
    assert hasattr(main, "build_jvm_arguments")
    assert hasattr(main, "detect_system_java")
    assert callable(main.main)

