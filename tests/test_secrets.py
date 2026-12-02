"""Гигиена секретов для публичного репозитория.

Проверяет, что чувствительные пути игнорируются git и что ни один
tracked-файл не содержит паттернов приватных ключей/токенов.
Этот тест — автоматизация постоянного правила из AGENTS.md
(«Гигиена секретов при развитии проекта»).
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent

# Пути, которые НИКОГДА не должны оказаться под контролем git.
MUST_BE_IGNORED: tuple[str, ...] = (
    "group_vars/all/vault.yml",
    "files/awg-backup.tar.gz",
    "files/awg1.conf",
    "files/awg2.conf",
    "files/awgram.db",
    "vault-pass.txt",
    "inventory.local.ini",
    ".venv/pyvenv.cfg",
)

# Паттерны секретов для сканирования содержимого tracked-файлов.
# Регрессионная цель: ловим правки, в которых ключ случайно вписан в код/доку.
SECRET_PATTERNS: tuple[tuple[str, str], ...] = (
    ("PEM-приватный ключ", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("WireGuard/AmneziaWG приватный ключ", re.compile(r"\bPrivateKey\s*=\s*[A-Za-z0-9+/]{43}=")),
    ("WARP-токен (арбитраж)", re.compile(r"\bAR-.*-.*-.*\bTOKEN\b")),
    ("Telegram-токен бота", re.compile(r"\b\d{8,12}:AA[A-Za-z0-9_-]{33}\b")),
)

# Файлы, которые сканируются: только tracked git'ом (маленькие текстовые).
SKIP_SUFFIXES = {".tar.gz", ".db", ".enc", ".zip", ".7z", ".png", ".jpg"}


def _git(*args: str) -> str:
    """Запустить git в корне репозитория; ошибка = падение теста (root cause!)."""
    proc = subprocess.run(
        ["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    )
    return proc.stdout


@pytest.mark.parametrize("path", MUST_BE_IGNORED)
def test_sensitive_paths_are_ignored(path: str) -> None:
    """Чувствительный путь не должен быть tracked и должен попадать в .gitignore."""
    tracked = _git("ls-files").splitlines()
    assert path not in tracked, (
        f"ЧУВСТВИТЕЛЬНЫЙ ФАЙЛ В РЕПОЗИТОРИИ: {path}. "
        "Удалить из индекса (git rm --cached) и проверить .gitignore. "
        "Если файл с секретом уже в истории — ротация ключа + git filter-repo."
    )
    check = subprocess.run(
        ["git", "check-ignore", path], cwd=REPO_ROOT, capture_output=True, text=True
    )
    assert check.returncode == 0, f"{path} не покрыт .gitignore"


def test_no_secrets_in_tracked_files() -> None:
    """Ни один tracked текстовый файл не содержит паттернов секретов."""
    tracked = [f for f in _git("ls-files").splitlines() if not f.endswith(tuple(SKIP_SUFFIXES))]
    offenders: list[str] = []
    for relpath in tracked:
        content = (REPO_ROOT / relpath).read_text(errors="replace")
        for label, pattern in SECRET_PATTERNS:
            if pattern.search(content):
                offenders.append(f"{relpath}: {label}")
    assert not offenders, (
        "Подозрение на секрет в tracked-файлах:\n" + "\n".join(offenders)
        + "\nСместить значение в vault/вне репо и проверить историю (gitleaks)."
    )


def test_vault_example_has_no_real_values() -> None:
    """vault.yml.example — шаблон: не содержит заполненных секретных значений."""
    content = (REPO_ROOT / "group_vars/all/vault.yml.example").read_text()
    for label, pattern in SECRET_PATTERNS:
        assert not pattern.search(content), f"{label} в шаблоне vault.yml.example"
