"""Testinfra-проверки роли awg_client (DoD A.2, TST-03)."""

import re

import pytest


def test_conf_deployed_with_600_root(host):
    conf = host.file("/etc/amnezia/amneziawg/awg1.conf")
    assert conf.exists
    assert conf.user == "root"
    assert conf.group == "root"
    assert conf.mode == 0o600


def test_conf_contains_table_off(host):
    # CL-02: изоляция от policy-routing.
    content = host.file("/etc/amnezia/amneziawg/awg1.conf").content_string
    assert "Table = off" in content


def test_conf_content_matches_fixture(host):
    # CL-01: содержимое соответствует (расшифрованному) исходнику.
    fixture = host.file(
        "/root/awg1-fixture.conf"  # prepare копирует для сверки
    )
    assert host.file("/etc/amnezia/amneziawg/awg1.conf").content_string == fixture.content_string


def test_dropin_after_and_wants(host):
    # CL-04: After + Wants, строго не Requires.
    dropin = host.file("/etc/systemd/system/awg-quick@awg0.service.d/awg-client-order.conf")
    assert dropin.exists
    content = dropin.content_string
    assert "After=awg-quick@awg1.service" in content
    assert "Wants=awg-quick@awg1.service" in content
    # Директива Requires= не должна присутствовать (комментарии не в счёт).
    assert re.search(r"^Requires\W", content, re.M) is None, "ТЗ запрещает Requires= (HC-A5)"


def test_service_enabled_and_active(host):
    # CL-03 (mock-юнит с RemainAfterExit — активен после старта).
    svc = host.service("awg-quick@awg1")
    assert svc.is_enabled
    assert svc.is_running


def test_endpoint_ip_fact_resolved(host):
    # CL-05/RT-06: endpoint извлечён и разрешён для защиты от петли.
    result = host.run("grep -c '203.0.113.10' /etc/amnezia/amneziawg/awg1.conf")
    assert result.rc == 0
