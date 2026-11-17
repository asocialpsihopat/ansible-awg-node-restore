"""Обёртка pytest над tests/test_obf_verification.yml: гоняет РЕАЛЬНЫЙ код
сравнения обфускации (AWG-05) через ansible-playbook на localhost.
TST-03: тесты выполняются вместе с кодом; AWG-05 — критический инвариант ТЗ.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("yaml_case", ["same", "tampered", "vars-dict"])
def test_obfuscation_comparison(yaml_case: str) -> None:
    """Каждый кейс фикстуры должен пройти; падение плейбука = падение теста."""
    result = subprocess.run(
        [
            "ansible-playbook",
            "tests/test_obf_verification.yml",
            "-i", "localhost,",
            "--connection=local",
            # В тестах не нужна проверка хост-ключей и не должно быть vault.
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, (
        f"Кейс {yaml_case} не прошёл — AWG-05 логика сломана.\n"
        f"stdout:\n{result.stdout[-4000:]}\nstderr:\n{result.stderr[-2000:]}"
    )
