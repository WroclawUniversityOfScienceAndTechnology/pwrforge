import os
from fnmatch import fnmatch
from pathlib import Path
from typing import List, Set

import pytest
import toml
from pytest_subprocess import FakeProcess

from pwrforge.commands.docker import get_docker_compose_command
from pwrforge.commands.new import pwrforge_new
from pwrforge.commands.update import copy_file_if_not_exists, pwrforge_update
from pwrforge.config import pwrforgeTarget
from pwrforge.global_values import PWRFORGE_DEFAULT_CONFIG_FILE
from pwrforge.utils.conan_utils import DEFAULT_PROFILES
from pwrforge.utils.docker_utils import get_docker_project_name
from tests.ut.utils import get_all_files_recursively

TEST_PROJECT_NAME = "test_project"


@pytest.mark.parametrize("existing_project", [False, True])
def test_copy_templates_keeps_only_current_wheel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, existing_project: bool
) -> None:
    package_path = tmp_path / "package"
    templates = package_path / "templates" / ".devcontainer"
    templates.mkdir(parents=True)
    for version in ["0.0.10", "0.1.0", "0.1.1", "0.1.2"]:
        (templates / f"pwrforge-{version}-py3-none-any.whl").write_text(version, encoding="utf-8")
    (templates / "requirements.txt").write_text("template dependencies", encoding="utf-8")

    project_path = tmp_path / "project"
    docker_path = project_path / ".devcontainer"
    if existing_project:
        docker_path.mkdir(parents=True)
        for version in ["0.0.9", "0.1.0", "0.1.1"]:
            (docker_path / f"pwrforge-{version}-py3-none-any.whl").write_text("old contents", encoding="utf-8")
        (docker_path / "other-1.0-py3-none-any.whl").write_text("user wheel", encoding="utf-8")
        (docker_path / "requirements.txt").write_text("user dependencies", encoding="utf-8")

    monkeypatch.setattr("pwrforge.commands.update.PWRFORGE_PKG_PATH", package_path)
    monkeypatch.setattr("pwrforge.commands.update.__version__", "0.1.1")

    for _ in range(2):
        copy_file_if_not_exists(project_path)

        assert sorted(path.name for path in docker_path.glob("pwrforge-*.whl")) == ["pwrforge-0.1.1-py3-none-any.whl"]
        assert (docker_path / "pwrforge-0.1.1-py3-none-any.whl").read_text(encoding="utf-8") == "0.1.1"
        expected_requirements = "user dependencies" if existing_project else "template dependencies"
        assert (docker_path / "requirements.txt").read_text(encoding="utf-8") == expected_requirements
        if existing_project:
            assert (docker_path / "other-1.0-py3-none-any.whl").read_text(encoding="utf-8") == "user wheel"


def test_copy_templates_with_older_installed_metadata(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    package_path = tmp_path / "package"
    templates = package_path / "templates" / ".devcontainer"
    templates.mkdir(parents=True)
    for version, mtime in [("0.0.9", 1), ("0.0.10", 2)]:
        wheel = templates / f"pwrforge-{version}-py3-none-any.whl"
        wheel.write_text(version, encoding="utf-8")
        os.utime(wheel, (mtime, mtime))

    monkeypatch.setattr("pwrforge.commands.update.PWRFORGE_PKG_PATH", package_path)
    monkeypatch.setattr("pwrforge.commands.update.__version__", "0.0.2")
    project_path = tmp_path / "project"

    copy_file_if_not_exists(project_path)

    assert sorted(path.name for path in (project_path / ".devcontainer").glob("*.whl")) == [
        "pwrforge-0.0.10-py3-none-any.whl"
    ]


def get_expected_files(target: List[pwrforgeTarget]) -> Set[str]:
    wheel_filename = ".devcontainer/pwrforge-*-py3-none-any.whl"

    project_files = {
        "LICENSE",
        "CMakeLists.txt",
        "pwrforge.toml",
        "pwrforge.lock",
        ".clang-tidy",
        "conanfile.py",
        ".clang-format",
        "README.md",
        ".gitignore",
        ".gitlab-ci.yml",
        "setup.sh",
        "tests/CMakeLists.txt",
        "tests/conanfile.py",
        "tests/mocks/CMakeLists.txt",
        "tests/mocks/static_mock/CMakeLists.txt",
        "tests/mocks/static_mock/static_mock.h",
        "tests/it/CMakeLists.txt",
        "tests/ut/CMakeLists.txt",
        ".vscode/tasks.json",
        ".devcontainer/.env",
        ".devcontainer/Dockerfile",
        ".devcontainer/.gitlab-ci-custom.yml",
        ".devcontainer/docker-compose.yaml",
        ".devcontainer/devcontainer.json",
        ".devcontainer/Dockerfile-custom",
        ".devcontainer/requirements.txt",
        "src/CMakeLists.txt",
        "src/test_project.cpp",
        wheel_filename,
    }

    for t in target:
        if len(target) > 1:
            project_files.add(f"src/{t.value}-src.cmake")
        for profile in DEFAULT_PROFILES:
            project_files.add(f"config/conan/profiles/{t.value}_{profile}")

    if pwrforgeTarget.atsam in target:
        project_files.update(
            {
                ".devcontainer/openocd-script.cfg",
                "config/conan/profiles/arm_gcc_toolchain.cmake",
            }
        )

    if pwrforgeTarget.esp32 in target:
        project_files.update({"version.txt", "partitions.csv", "sdkconfig.defaults"})

    if pwrforgeTarget.stm32 in target:
        project_files.update(
            {
                ".devcontainer/openocd-script.cfg",
                "config/conan/profiles/stm32_gcc_toolchain.cmake",
            }
        )

    return project_files


def assert_files_match(all_files: Set[str], expected_files: Set[str]) -> None:
    wildcard_expected = {f for f in expected_files if "*" in f or "?" in f or "[" in f}
    exact_expected = expected_files - wildcard_expected

    unmatched_actual = all_files - exact_expected

    for pattern in wildcard_expected:
        matches = {f for f in all_files if fnmatch(f, pattern)}
        assert matches, f"Missing file matching pattern: {pattern}"
        unmatched_actual -= matches

    assert unmatched_actual == set()
    assert exact_expected - all_files == set()


@pytest.mark.parametrize(
    "target",
    [pwrforgeTarget.x86, pwrforgeTarget.esp32, pwrforgeTarget.stm32, pwrforgeTarget.atsam],
)
def test_update_project_content(target: pwrforgeTarget, tmp_path: Path) -> None:
    os.chdir(tmp_path)
    pwrforge_new(
        TEST_PROJECT_NAME,
        bin_name=None,
        lib_name=None,
        targets=[target],
        create_docker=False,
        git=False,
        chip=[],
    )
    os.chdir(TEST_PROJECT_NAME)

    pwrforge_update(Path(PWRFORGE_DEFAULT_CONFIG_FILE))

    all_files = get_all_files_recursively()
    expected_files = get_expected_files([target])
    assert_files_match(all_files, expected_files)


def test_update_multitarget_project_content(tmp_path: Path) -> None:
    os.chdir(tmp_path)
    targets = [
        pwrforgeTarget.x86,
        pwrforgeTarget.esp32,
        pwrforgeTarget.stm32,
        pwrforgeTarget.atsam,
    ]
    pwrforge_new(
        TEST_PROJECT_NAME,
        bin_name=None,
        lib_name=None,
        targets=targets,
        create_docker=False,
        git=False,
        chip=[],
    )
    os.chdir(TEST_PROJECT_NAME)

    pwrforge_update(Path(PWRFORGE_DEFAULT_CONFIG_FILE))

    all_files = get_all_files_recursively()
    expected_files = get_expected_files(targets)
    assert_files_match(all_files, expected_files)


def test_update_esp32_applies_chip_and_partition_changes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    pwrforge_new(TEST_PROJECT_NAME, None, None, [pwrforgeTarget.esp32], False, False, ["esp32c3"])
    project_path = tmp_path / TEST_PROJECT_NAME
    config_path = project_path / PWRFORGE_DEFAULT_CONFIG_FILE

    pwrforge_update(config_path)

    assert 'CONFIG_IDF_TARGET="esp32c3"' in (project_path / "sdkconfig.defaults").read_text(encoding="utf-8")
    (project_path / "sdkconfig").write_text('CONFIG_IDF_TARGET="esp32c3"\n', encoding="utf-8")
    config = toml.load(config_path)
    config["esp32"]["chip"] = "esp32s3"
    config["esp32"]["partitions"] = ["factory,app,factory,0x10000,1M,"]
    config_path.write_text(toml.dumps(config), encoding="utf-8")

    pwrforge_update(config_path)

    for filename in ["sdkconfig", "sdkconfig.defaults"]:
        content = (project_path / filename).read_text(encoding="utf-8")
        assert 'CONFIG_IDF_TARGET="esp32s3"' in content
        assert "CONFIG_PARTITION_TABLE_CUSTOM=y" in content
    assert (project_path / "sdkconfig.old").read_text(encoding="utf-8") == 'CONFIG_IDF_TARGET="esp32c3"\n'
    assert "factory,app,factory,0x10000,1M," in (project_path / "partitions.csv").read_text(encoding="utf-8")
    assert "toolchain-esp32s3.cmake" in (project_path / "config/conan/profiles/esp32_Debug").read_text(encoding="utf-8")


def test_update_project_with_docker(tmp_path: Path, fp: FakeProcess) -> None:
    os.chdir(tmp_path)
    pwrforge_new(TEST_PROJECT_NAME, None, None, [pwrforgeTarget.x86], True, False, [])
    os.chdir(TEST_PROJECT_NAME)
    called_subprocess_cmd = get_docker_compose_command(Path.cwd())
    called_subprocess_cmd.extend(["pull"])
    fp.register(called_subprocess_cmd)
    fp.register(["conan", "profile", "list"])
    fp.register(["conan", "profile", "detect"])
    fp.register(["pip", "show", "pwrforge"])

    pwrforge_update(Path(PWRFORGE_DEFAULT_CONFIG_FILE))


def test_update_project_with_docker_adds_host_groups(
    tmp_path: Path, fp: FakeProcess, monkeypatch: pytest.MonkeyPatch
) -> None:
    os.chdir(tmp_path)
    pwrforge_new(TEST_PROJECT_NAME, None, None, [pwrforgeTarget.x86], True, False, [])
    os.chdir(TEST_PROJECT_NAME)
    called_subprocess_cmd = get_docker_compose_command(Path.cwd())
    called_subprocess_cmd.extend(["pull"])
    fp.register(called_subprocess_cmd)
    fp.register(["conan", "profile", "list"])
    fp.register(["conan", "profile", "detect"])
    fp.register(["pip", "show", "pwrforge"])
    monkeypatch.setattr("pwrforge.file_generators.docker_gen.get_host_supplementary_group_ids", lambda: ["20", "46"])

    pwrforge_update(Path(PWRFORGE_DEFAULT_CONFIG_FILE))

    docker_compose_text = Path(".devcontainer/docker-compose.yaml").read_text(encoding="utf-8")
    dockerfile_text = Path(".devcontainer/Dockerfile").read_text(encoding="utf-8")
    env_text = Path(".devcontainer/.env").read_text(encoding="utf-8")
    devcontainer_text = Path(".devcontainer/devcontainer.json").read_text(encoding="utf-8")

    assert docker_compose_text.startswith(f"name: {get_docker_project_name(Path.cwd())}\n")
    assert "group_add:" in docker_compose_text
    assert '      - "20"' in docker_compose_text
    assert '      - "46"' in docker_compose_text
    assert "USER_NAME:" not in docker_compose_text
    assert "USER_PASSWORD:" not in docker_compose_text
    assert "ARG DEV_USER=ubuntu" in dockerfile_text
    assert 'echo "$DEV_USER ALL=(ALL) NOPASSWD:ALL"' in dockerfile_text
    assert 'groupadd -g "20" "hostgrp_20"' in dockerfile_text
    assert 'groupadd -g "46" "hostgrp_46"' in dockerfile_text
    assert "ARG USER_NAME" not in dockerfile_text
    assert "ARG USER_PASSWORD" not in dockerfile_text
    assert "USER_NAME=" not in env_text
    assert "USER_PASSWORD=" not in env_text
    assert "UID_NUMBER=" in env_text
    assert "GID_NUMBER=" in env_text
    assert '"remoteUser": "ubuntu"' in devcontainer_text


def test_update_project_stm32_uses_named_volume_cache(tmp_path: Path, fp: FakeProcess) -> None:
    os.chdir(tmp_path)
    pwrforge_new(TEST_PROJECT_NAME, None, None, [pwrforgeTarget.stm32], True, False, [])
    os.chdir(TEST_PROJECT_NAME)
    called_subprocess_cmd = get_docker_compose_command(Path.cwd())
    called_subprocess_cmd.extend(["pull"])
    fp.register(called_subprocess_cmd)
    fp.register(["conan", "profile", "list"])
    fp.register(["conan", "profile", "detect"])
    fp.register(["pip", "show", "pwrforge"])

    pwrforge_update(Path(PWRFORGE_DEFAULT_CONFIG_FILE))

    docker_compose_text = Path(".devcontainer/docker-compose.yaml").read_text(encoding="utf-8")
    dockerfile_text = Path(".devcontainer/Dockerfile").read_text(encoding="utf-8")
    openocd_script_text = Path(".devcontainer/openocd-script.cfg").read_text(encoding="utf-8")
    vscode_tasks_text = Path(".vscode/tasks.json").read_text(encoding="utf-8")
    toolchain_text = Path("config/conan/profiles/stm32_gcc_toolchain.cmake").read_text(encoding="utf-8")

    assert "pwrforge_stm32cube_cache:/home/ubuntu/.cache/pwrforge/stm32cube" in docker_compose_text
    assert "name: pwrforge_stm32cube_cache" in docker_compose_text
    assert '      - "3333:3333"' in docker_compose_text
    assert '      - "4444:4444"' in docker_compose_text
    assert '      - "6666:6666"' in docker_compose_text
    assert "source [find interface/stlink.cfg]" in openocd_script_text
    assert '"command": "pwrforge"' in vscode_tasks_text
    assert '"debug"' in vscode_tasks_text
    assert '"--openocd"' in vscode_tasks_text
    assert '"command": "pkill"' in vscode_tasks_text
    assert "https://github.com/STMicroelectronics/STM32CubeL4.git" in dockerfile_text
    assert "/opt/pwrforge-cache/stm32cube/stm32cubel4-src" in dockerfile_text
    assert "install -d -m 0775 /home/ubuntu/.cache/pwrforge/stm32cube" in dockerfile_text
    assert (
        "chown -R ${DEV_USER}:$GID_NUMBER /home/ubuntu/.cache/pwrforge/stm32cube /opt/pwrforge-cache/stm32cube"
        in dockerfile_text
    )
    assert "ENV HOME=/home/${DEV_USER}" in dockerfile_text
    assert 'set(FETCHCONTENT_BASE_DIR "$ENV{HOME}/.cache/pwrforge/stm32cube")' in toolchain_text
    assert (
        'set(PWRFORGE_STM32_CUBE_SOURCE_DIR "${FETCHCONTENT_BASE_DIR}/stm32cube${STM32_FAMILY_LOWER}-src")'
        in toolchain_text
    )
    assert (
        'set(PWRFORGE_STM32_CUBE_IMAGE_SOURCE_DIR "/opt/pwrforge-cache/stm32cube/stm32cube${STM32_FAMILY_LOWER}-src")'
        in toolchain_text
    )
    assert 'set("STM32_CUBE_${STM32_FAMILY}_PATH" "${PWRFORGE_STM32_CUBE_SOURCE_DIR}")' in toolchain_text
    assert (
        'message(STATUS "Using preloaded stm32 cube for stm32 ${STM32_FAMILY} '
        'family from ${PWRFORGE_STM32_CUBE_SOURCE_DIR}")' in toolchain_text
    )
    assert 'set("STM32_CUBE_${STM32_FAMILY}_PATH" "${PWRFORGE_STM32_CUBE_IMAGE_SOURCE_DIR}")' in toolchain_text
    assert (
        'message(STATUS "Using image stm32 cube for stm32 ${STM32_FAMILY} '
        'family from ${PWRFORGE_STM32_CUBE_IMAGE_SOURCE_DIR}")' in toolchain_text
    )
    assert 'set(FETCHCONTENT_BASE_DIR "$ENV{pwrforge_PROJECT_ROOT}/build/.cmake_fetch_cache")' in toolchain_text
    assert 'set(FETCHCONTENT_BASE_DIR "${CMAKE_SOURCE_DIR}/build/.cmake_fetch_cache")' in toolchain_text


def test_update_project_docker_pull_fails(tmp_path: Path, fp: FakeProcess) -> None:
    os.chdir(tmp_path)
    project_name = "test_project_with_docker"
    pwrforge_new(project_name, None, None, [pwrforgeTarget.x86], True, False, [])
    os.chdir(project_name)
    cmd_pull = get_docker_compose_command(Path.cwd())
    cmd_pull.extend(["pull"])
    fp.register(cmd_pull, returncode=1)
    cmd_build = get_docker_compose_command(Path.cwd())
    fp.register(["conan", "profile", "list"])
    fp.register(["conan", "profile", "detect"])
    fp.register(["pip", "show", "pwrforge"])

    cmd_build.extend(["build"])
    fp.register(cmd_build)
    pwrforge_update(Path(PWRFORGE_DEFAULT_CONFIG_FILE))
