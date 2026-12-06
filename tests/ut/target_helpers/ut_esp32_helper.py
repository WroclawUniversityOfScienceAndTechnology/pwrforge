from pathlib import Path
from unittest.mock import MagicMock

import pytest
from pytest_subprocess import FakeProcess

from pwrforge.target_helpers.esp32_helper import (
    configure_esp32_project,
    gen_fs_esp32,
    gen_single_binary_esp32,
)
from tests.ut.ut_pwrforge_gen import mock_prepare_config_esp32  # noqa: F401
from tests.ut.utils import get_test_project_config


@pytest.mark.parametrize("existing_defaults", [False, True])
def test_configure_esp32_defaults_flash_size_to_fit_shipped_partitions(tmp_path: Path, existing_defaults: bool) -> None:
    config = get_test_project_config("esp32")
    config.project_root = tmp_path
    defaults_path = tmp_path / "sdkconfig.defaults"
    if existing_defaults:
        defaults_path.write_text("CONFIG_FREERTOS_HZ=1000\n", encoding="utf-8")

    configure_esp32_project(config)

    defaults = defaults_path.read_text(encoding="utf-8")
    assert "CONFIG_ESPTOOLPY_FLASHSIZE_4MB=y" in defaults
    if existing_defaults:
        assert "CONFIG_FREERTOS_HZ=1000" in defaults
    mtime = defaults_path.stat().st_mtime_ns
    configure_esp32_project(config)
    assert defaults_path.stat().st_mtime_ns == mtime


@pytest.mark.parametrize("flash_size", ["2MB", "8MB", "16MB"])
def test_configure_esp32_preserves_explicit_flash_size(tmp_path: Path, flash_size: str) -> None:
    config = get_test_project_config("esp32")
    config.project_root = tmp_path
    for filename in ["sdkconfig", "sdkconfig.defaults"]:
        (tmp_path / filename).write_text(
            f'CONFIG_ESPTOOLPY_FLASHSIZE_{flash_size}=y\nCONFIG_ESPTOOLPY_FLASHSIZE="{flash_size}"\n',
            encoding="utf-8",
        )

    configure_esp32_project(config)

    for filename in ["sdkconfig", "sdkconfig.defaults"]:
        content = (tmp_path / filename).read_text(encoding="utf-8")
        assert f"CONFIG_ESPTOOLPY_FLASHSIZE_{flash_size}=y" in content
        assert f'CONFIG_ESPTOOLPY_FLASHSIZE="{flash_size}"' in content
        assert "CONFIG_ESPTOOLPY_FLASHSIZE_4MB=y" not in content


@pytest.mark.parametrize("chip", ["esp32", "esp32s3", "esp32c3"])
def test_configure_esp32_project_selects_chip_and_toml_partitions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, chip: str
) -> None:
    monkeypatch.delenv("IDF_PATH", raising=False)
    config = get_test_project_config("esp32")
    config.project_root = tmp_path
    config.get_esp32_config().chip = chip
    partitions = ["nvs,data,nvs,0x9000,0x6000,", "factory,app,factory,0x10000,1M,"]
    config.get_esp32_config().partitions = partitions

    configure_esp32_project(config)

    defaults = (tmp_path / "sdkconfig.defaults").read_text(encoding="utf-8")
    assert f'CONFIG_IDF_TARGET="{chip}"' in defaults
    assert "CONFIG_PARTITION_TABLE_CUSTOM=y" in defaults
    assert 'CONFIG_PARTITION_TABLE_CUSTOM_FILENAME="partitions.csv"' in defaults
    assert 'CONFIG_PARTITION_TABLE_FILENAME="partitions.csv"' in defaults
    assert "# CONFIG_PARTITION_TABLE_SINGLE_APP is not set" in defaults
    partition_lines = (tmp_path / "partitions.csv").read_text(encoding="utf-8").splitlines()
    assert [line for line in partition_lines if line and not line.startswith("#")] == partitions
    assert (config.source_dir_path / "fs").is_dir()
    assert (tmp_path / "version.txt").read_text(encoding="utf-8") == config.project.version


def test_configure_esp32_preserves_user_settings_and_updates_existing_partition_selection(tmp_path: Path) -> None:
    config = get_test_project_config("esp32")
    config.project_root = tmp_path
    original = (
        '# Board settings\nCONFIG_IDF_TARGET="esp32"\nCONFIG_ESPTOOLPY_FLASHSIZE="8MB"\n'
        "CONFIG_PARTITION_TABLE_SINGLE_APP=y\nCONFIG_PARTITION_TABLE_TWO_OTA_LARGE=y\n"
        '# CONFIG_PARTITION_TABLE_CUSTOM is not set\nCONFIG_PARTITION_TABLE_CUSTOM_FILENAME="old.csv"\n'
        'CONFIG_PARTITION_TABLE_FILENAME="partitions_singleapp.csv"\nCONFIG_PARTITION_TABLE_OFFSET=0x8000\n'
    )
    for filename in ["sdkconfig", "sdkconfig.defaults"]:
        (tmp_path / filename).write_text(original, encoding="utf-8")

    configure_esp32_project(config)

    for filename in ["sdkconfig", "sdkconfig.defaults"]:
        path = tmp_path / filename
        content = path.read_text(encoding="utf-8")
        assert '# Board settings\nCONFIG_ESPTOOLPY_FLASHSIZE="8MB"\n' in content
        assert "CONFIG_PARTITION_TABLE_OFFSET=0x8000" in content
        assert "CONFIG_PARTITION_TABLE_SINGLE_APP=y" not in content
        assert "CONFIG_PARTITION_TABLE_TWO_OTA_LARGE=y" not in content
        assert "CONFIG_PARTITION_TABLE_CUSTOM=y" in content
        assert 'CONFIG_PARTITION_TABLE_CUSTOM_FILENAME="partitions.csv"' in content
        assert content.count("CONFIG_IDF_TARGET=") == 1
        mtime = path.stat().st_mtime_ns
        configure_esp32_project(config)
        assert path.stat().st_mtime_ns == mtime
    assert not (tmp_path / "sdkconfig.old").exists()


def test_configure_esp32_switches_chip_and_resets_only_obsolete_idf_caches(tmp_path: Path) -> None:
    config = get_test_project_config("esp32")
    config.project_root = tmp_path
    config.get_esp32_config().chip = "esp32s3"
    old_sdkconfig = 'CONFIG_IDF_TARGET="esp32"\nCONFIG_IDF_TARGET_ESP32=y\nCONFIG_ESPTOOLPY_FLASHSIZE="8MB"\n'
    (tmp_path / "sdkconfig").write_text(old_sdkconfig, encoding="utf-8")
    old_builds = ["build", "build/bootloader", "build/esp32/Debug/build/Debug", "build/esp32/Release/build/Release"]
    preserved_builds = {"build/x86/Debug": None, "build/esp32/MinSizeRel/build/MinSizeRel": "esp32s3"}
    for directory, target in [(directory, "esp32") for directory in old_builds] + list(preserved_builds.items()):
        build_path = tmp_path / directory
        (build_path / "CMakeFiles").mkdir(parents=True)
        (build_path / "CMakeFiles/toolchain.cmake").write_text("compiler settings", encoding="utf-8")
        content = f"IDF_TARGET:STRING={target}\n" if target else "CMAKE_BUILD_TYPE:STRING=Debug\n"
        (build_path / "CMakeCache.txt").write_text(content, encoding="utf-8")

    configure_esp32_project(config)

    assert (tmp_path / "sdkconfig.old").read_text(encoding="utf-8") == old_sdkconfig
    sdkconfig = (tmp_path / "sdkconfig").read_text(encoding="utf-8")
    assert 'CONFIG_IDF_TARGET="esp32s3"' in sdkconfig
    assert "CONFIG_IDF_TARGET_ESP32=y" not in sdkconfig
    assert "CONFIG_PARTITION_TABLE_CUSTOM=y" in sdkconfig
    for directory in old_builds:
        assert not (tmp_path / directory / "CMakeCache.txt").exists()
        assert not (tmp_path / directory / "CMakeFiles").exists()
    for directory in preserved_builds:
        assert (tmp_path / directory / "CMakeCache.txt").is_file()
        assert (tmp_path / directory / "CMakeFiles/toolchain.cmake").is_file()
    configure_esp32_project(config)
    assert (tmp_path / "sdkconfig.old").read_text(encoding="utf-8") == old_sdkconfig


def test_gen_fs_esp32(fp: FakeProcess, mock_prepare_config_esp32: MagicMock) -> None:  # noqa: F811
    project_dir = Path.cwd()

    fp.register(
        [
            "idf_path/components/spiffs/spiffsgen.py",
            "24576",
            f"{project_dir}/build/fs",
            f"{project_dir}/build/spiffs.bin",
        ]
    )

    gen_fs_esp32(mock_prepare_config_esp32.return_value)


def test_gen_fs_esp32_fails(fp: FakeProcess, mock_prepare_config_esp32: MagicMock) -> None:  # noqa: F811
    project_dir = Path.cwd()

    fp.register(
        [
            "idf_path/components/spiffs/spiffsgen.py",
            "24576",
            f"{project_dir}/build/fs",
            f"{project_dir}/build/spiffs.bin",
        ],
        returncode=1,
    )

    with pytest.raises(SystemExit):
        gen_fs_esp32(mock_prepare_config_esp32.return_value)


def test_gen_single_bin_esp32_flash_args_not_exists(
    caplog: pytest.LogCaptureFixture,
    mock_prepare_config_esp32: MagicMock,  # noqa: F811
) -> None:
    with pytest.raises(SystemExit) as e:
        gen_single_binary_esp32("Debug", mock_prepare_config_esp32.return_value)

        assert "flash_args does not exists" in caplog.text
        assert "Did you run pwrforge build --profile Debug" in caplog.text
        assert e.type == SystemExit


def test_gen_single_bin_esp32_esptool_fails(
    fp: FakeProcess,
    mock_prepare_config_esp32: MagicMock,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
) -> None:
    build_profile = "Debug"
    flash_args_path = Path(f"build/{build_profile}/flash_args")
    flash_args_path.parent.mkdir(parents=True)
    flash_args_path.touch()

    fp.register(
        [
            "esptool.py",
            "--chip",
            "esp32",
            "merge_bin",
            "-o",
            "build/flash_image.bin",
            "--fill-flash-size",
            "4MB",
            "0x310000",
            "build/spiffs.bin",
        ],
        returncode=1,
    )

    with pytest.raises(SystemExit):
        gen_single_binary_esp32("Debug", mock_prepare_config_esp32.return_value)
    assert "Generation of single binary failed" in caplog.text


def test_gen_single_bin_esp32_default(
    fp: FakeProcess,
    mock_prepare_config_esp32: MagicMock,  # noqa: F811
) -> None:
    build_profile = "Debug"
    flash_args_path = Path(f"build/{build_profile}/flash_args")
    flash_args_path.parent.mkdir(parents=True)
    flash_args_path.touch()

    fp.register(
        [
            "esptool.py",
            "--chip",
            "esp32",
            "merge_bin",
            "-o",
            "build/flash_image.bin",
            "--fill-flash-size",
            "4MB",
            "0x310000",
            "build/spiffs.bin",
        ]
    )

    gen_single_binary_esp32("Debug", mock_prepare_config_esp32.return_value)


def test_gen_single_bin_esp32_flash_args(
    fp: FakeProcess,
    mock_prepare_config_esp32: MagicMock,  # noqa: F811
) -> None:
    build_profile = "Debug"
    flash_args_content = """
--flash_mode dio --flash_freq 40m --flash_size 2MB
0x1000 bootloader/bootloader.bin
0x10000 app_esp32.bin
0x8000 partition_table/partition-table.bin
"""
    build_dir = Path(f"build/{build_profile}").absolute()
    flash_args_path = build_dir / "flash_args"
    flash_args_path.parent.mkdir(parents=True)
    flash_args_path.write_text(flash_args_content)

    fp.register(
        [
            "esptool.py",
            "--chip",
            "esp32",
            "merge_bin",
            "-o",
            "build/flash_image.bin",
            "--fill-flash-size",
            "2MB",
            "--flash_mode",
            "dio",
            "--flash_freq",
            "40m",
            "--flash_size",
            "2MB",
            "0x1000",
            f"{build_dir}/bootloader/bootloader.bin",
            "0x10000",
            f"{build_dir}/app_esp32.bin",
            "0x8000",
            f"{build_dir}/partition_table/partition-table.bin",
            "0x310000",
            "build/spiffs.bin",
        ]
    )

    gen_single_binary_esp32("Debug", mock_prepare_config_esp32.return_value)
