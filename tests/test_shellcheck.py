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
    "healthcheck_lib_dir": "/usr/local/lib/awg-health",
    "healthcheck_bgp_log": "/var/log/awg-watchdog-bgp.log",
    "awg_client_interface": "awg1",
    "healthcheck_bin_dir": "/usr/local/bin",
    "healthcheck_state_dir": "/var/lib/awg-health",
    "healthcheck_config_path": "/etc/default/awg-health",
    "healthcheck_ping_bin": "/bin/ping",
    "healthcheck_systemctl_bin": "/usr/bin/systemctl",
    "healthcheck_awg_bin": "/usr/bin/awg",
    "healthcheck_birdc_bin": "/usr/bin/birdc",
    "warp_interface": "warp",
    "warp_alive_ping_timeout_sec": 3,
    "warp_watchdog_service": "wg-quick@warp",
    "warp_max_consecutive_restarts": 3,
    "warp_restart_cooldown_sec": 1800,
    "awg1_internal_ip": "10.99.0.1",
    "awg1_handshake_stale_sec": 60,
    "awg1_restart_backoff_start_sec": 1,
    "awg1_restart_backoff_max_sec": 300,
    "awg_health_prom_enabled": True,
    "awg_health_prom_file": "status.prom",
    "routing_table_rf": 10003,
    "routing_table_awg1": 101,
    "routing_base_table": 100,
    "routing_base_pref": 100,
    "routing_rf_table": 200,
    "routing_rf_pref": 50,
    "routing_awg0_dev": "awg0",
    "routing_awg1_dev": "awg1",
    "routing_awg0_network": "10.13.1.0/24",
    "routing_awg1_endpoint_ip": "203.0.113.10",
    "routing_state_path": "/run/awg-routing.state",
    "routing_rule_pref_endpoint": 10000,
    "routing_rule_pref_rf": 20000,
    "routing_rule_pref_default": 30000,
    "routing_telegram_table": 102,
    "routing_telegram_rule_pref": 15000,
    "routing_script_path": "/usr/local/bin/awg-routing.sh",
    "routing_env_path": "/etc/default/awg-routing",
    "routing_telegram_script_path": "/usr/local/bin/awg-telegram-route.sh",
    "routing_telegram_env_path": "/etc/default/awg-telegram-route",
    "routing_telegram_service_name": "awg-telegram-route",
    "routing_telegram_cidr_url": "https://core.telegram.org/resources/cidr.txt",
    "routing_telegram_cache_file": "/var/lib/awg-telegram/telegram-cidr.txt",
    "routing_telegram_state_dir": "/var/lib/awg-telegram",
    "routing_telegram_boot_delay": "3min",
    "routing_telegram_random_delay_sec": 120,
    "routing_telegram_fetch_timeout": 8,
    "routing_telegram_interval": "4h",
    "routing_telegram_dropin_dir": "/etc/systemd/system/awg-quick@awg1.service.d",
    "routing_telegram_dropin_file": "telegram-routes.conf",
    "healthcheck_bgp_enabled": True,
    "healthcheck_bgp_protocol": "antifilter",
    "healthcheck_bgp_table": 10003,
    "healthcheck_bgp_min_routes": 1000,
    "healthcheck_routing_script": "/usr/local/bin/awg-routing.sh",
    "healthcheck_awg1_service": "awg-quick@awg1",
    "awg_client_dropin_dir": "/etc/systemd/system/awg-quick@awg0.service.d",
    "awg_client_dropin_file": "awg-client-order.conf",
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
