import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, Optional

from pwrforge.config import Config, Esp32Config
from pwrforge.logger import get_logger

logger = get_logger()
OUT_FS_DIR = Path("build", "fs")


def create_esp32_config(chip: Optional[str]) -> Optional[Esp32Config]:
    if chip is None:
        return None
    return Esp32Config(chip=chip)


def configure_esp32_project(config: Config) -> None:
    """Select the TOML chip and partition table without requiring an installed ESP-IDF."""
    project_path = config.project_root
    esp32 = config.get_esp32_config()
    chip = esp32.chip.lower()
    sdkconfig = project_path / "sdkconfig"
    target_changed = False
    if sdkconfig.is_file():
        previous_target = re.search(
            r'^CONFIG_IDF_TARGET="([^"]+)"$', sdkconfig.read_text(encoding="utf-8"), re.MULTILINE
        )
        target_changed = previous_target is not None and previous_target.group(1) != chip
        if target_changed:
            backup = project_path / "sdkconfig.old"
            sdkconfig.replace(backup)
            logger.info("Saved the previous ESP-IDF configuration to %s", backup)

    settings = {
        "CONFIG_IDF_TARGET": f'"{chip}"',
        "CONFIG_PARTITION_TABLE_SINGLE_APP": "n",
        "CONFIG_PARTITION_TABLE_SINGLE_APP_LARGE": "n",
        "CONFIG_PARTITION_TABLE_TWO_OTA": "n",
        "CONFIG_PARTITION_TABLE_TWO_OTA_LARGE": "n",
        "CONFIG_PARTITION_TABLE_CUSTOM": "y",
        "CONFIG_PARTITION_TABLE_CUSTOM_FILENAME": '"partitions.csv"',
        "CONFIG_PARTITION_TABLE_FILENAME": '"partitions.csv"',
    }
    _update_sdkconfig(project_path / "sdkconfig.defaults", settings, default_flash_size=True)
    # Defaults alone do not override an existing sdkconfig's partition selection.
    if sdkconfig.is_file() or target_changed:
        _update_sdkconfig(sdkconfig, settings)
    _reset_esp32_build_caches(project_path / "build", chip)

    (config.source_dir_path / "fs").mkdir(parents=True, exist_ok=True)
    (project_path / "version.txt").write_text(config.project.version, encoding="utf-8")
    partition_header = "# ESP-IDF Partition Table\n# Name,   Type, SubType, Offset,  Size, Flags\n"
    (project_path / "partitions.csv").write_text(
        partition_header + "\n".join(esp32.partitions) + "\n\n", encoding="utf-8"
    )


def _update_sdkconfig(path: Path, settings: Dict[str, str], default_flash_size: bool = False) -> None:
    original = path.read_text(encoding="utf-8") if path.is_file() else ""
    lines = []
    for line in original.splitlines():
        option = re.match(r"(?:#\s*)?(CONFIG_\w+)(?:=|\s+is not set)", line)
        if option is None or option.group(1) not in settings:
            lines.append(line)
    # The shipped OTA partition map exceeds ESP-IDF's 2 MB flash default.
    if default_flash_size and not re.search(r"^CONFIG_ESPTOOLPY_FLASHSIZE(?:_\d+MB)?=", original, re.MULTILINE):
        lines.append("CONFIG_ESPTOOLPY_FLASHSIZE_4MB=y")
    lines.extend(f"# {key} is not set" if value == "n" else f"{key}={value}" for key, value in settings.items())
    content = "\n".join(lines) + "\n"
    if content != original:
        path.write_text(content, encoding="utf-8")


def _reset_esp32_build_caches(build_path: Path, chip: str) -> None:
    """Clear obsolete CMake configuration in every ESP-IDF build profile."""
    for cache in list(build_path.rglob("CMakeCache.txt")):
        if cache.is_symlink() or not cache.is_file():
            continue
        cached_target = re.search(r"^IDF_TARGET:[^=]+=(.+)$", cache.read_text(encoding="utf-8"), re.MULTILINE)
        if cached_target is None or cached_target.group(1).strip() == chip:
            continue
        cache.unlink()
        cmake_files = cache.parent / "CMakeFiles"
        if cmake_files.is_symlink():
            cmake_files.unlink()
        elif cmake_files.is_dir():
            shutil.rmtree(cmake_files)
        logger.info("Reset ESP-IDF CMake cache in %s for target %s", cache.parent, chip)


def gen_fs_esp32(config: Config) -> None:
    command = []
    partition_list = config.get_esp32_config().partitions
    fs_size = 0
    for i in partition_list:
        split_list = i.split(",")
        if "spiffs" in split_list[0]:
            fs_size = int(re.sub(",", "", split_list[4]), 16)

    try:
        project_path = config.project_root
        fs_in_dir = project_path / "main/fs"
        fs_out_dir = project_path / OUT_FS_DIR
        fs_out_bin = project_path / "build/spiffs.bin"
        fs_in_dir.mkdir(parents=True, exist_ok=True)
        fs_out_dir.mkdir(parents=True, exist_ok=True)

        shutil.copytree(fs_in_dir, fs_out_dir, dirs_exist_ok=True)

        idf_path = os.environ.get("IDF_PATH")
        command = [
            f"{idf_path}/components/spiffs/spiffsgen.py",
            str(fs_size),
            str(fs_out_dir),
            str(fs_out_bin),
        ]

        subprocess.run(command, cwd=project_path, check=True)
        logger.info("Generated %s of size:%s", fs_out_bin, fs_size)

    except subprocess.CalledProcessError:
        logger.error("%s fail", command)
        sys.exit(1)


def gen_single_binary_esp32(build_profile: str, config: Config) -> None:
    partition_list = config.get_esp32_config().partitions
    chip = config.get_esp32_config().chip

    build_dir = config.project_root / "build" / build_profile
    flasher_args_path = build_dir / "flash_args"
    if not flasher_args_path.is_file():
        logger.warning("%s does not exists", flasher_args_path)
        logger.info("Did you run pwrforge build --profile %s", build_profile)
        sys.exit(1)

    line_list = flasher_args_path.read_text().split()

    spiffs_addr = None
    for i in partition_list:
        if "spiffs" in i:
            split_list = i.split(",")
            spiffs_addr = split_list[3].strip()
            break

    flash_size = "4MB"
    for index, arg in enumerate(line_list):
        if "flash_size" in arg:
            flash_size = line_list[index + 1]
        if arg.endswith(".bin"):
            line_list[index] = str(build_dir / arg)

    command = [
        "esptool.py",
        "--chip",
        chip,
        "merge_bin",
        "-o",
        "build/flash_image.bin",
        "--fill-flash-size",
        f"{flash_size}",
    ]
    command.extend(line_list)

    if spiffs_addr:
        command.extend([spiffs_addr, "build/spiffs.bin"])

    try:
        logger.info("Running: %s", " ".join(command))
        subprocess.run(command, cwd=config.project_root, check=True)
    except subprocess.CalledProcessError:
        logger.error("Generation of single binary failed")
        sys.exit(1)
