"""Рендер и shellcheck bash-шаблонов скриптов (TST, best practices осени 2026).

Шаблоны `roles/*/templates/*.sh.j2` — это реальный bash, который исполняется на
целевом хосте (health-check, routing). Статический shellcheck ловит опечатки и
опасные конструкции ещё до molecule.

Тест рендерит Jinja2-шаблоны с безопасными фиктивными значениями (ключи, пути,
флаги) и прогоняет `shellcheck --severity=warning`, если бинарь доступен в
системе. Без shellcheck тест пропускается (pytest.skip), не падает.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
jinja2 = pytest.importorskip("jinja2")

# Фиктивные значения для рендера (не секреты): покрывают все переменные,
# встречающиеся в шаблонах. Значения-пустышки безопасны для синтаксиса.
DUMMY_VARS = {
    # Переменные, реально встречающиеся в шаблонах *.sh.j2 (healthcheck + telegram).
    # Значения-пустышки безопасны для синтаксиса и shellcheck.
    "healthcheck_lib_dir": "/usr/local/lib/awg-health",
    "healthcheck_bgp_log": "/var/log/awg-watchdog-bgp.log",
    # Константы каскада (group_vars/all/main.yml; их подставляет check-warp.sh).
    "routing_base_table": 100,
    "routing_base_pref": 100,
    "routing_rf_table": 200,
    "routing_rf_pref": 50,
    # awg-telegram-route.sh.j2 (роль telegram).
    "awg_client_interface": "awg1",
    "telegram_env_path": "/etc/default/awg-telegram-route",
    "telegram_table": 102,
    "telegram_rule_pref": 25,
    "telegram_cidr_url": "https://core.telegram.org/resources/cidr.txt",
    "telegram_cache_file": "/var/lib/awg-telegram/telegram-cidr.txt",
    "telegram_fetch_timeout": 8,
}


def _shell_templates() -> list[Path]:
    return sorted((REPO_ROOT / "roles").glob("*/templates/*.sh.j2"))


def _render(path: Path) -> str:
    env = jinja2.Environment(keep_trailing_newline=True, autoescape=False)
    template = env.from_string(path.read_text())
    # StrictUndefined ловил бы пропущенные переменные, но часть шаблонов
    # использует default() фильтры; даём достаточный набор фикстур.
    try:
        return template.render(**DUMMY_VARS)
    except jinja2.UndefinedError:
        # Рендерим с tolerant-подстановкой для прочих переменных.
        return template.render()


def test_shell_templates_discovered() -> None:
    assert _shell_templates(), "Не найдены шаблоны *.sh.j2 — обновите glob"


@pytest.mark.parametrize("template", _shell_templates(), ids=lambda p: p.parent.parent.name)
def test_rendered_template_passes_shellcheck(template: Path) -> None:
    shellcheck = shutil.which("shellcheck")
    rendered = _render(template)
    if shellcheck is None:
        pytest.skip("shellcheck не установлен в системе")

    proc = subprocess.run(
        [shellcheck, "--severity=warning", "--shell=bash", "-"],
        input=rendered,
        capture_output=True,
        text=True,
    )
    # shellcheck rc: 0 — чисто; 1 — предупреждения/ошибки.
    assert proc.returncode == 0, (
        f"shellcheck {template.relative_to(REPO_ROOT)}:\n{proc.stdout}\n{proc.stderr}"
    )
