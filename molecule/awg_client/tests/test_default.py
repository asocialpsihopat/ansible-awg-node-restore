"""Testinfra-проверки роли awg_client (DoD A.2, TST-03)."""

import re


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


def test_conf_transformed_correctly(host):
    # CL-01/CL-02: конфиг трансформирован — DNS удалён, Table=off, PostUp/PreDown добавлены,
    # обфускация сохранена verbatim, секция Peer не изменена.
    content = host.file("/etc/amnezia/amneziawg/awg1.conf").content_string
    # Исходные параметры сохранены
    assert "PrivateKey = REDACTED-FIXTURE-AWG1-PRIVATE-KEY" in content
    assert "Address = 10.8.2.2/32" in content
    assert "PublicKey = REDACTED-FIXTURE-AWG1-PUBLIC-KEY" in content
    assert "Endpoint = 203.0.113.10:51820" in content
    assert "AllowedIPs = 0.0.0.0/0" in content
    assert "PersistentKeepalive = 25" in content
    # DNS удалён (в фикстуре его нет, но проверяем)
    assert "DNS =" not in content
    # Table = off присутствует
    assert "Table = off" in content
    # PostUp/PreDown для base cascade добавлены
    assert "ip rule add iif awg0 lookup 100 priority 100" in content
    assert "ip route replace default dev %i table 100" in content
    assert "MASQUERADE" in content
    assert "FORWARD" in content
    # PreDown также присутствует
    assert "ip rule del iif awg0 lookup 100" in content
    assert "ip route flush table 100" in content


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


# RT-07: fail-closed для клиентского трафика.
# Проверяем: скрипт/юнит на месте, юнит enabled, DROP правило в FORWARD.


def test_failclosed_script_installed(host):
    script = host.file("/usr/local/sbin/awg-failclosed.sh")
    assert script.exists
    assert script.user == "root"
    assert script.mode == 0o755
    # Скрипт не должен содержать MASQUERADE на WAN (fail-open запрещён).
    # Проверяем именно iptables-команду, а не слово в комментариях.
    content = script.content_string
    # Не должно быть iptables ... -j MASQUERADE (команда, а не комментарий)
    import re
    masq_cmd = re.search(r'^iptables.*-j\s+MASQUERADE', content, re.M)
    assert masq_cmd is None, f"Найдена MASQUERADE-команда: {masq_cmd.group(0)}"


def test_failclosed_unit_enabled(host):
    unit = host.service("awg-failclosed")
    assert unit.is_enabled
    # RemainAfterExit=yes — unit активен после oneshot.
    assert unit.is_running


def test_failclosed_drop_rule_exists(host):
    # WAN определяется из default route; в молекуле это eth0 (docker bridge).
    # Проверяем наличие DROP правила для iif awg0.
    result = host.run("iptables -C FORWARD -i awg0 -o eth0 -j DROP")
    assert result.rc == 0, f"DROP iif awg0 -o eth0 не найден: {result.stderr}"


def test_failclosed_script_idempotent(host):
    # Повторный запуск скрипта не должен менять состояние (changed=unchanged).
    result = host.run("/usr/local/sbin/awg-failclosed.sh")
    assert result.rc == 0
    assert "unchanged" in result.stdout
