"""Testinfra-проверки роли healthcheck (DoD A.5, TST-03).

Симуляции через shim'ы ping/systemctl:
- «жив» — exit 0, STATUS=ok, fallback не активируется;
- «упал» — exit 1, немедленный fallback (routing state), рестарт сервиса;
- 3 неудачных рестарта подряд — кулдаун 30 минут, рестарты прекращаются,
  fallback удерживается (HC-W5);
- восстановление — немедленный возврат на WARP (HC-W4);
- awg1: экспоненциальный backoff рестартов (HC-A4);
- Prometheus textfile при включённой опции (NF-07);
- таймеры enabled, лог-файлы с logrotate.
"""

import re
import subprocess
import time

import pytest


def _sh(host, cmd):
    return host.run(cmd)


def _call_count(host, pattern):
    result = _sh(host, f"grep -c '{pattern}' /tmp/fake-systemctl.calls || true")
    return int(result.stdout.strip() or 0)


def _set_ping_mode(host, mode):
    _sh(host, f"echo {mode} > /tmp/fake-ping-mode")


@pytest.fixture()
def clean_state(host):
    """Сброс состояния между тестами: счётчики, лог shim'ов, режимы ping/wg."""
    _sh(host, "rm -f /var/lib/awg-health/* /tmp/fake-systemctl.calls")
    _set_ping_mode(host, "ok")
    _sh(host, "echo fresh > /tmp/fake-wg-mode")
    _sh(host, "/usr/local/bin/awg-routing.sh warp >/dev/null")
    return None


def test_scripts_deployed_and_executable(host):
    for path in ("/usr/local/bin/check-warp.sh", "/usr/local/bin/check-awg1.sh",
                 "/usr/local/lib/awg-health/common.sh"):
        f = host.file(path)
        assert f.exists, f"{path} не развёрнут"
        assert f.mode == 0o755, f"{path}: права не 0755"


def test_timers_enabled_and_active(host):
    for timer in ("awg-watchdog-warp.timer", "awg-watchdog-awg1.timer"):
        svc = host.service(timer)
        assert svc.is_enabled, f"{timer} не включён"
        assert svc.is_running, f"{timer} не активен"


def test_logrotate_configured(host):
    f = host.file("/etc/logrotate.d/awg-watchdog")
    assert f.exists
    content = f.content_string
    assert "awg-watchdog-warp.log" in content
    assert "awg-watchdog-awg1.log" in content
    assert "copytruncate" in content


def test_warp_healthy_returns_zero_and_keeps_warp(host, clean_state):
    result = _sh(host, "/usr/local/bin/check-warp.sh")
    assert result.rc == 0, result.stderr
    assert "STATUS=ok component=warp" in result.stdout
    # HC-W4: живой WARP — режим маршрутизации warp.
    state = host.file("/run/awg-routing.state")
    assert "mode warp" in state.content_string


def test_warp_failure_falls_back_immediately_and_restarts(host, clean_state):
    _set_ping_mode(host, "fail")
    result = _sh(host, "/usr/local/bin/check-warp.sh")
    assert result.rc == 1, "при сбое WARP exit code должен быть 1"
    assert "STATUS=fail component=warp" in result.stdout
    # HC-W3: немедленный fallback — routing state переключён в fallback.
    state = host.file("/run/awg-routing.state")
    assert "mode fallback" in state.content_string
    # Рестарт сервиса выполнен.
    assert _call_count(host, "restart wg-quick@warp") == 1


def test_warp_failure_logs_machine_readable(host, clean_state):
    _set_ping_mode(host, "fail")
    _sh(host, "/usr/local/bin/check-warp.sh")
    log = host.file("/var/log/awg-watchdog-warp.log")
    assert log.exists
    assert re.search(r"STATUS=fail component=warp", log.content_string)


def test_warp_cooldown_stops_restarts_after_three(host, clean_state):
    # HC-W5: 3 рестарта подряд — затем пауза, fallback сохраняется.
    _set_ping_mode(host, "fail")
    for _ in range(4):
        _sh(host, "/usr/local/bin/check-warp.sh")
    assert _call_count(host, "restart wg-quick@warp") == 3, (
        "после 3 подряд рестартов должны прекратиться (кулдаун)"
    )
    # Шестой прогон: рестартов всё ещё нет, fallback активен.
    _sh(host, "/usr/local/bin/check-warp.sh")
    _sh(host, "/usr/local/bin/check-warp.sh")
    assert _call_count(host, "restart wg-quick@warp") == 3
    state = host.file("/run/awg-routing.state")
    assert "mode fallback" in state.content_string
    cooldown = host.file("/var/lib/awg-health/warp-cooldown-ts")
    assert cooldown.exists, "нет отметки кулдауна"


def test_warp_recovery_returns_to_warp_and_resets_counter(host, clean_state):
    _set_ping_mode(host, "fail")
    _sh(host, "/usr/local/bin/check-warp.sh")
    _set_ping_mode(host, "ok")
    result = _sh(host, "/usr/local/bin/check-warp.sh")
    assert result.rc == 0, result.stderr
    # RT-04/HC-W4: немедленный возврат на WARP.
    state = host.file("/run/awg-routing.state")
    assert "mode warp" in state.content_string
    counter = host.file("/var/lib/awg-health/warp-fails")
    assert "0" in counter.content_string, "счётчик неудач не сброшен"


def test_warp_prometheus_textfile_written(host, clean_state):
    _set_ping_mode(host, "ok")
    _sh(host, "/usr/local/bin/check-warp.sh")
    prom = host.file("/var/lib/awg-health/status.prom")
    assert prom.exists, "textfile не записан при PROM_ENABLED=1"
    content = prom.content_string
    assert re.search(r'awg_component_alive\{component="warp"\} 1', content)


def test_awg1_healthy_returns_zero(host, clean_state):
    result = _sh(host, "/usr/local/bin/check-awg1.sh")
    assert result.rc == 0, result.stderr
    assert "STATUS=ok component=awg1" in result.stdout


def test_awg1_failure_restarts_with_backoff(host, clean_state):
    # HC-A4: экспоненциальная задержка 1, 2, 4, ... до 5 минут; попытки не
    # прекращаются. Первая неудача — рестарт сразу (delay=60 с, прошло > 60 с).
    # Полный сбой: ping fail И handshake устаревший (иначе «или»-критерий живости).
    _set_ping_mode(host, "fail")
    _sh(host, "echo stale > /tmp/fake-wg-mode")
    first = _sh(host, "/usr/local/bin/check-awg1.sh")
    assert first.rc == 1
    assert _call_count(host, "restart awg-quick@awg1") == 1
    # Быстрый повтор: backoff ещё не истёк — рестартов больше нет.
    _sh(host, "/usr/local/bin/check-awg1.sh")
    assert _call_count(host, "restart awg-quick@awg1") == 1
    # Попытки продолжаются: скрипт снова вызывается и логирует waiting.
    second = _sh(host, "/usr/local/bin/check-awg1.sh")
    assert second.rc == 1
    assert "action=waiting" in second.stdout


def test_awg1_handshake_fresh_counts_as_alive(host, clean_state):
    # HC-A2 («или»-критерий): ping не проходит, но handshake свежий — жив.
    _set_ping_mode(host, "fail")
    result = _sh(host, "/usr/local/bin/check-awg1.sh")
    # shim systemctl show возвращает свежий handshake (режим fresh).
    assert result.rc == 0, f"свежий handshake должен считаться живым: {result.stdout}"


def test_awg1_failure_prometheus_zero(host, clean_state):
    # Симуляция долгой недоступности: подменяем ts последнего рестарта,
    # чтобы backoff считался истёкшим, и рестарт случился.
    _set_ping_mode(host, "fail")
    _sh(host, "echo stale > /tmp/fake-wg-mode")
    _sh(host, "/usr/local/bin/check-awg1.sh")
    _sh(host, "echo 1 > /var/lib/awg-health/awg1-last-restart-ts")
    _sh(host, "/usr/local/bin/check-awg1.sh")
    prom = host.file("/var/lib/awg-health/status.prom")
    assert re.search(r'awg_component_alive\{component="awg1"\} 0', prom.content_string)
