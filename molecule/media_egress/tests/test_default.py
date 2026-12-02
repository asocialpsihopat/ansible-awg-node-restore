"""Testinfra-проверки роли media_egress и watchdog'а медиа-туннеля.

Реальный туннель в контейнере не поднимается: awg-quick замокан, ping и
iptables заменены shim'ами (prepare.yml), ip — реальный (dummy-интерфейсы).
Проверяются:
- трансформация конфига: DNS и прежние Table/PostUp удалены, Table=off ровно
  один, обфускация и [Peer] сохранены, права 0600;
- политика: правило iif awg0 → таблица 41, SNAT на адрес из Address, FORWARD;
- идемпотентность скриптов и снятие политики (фолбек);
- watchdog: ok → маршруты восстановлены, fail → немедленный withdraw и
  рестарт сервиса с backoff; повторная проверка после восстановления.
"""

import re

MEDIA_ENV = "/etc/default/media-egress"
APPLY = "/usr/local/sbin/media-egress-apply.sh"
WITHDRAW = "/usr/local/sbin/media-egress-withdraw.sh"
CONF = "/etc/amnezia/amneziawg/awg2.conf"
PREFIXES = "/etc/awg-media-egress/prefixes.txt"


def _sh(host, cmd):
    return host.run(cmd)


def _set_ping(host, mode):
    _sh(host, f"echo {mode} > /tmp/fake-ping-mode")


def _rules(host):
    return _sh(host, "ip rule show").stdout


def _media_routes(host):
    out = _sh(host, "ip route show table 41").stdout.strip()
    return [line for line in out.splitlines() if line.strip()]


def _cleanup(host):
    """Снять правило/маршруты/NAT перед каждым сценарием."""
    _sh(host, f"{WITHDRAW} >/dev/null 2>&1 || true")
    _sh(host, "rm -f /tmp/fake-iptables.rules /tmp/fake-systemctl.calls")
    _sh(host, "rm -f /var/lib/awg-health/media-fails /var/lib/awg-health/media-last-restart-ts")


# --- Конфиг туннеля -------------------------------------------------------


def test_conf_deployed_600(host):
    conf = host.file(CONF)
    assert conf.exists
    assert conf.user == "root"
    assert conf.group == "root"
    assert conf.mode == 0o600


def test_conf_transformed(host):
    content = host.file(CONF).content_string
    # Ровно один Table = off; исходный Table = 123 удалён.
    assert content.count("Table = off") == 1
    assert "Table = 123" not in content
    # DNS не переносится: резолвером управляет отдельная роль.
    assert not re.search(r"^DNS\s*=", content, re.M)
    # Прежние PostUp/PreDown удалены, добавлены скрипты политики.
    assert "/bin/false" not in content
    assert f"PostUp = {APPLY}" in content
    assert f"PreDown = {WITHDRAW}" in content
    # Обфускация сохранена verbatim.
    for line in (
        "Jc = 3",
        "Jmin = 45",
        "Jmax = 118",
        "S1 = 70",
        "S2 = 98",
        "S3 = 64",
        "S4 = 14",
        "HeaderProtectionKey = TEST-HEADER-PROTECTION-KEY-PLACEHOLDER=",
        "ContentPaddingAddition = 17-37",
    ):
        assert line in content
    # Peer не изменён.
    assert "Endpoint = 203.0.113.1:51820" in content
    assert "AllowedIPs = 0.0.0.0/0" in content
    assert "PersistentKeepalive = 25" in content
    assert "Address = 10.99.0.2/32" in content


# --- Политика маршрутизации -----------------------------------------------


def test_policy_artifacts(host):
    prefixes = host.file(PREFIXES)
    assert prefixes.exists
    assert prefixes.mode == 0o644
    assert len(prefixes.content_string.splitlines()) >= 100

    env = host.file(MEDIA_ENV)
    assert env.exists
    env_text = env.content_string
    assert "MEDIA_IFACE=awg2" in env_text
    assert "MEDIA_CLIENT_IFACE=awg0" in env_text
    assert "MEDIA_CLIENT_NET=10.13.1.0/24" in env_text
    assert "MEDIA_SOURCE_IP=10.99.0.2" in env_text
    assert "MEDIA_TABLE=41" in env_text
    assert "MEDIA_PRIORITY=30" in env_text
    assert "MEDIA_PROBE_IP=10.99.0.1" in env_text

    for script in (APPLY, WITHDRAW):
        f = host.file(script)
        assert f.exists
        assert f.mode == 0o755


def test_service_ordering_dropin(host):
    dropin = host.file("/etc/systemd/system/awg-quick@awg2.service.d/10-after-client-interface.conf")
    assert dropin.exists
    text = dropin.content_string
    assert "After=awg-quick@awg0.service" in text
    assert "Wants=awg-quick@awg0.service" in text


def test_tunnel_service_and_watchdog_enabled(host):
    svc = host.service("awg-quick@awg2")
    assert svc.is_enabled
    timer = host.service("awg-watchdog-media.timer")
    assert timer.is_enabled
    assert timer.is_running


def test_apply_installs_policy_idempotently(host):
    _cleanup(host)
    _set_ping(host, "ok")

    assert _sh(host, APPLY).rc == 0
    assert "lookup 41" in _rules(host)
    routes = _media_routes(host)
    assert len(routes) >= 100
    assert all("dev awg2" in line for line in routes)

    nat = host.file("/tmp/fake-iptables.rules").content_string
    assert "SNAT --to-source 10.99.0.2" in nat
    assert "-s 10.13.1.0/24 -o awg2" in nat
    assert "RELATED,ESTABLISHED" in nat

    # Повторное применение не плодит правила и маршруты.
    assert _sh(host, APPLY).rc == 0
    assert len([l for l in _rules(host).splitlines() if "lookup 41" in l]) == 1
    assert len(_media_routes(host)) == len(routes)
    nat_lines = [
        line
        for line in host.file("/tmp/fake-iptables.rules").content_string.splitlines()
        if "SNAT --to-source 10.99.0.2" in line
    ]
    assert len(nat_lines) == 1


def test_apply_without_probe_adds_no_routes(host):
    _cleanup(host)
    _set_ping(host, "fail")
    assert _sh(host, APPLY).rc == 0
    # Правило и NAT ставятся, но маршрутов нет: трафик уходит в базовый каскад.
    assert "lookup 41" in _rules(host)
    assert _media_routes(host) == []


def test_withdraw_removes_policy(host):
    _cleanup(host)
    _set_ping(host, "ok")
    assert _sh(host, APPLY).rc == 0
    assert _sh(host, WITHDRAW).rc == 0
    assert "lookup 41" not in _rules(host)
    assert _media_routes(host) == []
    nat = host.file("/tmp/fake-iptables.rules").content_string
    assert "SNAT --to-source 10.99.0.2" not in nat


# --- Watchdog -------------------------------------------------------------


def test_watchdog_ok_restores_routes(host):
    _cleanup(host)
    _set_ping(host, "ok")
    result = _sh(host, "/usr/local/bin/check-media.sh")
    assert result.rc == 0
    assert "STATUS=ok component=media" in result.stdout
    assert len(_media_routes(host)) >= 100


def test_watchdog_fail_falls_back_and_restarts(host):
    _cleanup(host)
    _set_ping(host, "ok")
    assert _sh(host, APPLY).rc == 0
    assert _media_routes(host)

    _set_ping(host, "fail")
    result = _sh(host, "/usr/local/bin/check-media.sh")
    assert result.rc == 1
    assert "STATUS=fail component=media" in result.stdout
    # Немедленный фолбек: правило и маршруты сняты.
    assert "lookup 41" not in _rules(host)
    assert _media_routes(host) == []
    # Сервис перезапущен (через shim systemctl).
    calls = host.file("/tmp/fake-systemctl.calls").content_string
    assert "restart awg-quick@awg2" in calls


def test_watchdog_recovers_after_restore(host):
    _cleanup(host)
    _set_ping(host, "fail")
    assert _sh(host, "/usr/local/bin/check-media.sh").rc == 1
    _set_ping(host, "ok")
    result = _sh(host, "/usr/local/bin/check-media.sh")
    assert result.rc == 0
    assert len(_media_routes(host)) >= 100
    assert host.file("/var/lib/awg-health/media-fails").content_string.strip() == "0"
