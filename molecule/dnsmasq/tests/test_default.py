"""Testinfra-проверки роли dnsmasq (раздел 3.7 ТЗ).

Проверяется воспроизведение конфигурации старого сервера (6 директив),
валидность конфига, привязка к адресу awg0 (а не 0.0.0.0) и фактический
ответ резолвера. Сеть/апстримы в контейнере недоступны — резолв проверяется
по локальной записи /etc/hosts. Настройки DNS клиентов роль не меняет
(проверяется отсутствием артефактов manage-скрипта).
"""

import re


def test_dnsmasq_config_installed(host):
    conf = host.file("/etc/dnsmasq.conf")
    assert conf.exists
    assert conf.user == "root"
    assert conf.mode == 0o644


def test_dnsmasq_config_reproduces_old_server(host):
    content = host.file("/etc/dnsmasq.conf").content_string
    # Ровно шесть активных директив старого сервера.
    active = [
        line
        for line in content.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    assert "no-resolv" in active
    assert "server=8.8.8.8@awg1" in active
    assert "server=1.1.1.1@awg1" in active
    assert "listen-address=10.13.1.1" in active
    assert "bind-dynamic" in active
    assert "add-subnet=46.8.100.195/24" in active
    assert len(active) == 6, active


def test_dnsmasq_config_not_including_dropins(host):
    # conf-dir не задан: чужие drop-in из /etc/dnsmasq.d не подхватываются,
    # конфигурация целиком управляется ролью.
    content = host.file("/etc/dnsmasq.conf").content_string
    assert not re.search(r"^\s*conf-(dir|file)=", content, re.M)


def test_dnsmasq_config_valid(host):
    result = host.run("dnsmasq --test")
    assert result.rc == 0, result.stderr


def test_dnsmasq_service_enabled_and_active(host):
    svc = host.service("dnsmasq")
    assert svc.is_enabled
    assert svc.is_running


def test_listens_only_on_awg0(host):
    sockets = host.run("ss -lunp").stdout
    assert "10.13.1.1:53" in sockets, sockets
    assert "0.0.0.0:53" not in sockets, sockets
    assert "[::]:53" not in sockets, sockets


def test_answers_locally(host):
    # bind-dynamic + listen-address: резолвер отвечает на адресе awg0.
    # dnsmasq по умолчанию читает /etc/hosts контейнера (no-hosts не задан),
    # поэтому localhost резолвится без выхода в сеть.
    result = host.run("dig +short +time=2 +tries=1 @10.13.1.1 localhost")
    assert result.rc == 0, result.stderr
    assert "127.0.0.1" in result.stdout


def test_clients_dns_not_modified(host):
    # Роль не вызывает manage_amneziawg.sh modify и не правит awgsetup_cfg.init:
    # на чистом контейнере этих артефактов быть не должно вовсе.
    assert not host.file("/root/awg/awgsetup_cfg.init").exists
