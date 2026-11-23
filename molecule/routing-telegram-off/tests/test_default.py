"""Testinfra-проверки выключенной Telegram-маршрутизации (RT-TG-01).

Сценарий с `awg_telegram_route_enabled: false`: отключение — не «ничего
не трогать», а гарантированное отсутствие всех артефактов (юнитов, drop-in,
скрипта, кэша, правил и маршрутов).

prepare.yml предварительно применяет роль с ВКЛЮЧЁННЫМ Telegram (реально
создаёт артефакты), поэтому проверки ниже подтверждают именно ОЧИСТКУ после
enabled, а не «чистый контейнер».
"""

import re

import pytest


def _rules(host):
    return host.run("ip rule show").stdout


def _table_routes(host, table):
    return host.run(f"ip route show table {table}").stdout


def test_telegram_unit_files_absent(host):
    for path in (
        "/etc/systemd/system/awg-telegram-route.service",
        "/etc/systemd/system/awg-telegram-route.timer",
        "/usr/local/bin/awg-telegram-route.sh",
        "/etc/default/awg-telegram-route",
        "/etc/systemd/system/awg-quick@awg1.service.d/telegram-routes.conf",
        "/var/lib/awg-telegram",
    ):
        assert not host.file(path).exists, f"{path} должен отсутствовать"


def test_telegram_timer_absent(host):
    # systemctl is-enabled для несуществующего юнита возвращает rc=4 (not-found);
    # testinfra Service.is_enabled допускает только rc 0/1, поэтому прямой вызов.
    result = host.run("systemctl is-enabled awg-telegram-route.timer")
    assert result.rc == 4, result.stdout + result.stderr
    assert result.stdout.strip() == "not-found"


def test_telegram_rule_absent(host):
    assert not re.search(r"^25:.*lookup 102", _rules(host), re.M), "правило Telegram осталось"


def test_telegram_table_empty(host):
    routes = _table_routes(host, 102)
    assert routes.strip() == "", f"таблица 102 не пуста: {routes!r}"


def test_base_routing_still_works(host):
    # Отключение опции не должно ломать базовый каскад (RT-03/RT-06).
    # Новый базовый каскад: table 100, pref 100 (не 30000/101)
    rules = _rules(host)
    assert re.search(r"^100:.*iif awg0 lookup 100", rules, re.M)
    assert re.search(r"^10000:.*lookup main", rules, re.M)
