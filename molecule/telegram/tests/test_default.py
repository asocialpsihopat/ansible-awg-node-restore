"""Testinfra-проверки роли telegram (DoD A.4, TST-03).

Проверяются (RT-TG-01..RT-TG-04):
- скрипт и окружение развёрнуты с правильными правами;
- правила ip rule: правило Telegram (pref 25) присутствует, перехватывает
  трафик после endpoint (10000) и перед WARP RF (50) и Base (100);
- таблица 102: маршруты CIDR Telegram через awg1, БЕЗ default;
- ExecStartPost drop-in для awg-quick@awg1 вызывает скрипт с подкомандой up;
- подкоманды up/down: down удаляет правило и очищает таблицу;
- источники CIDR: network → cache → builtin (fallback);
- идемпотентность: повторные запуски не создают дубликаты.
"""

import re


def test_script_deployed(host):
    script = host.file("/usr/local/bin/awg-telegram-route.sh")
    assert script.exists
    assert script.user == "root"
    assert script.mode == 0o755


def test_env_file_deployed(host):
    env = host.file("/etc/default/awg-telegram-route")
    assert env.exists
    assert env.mode == 0o644
    # Значения из тестового инвентаря (RULE_PREF берётся из routing_telegram_pref = 25).
    assert "AWG1_DEV=awg1" in env.content_string
    assert "TABLE=102" in env.content_string
    assert "RULE_PREF=25" in env.content_string
    assert "CIDR_URL=file:///usr/share/awg-test/telegram-cidr.txt" in env.content_string


def test_telegram_timer_enabled_and_active(host):
    timer = host.service("awg-telegram-route.timer")
    assert timer.is_enabled
    assert timer.is_running


def test_telegram_service_runs_and_exits_successfully(host):
    # oneshot без RemainAfterExit: после прогона юнит неактивен, но успешен
    # (именно это позволяет таймеру с OnUnitActiveSec взводиться заново).
    host.run("systemctl start awg-telegram-route.service")
    result = host.run("systemctl show -p Result --value awg-telegram-route.service")
    assert result.stdout.strip() == "success", result.stdout


def test_telegram_service_is_not_remain_after_exit(host):
    # RemainAfterExit=yes + OnUnitActiveSec: таймер навсегда застревает
    # (NextElapseUSecMonotonic=infinity), список CIDR Telegram не обновляется
    # после загрузки (RT-TG-03). Прямое поведенческое воспроизведение зависит
    # от гонки активации при загрузке, поэтому проверяем инвариант юнита и
    # состояние таймера (см. также tests/test_healthcheck_paths.py).
    result = host.run(
        "systemctl show -p RemainAfterExit --value awg-telegram-route.service"
    )
    assert result.stdout.strip() == "no", result.stdout
    next_elapse = host.run(
        "systemctl show -p NextElapseUSecMonotonic --value awg-telegram-route.timer"
    ).stdout.strip()
    assert "infinity" not in next_elapse, next_elapse



def test_telegram_dropin_present(host):
    dropin = host.file("/etc/systemd/system/awg-quick@awg1.service.d/telegram-routes.conf")
    assert dropin.exists
    assert "ExecStartPost=/usr/local/bin/awg-telegram-route.sh up" in dropin.content_string


def _rules(host):
    return host.run("ip rule show").stdout


def _table_routes(host, table):
    return host.run(f"ip route show table {table}").stdout


def test_telegram_rule_present_before_rf(host):
    # Перехват Telegram ДО РФ-правила: CIDRs Telegram попадают в BGP-фид
    # antifilter — иначе трафик ушёл бы через WARP вместо awg1.
    # Приоритет 25 (routing_telegram_pref) выше WARP RF (50) и Base (100).
    rules = _rules(host)
    assert re.search(r"^25:.*lookup 102", rules, re.M)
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


def test_telegram_up_subcommand(host):
    result = host.run("/usr/local/bin/awg-telegram-route.sh up")
    assert result.rc == 0, result.stderr
    assert "STATUS=ok component=telegram-route" in result.stdout


def test_telegram_down_subcommand(host):
    # Сначала применяем маршруты
    host.run("/usr/local/bin/awg-telegram-route.sh up")
    # Затем down — должен удалить правило и очистить таблицу
    result = host.run("/usr/local/bin/awg-telegram-route.sh down")
    assert result.rc == 0, result.stderr
    assert "STATUS=ok component=telegram-route subcommand=down" in result.stdout
    # Правило должно быть удалено
    assert not re.search(r"^25:.*lookup 102", _rules(host), re.M)
    # Таблица должна быть пуста
    assert "91.108.4.0/22" not in _table_routes(host, 102)


def test_telegram_cache_fallback_when_source_unreachable(host):
    # ENV_PATH=/dev/null снимает env-файл; переменные процесса его дополняют.
    result = host.run(
        "ENV_PATH=/dev/null CIDR_URL=file:///nonexistent/telegram-cidr.txt"
        " /usr/local/bin/awg-telegram-route.sh up"
    )
    assert result.rc == 0, result.stderr
    assert "source=cache" in result.stdout
    assert re.search(r"^91\.108\.4\.0/22 dev awg1", _table_routes(host, 102), re.M)


def test_telegram_builtin_fallback_without_cache(host):
    result = host.run(
        "ENV_PATH=/dev/null CIDR_URL=file:///nonexistent/telegram-cidr.txt"
        " CACHE_FILE=/nonexistent/telegram-cidr.txt"
        " /usr/local/bin/awg-telegram-route.sh up"
    )
    assert result.rc == 0, result.stderr
    assert "source=builtin" in result.stdout
    # 185.76.151.0/24 есть только во встроенном списке, не в фикстуре.
    assert re.search(r"^185\.76\.151\.0/24 dev awg1", _table_routes(host, 102), re.M)


def test_telegram_skips_when_interface_missing(host):
    # RT-TG-03: гонка на boot — осознанный skip с exit 0, а не ошибка.
    result = host.run(
        "ENV_PATH=/dev/null AWG1_DEV=awg-nonexistent /usr/local/bin/awg-telegram-route.sh up"
    )
    assert result.rc == 0, result.stderr
    assert "STATUS=skip component=telegram-route" in result.stdout


def test_telegram_idempotent_no_duplicates(host):
    first = host.run("/usr/local/bin/awg-telegram-route.sh up")
    second = host.run("/usr/local/bin/awg-telegram-route.sh up")
    assert first.rc == 0 and second.rc == 0
    routes = _table_routes(host, 102)
    # ip route replace не создаёт дубликатов конкретного маршрута.
    assert len(re.findall(r"^91\.108\.4\.0/22 ", routes, re.M)) == 1
    assert len(re.findall(r"^25:", _rules(host), re.M)) == 1
