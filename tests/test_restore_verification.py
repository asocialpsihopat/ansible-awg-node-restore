"""Обёртка pytest над tests/test_restore_verification.yml: гоняет РЕАЛЬНЫЙ код
посткондишена AWG-04 (roles/amneziawg/tasks/verify-restore.yml) через
ansible-playbook на localhost. Один прогон покрывает все кейсы (совпадение,
подмена, архив без server/, гигиена временного каталога), потому что кейсы
последовательны внутри одного плейбука.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_restore_verification_playbook() -> None:
    """Плейбук должен пройти целиком; любое падение = регрессия проверки."""
    result = subprocess.run(
        [
            "ansible-playbook",
            "tests/test_restore_verification.yml",
            "-i", "localhost,",
            "--connection=local",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, (
        "Проверка AWG-04 сломана (см. кейсы в tests/test_restore_verification.yml).\n"
        f"stdout:\n{result.stdout[-6000:]}\nstderr:\n{result.stderr[-2000:]}"
    )
