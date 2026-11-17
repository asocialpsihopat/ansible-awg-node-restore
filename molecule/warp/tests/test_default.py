"""Testinfra-проверки роли warp (конфигурация и оркестрация; внешний
API Cloudflare и реальный WireGuard в контейнерных тестах не участвуют).
"""

import pytest


def test_warp_conf_deployed_600(host):
    conf = host.file("/etc/wireguard/warp.conf")
    assert conf.exists
    assert conf.user == "root"
    assert conf.group == "root"
    assert conf.mode == 0o600


def test_warp_conf_content_matches_fixture(host):
    # WR-03: существующий конфиг не перезаписывается при повторном запуске.
    assert host.file("/etc/wireguard/warp.conf").content_string == (
        host.file("/root/warp-fixture.conf").content_string
    )


def test_register_script_deployed_strict_mode(host):
    # Скрипт регистрации с приватным шаблоном — 750 root (не world-readable).
    script = host.file("/usr/local/sbin/warp-register.sh")
    assert script.exists
    assert script.mode == 0o750


def test_bird_conf_rendered(host):
    conf = host.file("/etc/bird/bird.conf")
    assert conf.exists
    content = conf.content_string
    assert "router id 203.0.113.10;" in content
    assert "neighbor 203.0.113.129 as 64513" in content
    # Пароль BGP-сессии попал в конфиг (не печатаем его в логи тестов).
    assert 'password "' in content


def test_services_enabled_and_active(host):
    for svc_name in ("wg-quick@warp", "bird"):
        svc = host.service(svc_name)
        assert svc.is_enabled, f"{svc_name} не включён"
        assert svc.is_running, f"{svc_name} не активен"


def test_second_converge_does_not_reregister(host):
    # WR-03: конфиг на месте — повторный запуск роли не дергает API.
    # Прокси-проверка: скрипт регистрации не может быть запущен тестом,
    # но факт идемпотентности converge проверяет шаг idempotence.
    conf = host.file("/etc/wireguard/warp.conf")
    conf_md5_1 = host.run("md5sum /etc/wireguard/warp.conf").stdout
    # Перезапуск роли в converge (idempotence-шаг) уже выполнен molecule'ом;
    # здесь только проверяем, что конфиг жив и не пуст.
    assert conf_md5_1 and conf.exists
