"""Пиннинг внешних установщиков (AWG-02, WR-01, BOT-01).

Версия, контрольная сумма и источник фиксируются в defaults ролей. Тест
защищает от отката к `releases/latest` (непредсказуемые шаги установщика) и
от рассинхронизации версии и sha256 при обновлении.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent

SEMVER = re.compile(r"^v\d+\.\d+\.\d+$")
PLAIN_SEMVER = re.compile(r"^\d+\.\d+\.\d+$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
MINISIGN_PUBKEY = re.compile(r"^R[Ww][A-Za-z0-9+/]{54}$")


def _defaults(role: str) -> dict:
    path = REPO_ROOT / "roles" / role / "defaults" / "main.yml"
    return yaml.safe_load(path.read_text())


def test_amneziawg_installer_pinned() -> None:
    """Установщик bivlked: версия, sha256, minisign и отключённый latest."""
    d = _defaults("amneziawg")
    assert SEMVER.match(d["amneziawg_installer_version"]), d["amneziawg_installer_version"]
    assert d["amneziawg_installer_use_latest"] is False
    assert SHA256.match(d["amneziawg_installer_sha256"]), "sha256 должен быть 64 hex"
    assert MINISIGN_PUBKEY.match(d["amneziawg_minisign_pubkey"]), "minisign-ключ"
    assert d["amneziawg_installer_asset"].endswith(".sh")
    assert "bivlked" in d["amneziawg_installer_repo"]
    # AWG-02: установщик должен стартовать с --mobile (порт 443/udp, preset
    # mobile) — иначе он открывает в ufw случайный свободный порт, который после
    # restore станет «висящим» правилом (см. ТЗ AWG-02).
    assert "--yes" in d["amneziawg_install_flags"].split()
    assert "--mobile" in d["amneziawg_install_flags"].split()


def test_amneziawg_installer_url_not_latest() -> None:
    """При use_latest=false URL обязан содержать download/<версия>, не latest."""
    d = _defaults("amneziawg")
    release_path = d["amneziawg_installer_release_path"]
    assert "amneziawg_installer_version" in release_path
    assert d["amneziawg_installer_url"].count("amneziawg_installer_release_path") == 1


@pytest.mark.parametrize(
    ("role", "version_key", "sha_key", "repo_key"),
    [
        ("warp", "warp_wgcf_version", "warp_wgcf_sha256", "warp_wgcf_repo"),
        ("awgram", "awgram_version", "awgram_installer_sha256", "awgram_repo"),
    ],
)
def test_binary_pins(role: str, version_key: str, sha_key: str, repo_key: str) -> None:
    """Бинарники/установщики сторонних проектов пиннятся версией и sha256."""
    d = _defaults(role)
    assert SEMVER.match(str(d[version_key])) or PLAIN_SEMVER.match(
        str(d[version_key])
    ), d[version_key]
    assert SHA256.match(d[sha_key]), f"{role}: {sha_key} должен быть 64 hex"
    assert d[repo_key] and "/" in d[repo_key]


def test_no_latest_release_urls_in_repo() -> None:
    """Регрессия: в проекте не должно остаться ссылок на latest-релиз.

    latest делает установку невоспроизводимой; версия обязана быть в defaults.
    Строка собирается из частей, чтобы сам тест не был «нарушителем».
    """
    pattern = "releases/" + "latest/download"
    offenders = []
    for path in REPO_ROOT.rglob("*"):
        if not path.is_file() or ".venv" in path.parts or ".git" in path.parts:
            continue
        if "__pycache__" in path.parts or path.suffix in {".png", ".gz", ".db", ".pyc"}:
            continue
        try:
            text = path.read_text(errors="ignore")
        except OSError:
            continue
        if pattern in text:
            offenders.append(str(path.relative_to(REPO_ROOT)))
    assert not offenders, "Откат к releases/latest: " + ", ".join(offenders)
