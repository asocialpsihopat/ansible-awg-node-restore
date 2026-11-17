"""Testinfra-проверки роли routing (DoD A.4, TST-03).

Проверяются:
- скрипт и окружение развёрнуты с правильными правами;
- правила ip rule: база (setup) идемпотентна, дублей нет;
- симуляция сбоя WARP: fallback переводит РФ-правило на таблицу awg1;
- возврат: warp возвращает РФ-правило на таблицу BGP-фида;
- защита от петли: endpoint AWG1 идёт в main (RT-06);
- статус-строка машиночитаема (NF-03).
"""

import re
import time

import pytest


def test_script_deployed(host):
    script = host.file("/usr/local/bin/awg-routing.sh")
    assert script.exists
    assert script.user == "root"
    assert script.group == "root"
    assert script.mode == 0o755


def test_env_file_deployed(host):
    env = host.file("/etc/default/awg-routing")
    assert env.exists
    assert env.user == "root"
    assert env.mode == 0o644
    # Значения из тестового инвентаря (не «магические» в тесте — сверяются с env).
    assert "TABLE_AWG1=101" in env.content_string
    assert "TABLE_RF=10003" in env.content_string
    assert "AWG1_ENDPOINT_IP=203.0.113.10" in env.content_string


def test_service_enabled_and_active(host):
    svc = host.service("awg-routing")
    assert svc.is_enabled
    # oneshot + RemainAfterExit: после старта считается active.
    assert svc.is_running


def _rules(host):
    return host.run("ip rule show").stdout


def _table_routes(host, table):
    return host.run(f"ip route show table {table}").stdout


def test_setup_rules_present(host):
    rules = _rules(host)
    # RT-03: НЕ-РФ трафик → таблица awg1 (default).
    assert re.search(r"^30000:.*lookup 101", rules, re.M)
    # RT-06: защита от петли — endpoint идёт в main.
    assert re.search(r"^10000:.*lookup main", rules, re.M)


def test_awg1_table_has_default_route(host):
    # Таблица awg1 наполняется скриптом (Table=off в awg1.conf, CL-02).
    routes = _table_routes(host, 101)
    assert re.search(r"^default dev awg1", routes, re.M)


def test_setup_is_idempotent_no_duplicate_rules(host):
    before = _rules(host)
    count_before = len(re.findall(r"^30000:", before, re.M))
    result = host.run("/usr/local/bin/awg-routing.sh setup")
    assert result.rc == 0, result.stderr
    after = _rules(host)
    count_after = len(re.findall(r"^30000:", after, re.M))
    assert count_after == count_before == 1, "setup создаёт дубликаты ip rule"


def test_warp_mode_points_rf_to_bgp_table(host):
    result = host.run("/usr/local/bin/awg-routing.sh warp")
    assert result.rc == 0, result.stderr
    assert re.search(r"^20000:.*lookup 10003", _rules(host), re.M)
    assert "STATUS=ok component=routing mode=warp" in result.stdout


def test_fallback_switches_rf_to_awg1_immediately(host):
    # RT-02: немедленный fallback РФ-трафика на awg1 при сбое WARP.
    result = host.run("/usr/local/bin/awg-routing.sh fallback")
    assert result.rc == 0, result.stderr
    assert re.search(r"^20000:.*lookup 101", _rules(host), re.M)
    assert "STATUS=ok component=routing mode=fallback" in result.stdout
    state = host.file("/run/awg-routing.state")
    assert state.exists
    assert "mode fallback" in state.content_string


def test_fallback_is_idempotent(host):
    first = host.run("/usr/local/bin/awg-routing.sh fallback")
    second = host.run("/usr/local/bin/awg-routing.sh fallback")
    assert first.rc == 0 and second.rc == 0
    # Повторный fallback не порождает второе правило РФ.
    assert len(re.findall(r"^20000:", _rules(host), re.M)) == 1


def test_return_to_warp_after_recovery(host):
    # RT-04: при восстановлении WARP РФ-трафик немедленно возвращается на WARP.
    host.run("/usr/local/bin/awg-routing.sh fallback")
    result = host.run("/usr/local/bin/awg-routing.sh warp")
    assert result.rc == 0, result.stderr
    assert re.search(r"^20000:.*lookup 10003", _rules(host), re.M)


def test_status_returns_zero_and_machine_readable(host):
    result = host.run("/usr/local/bin/awg-routing.sh status")
    assert result.rc == 0, result.stderr
    match = re.search(r"STATUS=ok component=routing mode=(warp|fallback)", result.stdout)
    assert match, f"статус не машиночитаем: {result.stdout!r}"


def test_endpoint_route_not_in_awg1_table(host):
    # RT-06: endpoint 203.0.113.10 не должен маршрутизироваться через awg1.
    routes = _table_routes(host, 101)
    assert "203.0.113.10" not in routes, "endpoint AWG1 попал в таблицу awg1 (петля!)"
