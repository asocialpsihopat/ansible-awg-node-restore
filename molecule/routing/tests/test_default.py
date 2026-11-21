"""Testinfra-проверки роли routing (DoD A.4, TST-03).

Проверяются:
- скрипт и окружение развёрнуты с правильными правами;
- правила ip rule: база (setup) идемпотентна, дублей нет;
- симуляция сбоя WARP: fallback переводит РФ-правило на таблицу awg1;
- возврат: warp возвращает РФ-правило на таблицу BGP-фида;
- защита от петли: endpoint AWG1 идёт в main (RT-06);
- статус-строка машиночитаема (NF-03);
- маршрутизация Telegram через awg1: правило, таблица, источники
  (network/cache/builtin), идемпотентность (RT-TG-01..RT-TG-04).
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


def test_setup_rules_have_selectors(host):
    rules = _rules(host)
    # RT-03: только трафик клиентов (iif awg0) → таблица awg1.
    assert re.search(r"^30000:.*iif awg0 lookup 101", rules, re.M)
    # RT-01/RT-02: правило РФ-трафика тоже ограничено интерфейсом клиентов.
    assert re.search(r"^20000:.*iif awg0 lookup (10003|101)", rules, re.M)
    # RT-06: endpoint — точный /32 в main, а НЕ catch-all (регрессия P0).
    # iproute2 печатает host-маршрут правила без "/32" — допускаем оба вида.
    assert re.search(r"^10000:.*to 203\.0\.113\.10(/32)? lookup main", rules, re.M)
    assert not re.search(r"^10000:\s+from all lookup main\s*$", rules, re.M)


def test_host_traffic_stays_in_main(host):
    # Хост-трафик (SSH, apt, BGP-сессия) не должен уезжать в тоннели.
    out = host.run("ip route get 8.8.8.8").stdout
    assert "table 101" not in out, out
    assert "table 10003" not in out, out


def test_client_traffic_non_ru_uses_awg1(host):
    # RT-03: НЕ-РФ трафик клиента (iif awg0) → default в таблице awg1.
    host.run("/usr/local/bin/awg-routing.sh warp")
    out = host.run("ip route get 8.8.8.8 from 10.13.1.2 iif awg0").stdout
    assert "dev awg1" in out, out
    assert "table 101" in out, out


def test_client_ru_traffic_uses_bgp_table(host):
    # RT-01: РФ-префикс из таблицы BGP-фида → warp.
    host.run("/usr/local/bin/awg-routing.sh warp")
    out = host.run("ip route get 5.255.255.242 from 10.13.1.2 iif awg0").stdout
    assert "dev warp" in out, out
    assert "table 10003" in out, out


def test_legacy_catchall_rule_is_normalized(host):
    # Апгрейд со старой версии: catch-all pref 10000 lookup main должен
    # быть заменён точным endpoint-правилом (регрессия P0).
    host.run("ip rule del pref 10000")
    host.run("ip rule add pref 10000 lookup main")
    assert re.search(r"^10000:\s+from all lookup main", _rules(host), re.M)
    result = host.run("/usr/local/bin/awg-routing.sh setup")
    assert result.rc == 0, result.stderr
    rules = _rules(host)
    assert not re.search(r"^10000:\s+from all lookup main", rules, re.M)
    assert re.search(r"^10000:.*to 203\.0\.113\.10(/32)? lookup main", rules, re.M)


def test_status_detects_rule_mismatch(host):
    # NF-03: status обязан возвращать exit 1 при расхождении, а не «ok».
    host.run("ip rule del pref 30000")
    host.run("ip rule add pref 30000 iif awg0 lookup 102")
    try:
        result = host.run("/usr/local/bin/awg-routing.sh status")
        assert result.rc == 1, result.stdout
        assert "STATUS=fail component=routing" in result.stdout
    finally:
        host.run("/usr/local/bin/awg-routing.sh setup")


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


def test_unit_has_no_forced_warp_execstart(host):
    # P0-4: юнит не должен безусловно включать warp при старте/рестарте —
    # это сбрасывало активный fallback и уводило РФ-трафик в blackhole.
    unit = host.file("/etc/systemd/system/awg-routing.service").content_string
    execstarts = [
        line for line in unit.splitlines()
        if line.startswith("ExecStart=")
    ]
    assert any("awg-routing.sh setup" in line for line in execstarts), execstarts
    assert not any(
        re.search(r"awg-routing\.sh\s+warp", line) for line in execstarts
    ), f"ExecStart ... warp остался в юните: {execstarts}"


def test_setup_after_boot_defaults_to_fallback(host):
    # P0-4 (safe fallback): без состояния (после загрузки) setup переводит
    # РФ-правило на awg1, а не на WARP.
    host.run("rm -f /run/awg-routing.state")
    result = host.run("/usr/local/bin/awg-routing.sh setup")
    assert result.rc == 0, result.stderr
    assert re.search(r"^20000:.*iif awg0 lookup 101", _rules(host), re.M), _rules(host)
    state = host.file("/run/awg-routing.state")
    assert "mode fallback" in state.content_string


def test_setup_preserves_existing_mode(host):
    # P0-4: при наличии состояния (обычный restart) setup не дёргает режим.
    host.run("/usr/local/bin/awg-routing.sh warp")
    result = host.run("/usr/local/bin/awg-routing.sh setup")
    assert result.rc == 0, result.stderr
    assert re.search(r"^20000:.*lookup 10003", _rules(host), re.M), _rules(host)
    state = host.file("/run/awg-routing.state")
    assert "mode warp" in state.content_string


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


def test_status_ok_when_full_cascade_present(host):
    # P1-1: status = ok только когда есть правила, NAT, FORWARD и ip_forward.
    host.run("/usr/local/bin/awg-routing.sh setup")
    result = host.run("/usr/local/bin/awg-routing.sh status")
    assert result.rc == 0, result.stdout
    assert "STATUS=ok component=routing" in result.stdout


def test_status_detects_missing_masquerade(host):
    # P1-1: пропавший MASQUERADE — расхождение (status должен упасть).
    host.run("/usr/local/bin/awg-routing.sh setup")
    host.run("iptables -t nat -D POSTROUTING -s 10.13.1.0/24 -o awg1 -j MASQUERADE")
    try:
        result = host.run("/usr/local/bin/awg-routing.sh status")
        assert result.rc == 1, result.stdout
        assert "nat-masquerade" in result.stdout
        assert "STATUS=fail component=routing" in result.stdout
    finally:
        host.run("/usr/local/bin/awg-routing.sh setup")


def test_status_detects_forwarding_disabled(host):
    # P1-1: выключенный ip_forward — расхождение.
    host.run("/usr/local/bin/awg-routing.sh setup")
    host.run("sysctl -w net.ipv4.ip_forward=0")
    try:
        result = host.run("/usr/local/bin/awg-routing.sh status")
        assert result.rc == 1, result.stdout
        assert "ip-forward" in result.stdout
    finally:
        host.run("sysctl -w net.ipv4.ip_forward=1")


def test_endpoint_route_not_in_awg1_table(host):
    # RT-06: endpoint 203.0.113.10 не должен маршрутизироваться через awg1.
    routes = _table_routes(host, 101)
    assert "203.0.113.10" not in routes, "endpoint AWG1 попал в таблицу awg1 (петля!)"


# --- RT-TG: маршрутизация трафика Telegram через awg1 ---

def test_telegram_script_deployed(host):
    script = host.file("/usr/local/bin/awg-telegram-route.sh")
    assert script.exists
    assert script.user == "root"
    assert script.mode == 0o755


def test_telegram_env_file_deployed(host):
    env = host.file("/etc/default/awg-telegram-route")
    assert env.exists
    assert env.mode == 0o644
    assert "AWG1_DEV=awg1" in env.content_string
    assert "TABLE=102" in env.content_string
    assert "RULE_PREF=15000" in env.content_string
    # Оффлайн-источник из host_vars molecule-сценария.
    assert "CIDR_URL=file:///usr/share/awg-test/telegram-cidr.txt" in env.content_string


def test_telegram_timer_enabled_and_active(host):
    timer = host.service("awg-telegram-route.timer")
    assert timer.is_enabled
    assert timer.is_running


def test_telegram_service_active(host):
    # Юнит статический (без [Install]): запускается таймером и ExecStartPost,
    # enabled не проверяем — только активность (oneshot + RemainAfterExit).
    assert host.service("awg-telegram-route").is_running


def test_telegram_dropin_present(host):
    dropin = host.file("/etc/systemd/system/awg-quick@awg1.service.d/telegram-routes.conf")
    assert dropin.exists
    assert "ExecStartPost=/usr/local/bin/awg-telegram-route.sh" in dropin.content_string


def test_telegram_rule_present_before_rf(host):
    # Перехват Telegram ДО РФ-правила: CIDRs Telegram попадают в BGP-фид
    # antifilter — иначе трафик ушёл бы через WARP вместо awg1.
    rules = _rules(host)
    assert re.search(r"^15000:.*lookup 102", rules, re.M)
    # Endpoint-правило — точный /32, не catch-all (регрессия P0).
    assert re.search(r"^10000:.*to 203\.0\.113\.10(/32)? lookup main", rules, re.M)


def test_telegram_routes_from_fixture(host):
    routes = _table_routes(host, 102)
    for cidr in ("91.108.4.0/22", "91.108.56.0/22", "149.154.160.0/20"):
        assert re.search(rf"^{re.escape(cidr)} dev awg1", routes, re.M), cidr


def test_telegram_no_default_in_its_table(host):
    # Таблица Telegram не содержит default: нематч-пакеты проходят к следующим
    # правилам (механизм таблицы РФ), иначе она перекрыла бы каскад.
    assert "default" not in _table_routes(host, 102)


def test_telegram_run_reports_network_source(host):
    result = host.run("/usr/local/bin/awg-telegram-route.sh")
    assert result.rc == 0, result.stderr
    assert "STATUS=ok component=telegram-route source=network" in result.stdout


def test_telegram_cache_fallback_when_source_unreachable(host):
    # ENV_PATH=/dev/null снимает env-файл; переменные процесса его дополняют.
    result = host.run(
        "ENV_PATH=/dev/null CIDR_URL=file:///nonexistent/telegram-cidr.txt"
        " /usr/local/bin/awg-telegram-route.sh"
    )
    assert result.rc == 0, result.stderr
    assert "source=cache" in result.stdout
    assert re.search(r"^91\.108\.4\.0/22 dev awg1", _table_routes(host, 102), re.M)


def test_telegram_builtin_fallback_without_cache(host):
    result = host.run(
        "ENV_PATH=/dev/null CIDR_URL=file:///nonexistent/telegram-cidr.txt"
        " CACHE_FILE=/nonexistent/telegram-cidr.txt"
        " /usr/local/bin/awg-telegram-route.sh"
    )
    assert result.rc == 0, result.stderr
    assert "source=builtin" in result.stdout
    # 185.76.151.0/24 есть только во встроенном списке, не в фикстуре.
    assert re.search(r"^185\.76\.151\.0/24 dev awg1", _table_routes(host, 102), re.M)


def test_telegram_skips_when_interface_missing(host):
    # RT-TG-03: гонка на boot — осознанный skip с exit 0, а не ошибка.
    result = host.run(
        "ENV_PATH=/dev/null AWG1_DEV=awg-nonexistent /usr/local/bin/awg-telegram-route.sh"
    )
    assert result.rc == 0, result.stderr
    assert "STATUS=skip component=telegram-route" in result.stdout


def test_telegram_idempotent_no_duplicates(host):
    first = host.run("/usr/local/bin/awg-telegram-route.sh")
    second = host.run("/usr/local/bin/awg-telegram-route.sh")
    assert first.rc == 0 and second.rc == 0
    routes = _table_routes(host, 102)
    # ip route replace не создаёт дубликатов конкретного маршрута.
    assert len(re.findall(r"^91\.108\.4\.0/22 ", routes, re.M)) == 1
    assert len(re.findall(r"^15000:", _rules(host), re.M)) == 1
