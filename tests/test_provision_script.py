"""Unit-тесты скрипта провижининга amneziawg (AWG-02/AWG-03).

Гоняется РЕАЛЬНЫЙ roles/amneziawg/files/awg-provision.sh с фейковым
установщиком bivlked: проверяется контракт кодов возврата (0/10/1),
счётчик перезагрузок и идемпотентность. Перезагрузка хоста не выполняется
(её оркестрирует Ansible).
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "roles" / "amneziawg" / "files" / "awg-provision.sh"
SHIM = REPO_ROOT / "roles" / "amneziawg" / "files" / "reboot-shim" / "reboot"

SYSTEMCTL_SHIM = """#!/bin/sh
case "$1" in
  is-active)
    state=$(cat "$SYSTEMCTL_STATE" 2>/dev/null || echo inactive)
    [ "$state" = "active" ] && exit 0 || exit 3
    ;;
  *) exit 0 ;;
esac
"""


def _write(path: Path, content: str, mode: int = 0o755) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    path.chmod(mode)
    return path


def _paths(tmp_path: Path) -> dict[str, Path]:
    return {
        "conf": tmp_path / "awg0.conf",
        "setup_state": tmp_path / "awg" / "setup_state",
        "state_file": tmp_path / "systemctl-state",
        "state_dir": tmp_path / "awg",
        "calls": tmp_path / "calls",
        "invoked": tmp_path / "invoked",
    }


def _setup(tmp_path: Path, installer_body: str, max_reboots: int = 2):
    """Собрать изолированное окружение провижининга."""
    p = _paths(tmp_path)
    bin_dir = tmp_path / "bin"
    _write(bin_dir / "systemctl", SYSTEMCTL_SHIM)
    p["state_file"].write_text("inactive")

    installer = _write(
        tmp_path / "installer.sh", installer_body.format_map({k: str(v) for k, v in p.items()})
    )
    env_file = _write(
        tmp_path / "awg-provision.env",
        "\n".join(
            [
                f"INSTALLER_PATH={installer}",
                'INSTALL_FLAGS=""',
                f"CONFIG_PATH={p['conf']}",
                "SERVICE=awg-quick@awg0",
                f"SETUP_STATE={p['setup_state']}",
                f"STATE_DIR={p['state_dir']}",
                f"MAX_REBOOTS={max_reboots}",
                f"REBOOT_SHIM_DIR={tmp_path / 'no-reboot'}",
                f"LOG_FILE={tmp_path / 'provision.log'}",
                "",
            ]
        ),
        mode=0o644,
    )
    _write(tmp_path / "no-reboot" / "reboot", SHIM.read_text())

    env = {
        **os.environ,
        "ENV_PATH": str(env_file),
        "AWG_PROVISION_ALLOW_NONROOT": "1",
        "SYSTEMCTL_STATE": str(p["state_file"]),
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
    }
    return env, p


def _run(env) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(SCRIPT), "run"], env=env, capture_output=True, text=True
    )


def test_fresh_install_success(tmp_path):
    """Установщик завершился, конфиг и сервис на месте → rc 0."""
    env, p = _setup(
        tmp_path,
        """#!/bin/bash
set -e
mkdir -p "$(dirname "{conf}")"
printf '[Interface]\\n' > "{conf}"
echo active > "{state_file}"
rm -f "{setup_state}"
""",
    )
    result = _run(env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "detail=installed" in result.stdout
    assert not (p["state_dir"] / "provision-reboots").exists()


def test_two_reboots_then_success(tmp_path):
    """Состояния 2 и 3 → два запроса перезагрузки, затем успех (AWG-03)."""
    env, p = _setup(
        tmp_path,
        """#!/bin/bash
set -e
mkdir -p "{state_dir}"
calls=$(cat "{calls}" 2>/dev/null || echo 0)
calls=$((calls + 1))
echo "$calls" > "{calls}"
mkdir -p "$(dirname "{conf}")"
case "$calls" in
  1) echo 2 > "{setup_state}" ;;
  2) echo 3 > "{setup_state}" ;;
  *)
    printf '[Interface]\\n' > "{conf}"
    echo active > "{state_file}"
    rm -f "{setup_state}"
    ;;
esac
""",
    )
    results = [_run(env) for _ in range(3)]
    assert [r.returncode for r in results] == [10, 10, 0], [r.stdout for r in results]
    # Счётчик перезагрузок сбрасывается при успехе (следующий прогон — с нуля).
    assert not (p["state_dir"] / "provision-reboots").exists()


def test_reboot_limit_exceeded(tmp_path):
    """Третья перезагрузка запрещена: rc 1 и явный статус (AWG-03)."""
    env, p = _setup(
        tmp_path,
        """#!/bin/bash
mkdir -p "{state_dir}"
echo 2 > "{setup_state}"
""",
    )
    codes = [_run(env).returncode for _ in range(3)]
    assert codes == [10, 10, 1], codes
    last = _run(env)
    assert "too-many-reboots" in last.stdout
    assert last.returncode == 1


def test_installer_failure_without_reboot(tmp_path):
    """Установщик упал без признака перезагрузки → rc 1, без «успеха»."""
    env, _p = _setup(tmp_path, "#!/bin/bash\nexit 1\n")
    result = _run(env)
    assert result.returncode == 1
    assert "installer-failed" in result.stdout


def test_already_installed_is_noop(tmp_path):
    """Повторный запуск при готовом awg0 установщик не вызывает (AWG-06)."""
    env, p = _setup(tmp_path, "#!/bin/bash\ntouch '{invoked}'\n")
    p["conf"].parent.mkdir(parents=True, exist_ok=True)
    p["conf"].write_text("[Interface]\n")
    p["state_file"].write_text("active")

    result = _run(env)
    assert result.returncode == 0
    assert "already-installed" in result.stdout
    assert not p["invoked"].exists()


def test_installer_missing(tmp_path):
    """Отсутствие установщика — явная ошибка, не тишина."""
    env, _p = _setup(tmp_path, "#!/bin/bash\nexit 0\n")
    env_path = Path(env["ENV_PATH"])
    env_path.write_text(
        env_path.read_text().replace("INSTALLER_PATH=", "INSTALLER_PATH=/nonexistent/", 1)
    )
    result = _run(env)
    assert result.returncode == 1
    assert "installer-not-found" in result.stdout


def test_reboot_shim_missing(tmp_path):
    """Отсутствие reboot-шима — явная ошибка (иначе установщик перезагрузит хост)."""
    env, _p = _setup(tmp_path, "#!/bin/bash\nexit 0\n")
    shim_dir = next(
        Path(line.split("=", 1)[1])
        for line in Path(env["ENV_PATH"]).read_text().splitlines()
        if line.startswith("REBOOT_SHIM_DIR=")
    )
    shim_dir.rename(tmp_path / "shim-moved")
    result = _run(env)
    assert result.returncode == 1
    assert "reboot-shim-missing" in result.stdout


@pytest.mark.parametrize("nonroot", ["0", "1"])
def test_root_guard(tmp_path, nonroot):
    """Без root скрипт работает только с явным тестовым хуком."""
    env, _p = _setup(tmp_path, "#!/bin/bash\nexit 0\n")
    env["AWG_PROVISION_ALLOW_NONROOT"] = nonroot
    result = _run(env)
    if nonroot == "1" or os.geteuid() == 0:
        assert result.returncode != 1 or "root-required" not in result.stdout
    else:
        assert result.returncode == 1
        assert "root-required" in result.stdout
