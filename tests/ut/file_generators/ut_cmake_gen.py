import subprocess
from pathlib import Path

import pytest

from pwrforge.file_generators.base_gen import write_template
from tests.ut.utils import get_test_project_config


@pytest.mark.parametrize("chip", ["esp32", "esp32s3", "esp32c3"])
def test_esp32_cmake_selects_chip_before_initializing_idf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, chip: str
) -> None:
    config = get_test_project_config("esp32")
    config.project_root = tmp_path
    config.get_esp32_config().chip = chip
    idf_path = tmp_path / "esp-idf"
    cmake_path = idf_path / "tools/cmake"
    cmake_path.mkdir(parents=True)
    # Capture the target when ESP-IDF is included, before project() is called.
    (cmake_path / "project.cmake").write_text(
        'if(DEFINED ENV{IDF_TARGET})\n  set(IDF_TARGET "$ENV{IDF_TARGET}")\n'
        "elseif(NOT IDF_TARGET)\n  set(IDF_TARGET esp32)\nendif()\n"
        'file(WRITE "${CMAKE_BINARY_DIR}/selected-idf-target" "${IDF_TARGET}")\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("IDF_PATH", str(idf_path))
    monkeypatch.setenv("IDF_TARGET", "esp32")
    monkeypatch.delenv("pwrforge_BUILD_TARGET", raising=False)
    write_template(tmp_path / "CMakeLists.txt", "CMakeLists.txt.j2", {"config": config})

    subprocess.run(["cmake", "-S", str(tmp_path), "-B", str(tmp_path / "build")], check=True)

    assert (tmp_path / "build/selected-idf-target").read_text(encoding="utf-8") == chip


def test_x86_cmake_defaults_to_the_project_target_and_generates_elf(tmp_path: Path) -> None:
    config = get_test_project_config("x86")
    config.project_root = tmp_path

    write_template(tmp_path / "CMakeLists.txt", "CMakeLists.txt.j2", {"config": config})
    write_template(tmp_path / "src/CMakeLists.txt", "cpp/cmake-src-x86.j2", {"config": config})
    write_template(
        tmp_path / "src/testproject.cpp",
        "cpp/main.cpp.j2",
        {"project": config.project, "bin_name": "testproject"},
    )

    root_cmake = (tmp_path / "CMakeLists.txt").read_text(encoding="utf-8")
    source_cmake = (tmp_path / "src/CMakeLists.txt").read_text(encoding="utf-8")

    assert 'set(ENV{pwrforge_BUILD_TARGET} "x86")' in root_cmake
    assert 'set_target_properties(${PROJECT_NAME} PROPERTIES SUFFIX ".elf")' in source_cmake
    assert config.project.default_target.get_bin_path("testproject") == "build/x86/Debug/bin/testproject.elf"

    subprocess.run(["cmake", "-S", str(tmp_path), "-B", str(tmp_path / "build")], check=True)
    subprocess.run(["cmake", "--build", str(tmp_path / "build")], check=True)

    assert (tmp_path / "build/bin/testproject.elf").is_file()
