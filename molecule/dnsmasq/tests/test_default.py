"""Testinfra-проверки роли dnsmasq (раздел 3.6 ТЗ, DoD A.6).

Проверяется:
- конфиг рендерится в drop-in /etc/dnsmasq.d/awg-dns.conf (не в /etc/dnsmasq.conf);
- ровно 6 активных директив старого сервера;
- дистрибутивный /etc/dnsmasq.conf не содержит активных директив (не перезаписан
  нашей конфигурацией);
- объединённый конфиг валиден (systemd-helper checkconfig), сервис активен;
- резолвер слушает только адрес awg0 (а не 0.0.0.0), отвечает локально;
- настройки DNS клиентов роль не меняет.
"""

CONF_PATH = "/etc/dnsmasq.d/awg-dns.conf"
DISTRO_CONF = "/etc/dnsmasq.conf"


def test_dropin_installed(host):
    conf = host.file(CONF_PATH)
    assert conf.exists
    assert conf.user == "root"
    assert conf.mode == 0o644


def test_dropin_reproduces_old_server(host):
    content = host.file(CONF_PATH).content_string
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


def test_role_does_not_write_distro_conf(host):
    # DoD A.6: дистрибутивный /etc/dnsmasq.conf не должен содержать наших
    # директив (конфигурация живёт в drop-in).
    content = host.file(DISTRO_CONF).content_string
    active = [
        line
        for line in content.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    assert active == [], active


def test_foreign_dropin_does_not_break_service(host):
    # Чужой безобидный drop-in (без конфликтующих listen/port директив) не
    # должен ломать сервис: наш drop-in и distro-конфиг остаются валидными.
    foreign = host.file("/etc/dnsmasq.d/zz-foreign.conf")
    assert foreign.exists
    svc = host.service("dnsmasq")
    assert svc.is_running


def test_combined_config_valid(host):
    # Валидация ровно так, как это делает systemd (ExecStartPre).
    result = host.run("/usr/share/dnsmasq/systemd-helper checkconfig")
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


# Регрессия инцидента entry-сервера 2026-11-24: при загрузке dnsmasq стартовал раньше
# awg-quick@awg0 и не создавал сокет :53. Порядок задаётся drop-in'ом; проверяем
# и сам файл, и ФАКТИЧЕСКИ применённый порядок юнита.

ORDERING_DROPIN = "/etc/systemd/system/dnsmasq.service.d/10-after-awg0.conf"


def test_ordering_dropin_installed(host):
    dropin = host.file(ORDERING_DROPIN)
    assert dropin.exists
    assert dropin.user == "root"
    assert dropin.group == "root"
    assert dropin.mode == 0o644
    content = dropin.content_string
    assert "After=awg-quick@awg0.service" in content
    assert "PartOf=awg-quick@awg0.service" in content


def test_unit_ordered_after_awg_quick(host):
    # systemctl show отдаёт смёрженные зависимости юнита — без daemon-reload
    # drop-in не применился бы, и тест упал бы.
    out = host.run("systemctl show dnsmasq -p After").stdout
    assert "awg-quick@awg0.service" in out, out
